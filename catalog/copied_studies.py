#!/usr/bin/env python3
"""Find runs whose reads were deposited again under a different study.

    python copied_studies.py CATALOG [CATALOG ...] --out copy_candidates.parquet \\
        --reads first_reads.tsv --fastq-dump PATH [--jobs 48] [--minutes 20]

CATALOG folders hold runs.parquet and sample_units.parquet, which are only read. Nothing is
taken out of the catalog here: the output lists candidates for a later check of all the reads.

1. Pairs of studies that share more run read counts than chance gives. Chance is measured by
   counting how often the same two studies hold runs that differ by 1 to 10 reads.
2. The first 40 spots of up to three run pairs from each pair of studies are read from NCBI
   and compared. Every run pair is opened where those three disagree, or where more than 1 match
   in 20 is expected by chance. The same spot must hold the
   same 60 bases, so copies with trimmed primers or tags still match.
3. One row for each run of the later study, with the run it seems to copy. The original is the
   study with a paper when --papers says that only one has (study_status.parquet, from papers/),
   otherwise the one released first.

`verdict` is about the two studies:
    reads agree     every run pair opened holds the same reads
    some agree      only some do; `opened` says which run pairs
    reads differ    none do. Copies whose reads were put in another order end up here too
    not opened      the reads could not be read
`opened` is the share of spots that hold the same read, for the run pairs that were opened.
`likely_copy` is true where those reads agree, or where every run pair opened between the two
studies agrees; false where the reads differ; empty where nothing tells.
`match` says how the opened reads agree: "exact" (whole reads, up to 400 bases each) or
"trimmed" (one holds the middle of the other, or one side lacks a mate). For runs not opened
it is taken from the opened runs of the same two studies: "exact" only if all of those are.
`read_for_read` is yes only where this run pair was opened itself and is exact.
With --pairs and --groups it also writes the studies that share copied runs, with how much of each is
copied, and a `study_group` for every study in the catalog. Two studies join a group when copied runs make up at least
--group-share of both. Asking it of the larger study too keeps one big study that holds a few runs of many
others from joining them all. Count groups, not studies, when asking whether something was found twice.

`basis` is "count and bases" or, where the reads agree, "count only" for runs whose number of
bases differs, as it does after trimming.
"""
import argparse
import subprocess
import time
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb

URL = "https://sra-pub-run-odp.s3.amazonaws.com/sra/{0}/{0}"
SPOTS, PIECE = 40, 60


def parse(fasta):
    """fastq-dump FASTA text to {spot: [reads]}."""
    spots, key = defaultdict(list), None
    for line in fasta.split("\n"):
        if line.startswith(">"):
            key = line.split()[0].split(".")[1]
        elif line and key:
            spots[key].append(line[:400])
    return dict(spots)


def same_read(a, b):
    """Whether one read holds the middle of the other."""
    def middle(s):
        at = max(0, (len(s) - PIECE) // 2)
        return s[at:at + PIECE]
    return len(min(a, b, key=len)) >= 30 and (middle(a) in b or middle(b) in a)


def agreement(a, b):
    """Share of the spots both runs hold where a read is the same. None when there is nothing to compare."""
    shared = a.keys() & b.keys()
    if len(shared) < 5:
        return None
    return sum(any(same_read(x, y) for x in a[k] for y in b[k]) for k in shared) / len(shared)


def exact(a, b):
    """Share of the shared spots where all the reads are identical."""
    shared = a.keys() & b.keys()
    return sum(sorted(a[k]) == sorted(b[k]) for k in shared) / len(shared) if len(shared) >= 5 else None


def verdict(shares):
    seen = [s >= .8 for s in shares if s is not None]
    if not seen:
        return "not opened"
    return "reads agree" if all(seen) else "some agree" if any(seen) else "reads differ"


def load(con, folders, papers=None):
    con.execute("create table runs as " + " union all by name ".join(
        f"""select r.run, study, platform, mbases mb, fastq_bytes fb, released, read_count n, repeat_of
            from '{f}/runs.parquet' r join '{f}/sample_units.parquet' using (run)""" for f in folders))
    paper = f"(select study, any_value(match_status) = 'matched' paper from '{papers}' group by 1)" if papers else "(select null::text study, null::bool paper)"
    con.execute(f"create table first as select study, min(released) since, any_value(paper) paper from runs left join {paper} using (study) group by 1")


def find(con):
    """Tables `pairs` (studies) and `matches` (runs). A read count that a study repeats often says little."""
    con.execute("""create table k as select * from runs where study is not null and repeat_of is null and n >= 1000
        qualify count(*) over (partition by study, n) <= 3""")
    near = "a.study < b.study and a.platform = b.platform and (a.mb is null or b.mb is null or abs(a.mb - b.mb) <= 1 + .01 * a.mb)"
    con.execute(f"""create table matches as select a.study s1, b.study s2, a.run r1, b.run r2,
        coalesce(abs(a.mb - b.mb), 0) gap, abs(a.fb - b.fb) / greatest(a.fb, b.fb) < .0005 same_size
        from k a join k b on a.n = b.n and {near}""")
    con.execute("create table size as select study, count(*) c from k group by 1")
    con.execute("""create table p as select s1, s2, least(count(distinct r1), count(distinct r2)) matched,
        count(*) filter (same_size) t, any_value(least(x.c, y.c)) smaller
        from matches join size x on x.study = s1 join size y on y.study = s2 group by 1, 2
        having matched >= 3 or t >= 2 or (matched >= 2 and smaller <= 10)""")
    con.execute(f"""create table off as select a.study s1, b.study s2, count(distinct a.run || ':' || (b.n - a.n)) / 20.0 chance
        from (select * from k where study in (select s1 from p)) a
        join (select k.*, unnest([x for x in range(-10, 11) if x <> 0]) o from k where study in (select s2 from p)) b
        on a.n = b.n + b.o and {near} group by 1, 2""")
    con.execute("""create table pairs as select s1, s2, matched, smaller, coalesce(chance, 0) chance
        from p left join off using (s1, s2) where (matched >= 3 and matched >= 5 * chance + 2)
        or (matched >= 2 and chance <= .1 and matched >= .5 * smaller) or (t >= 2 and chance <= .2)
        or (matched >= 10 and matched >= .5 * smaller and matched >= 2 * chance + 2)""".replace(
            "chance +", "coalesce(chance, 0) +").replace("chance <=", "coalesce(chance, 0) <="))


class Reads:
    """First spots of each run, kept in a file so that a stopped check resumes."""

    def __init__(self, path, tool, jobs, minutes):
        self.path, self.tool, self.jobs, self.end = Path(path), tool, jobs, time.time() + 60 * minutes
        self.spots = {}
        if self.path.exists():
            for line in open(self.path):
                run, _, text = line.rstrip("\n").partition("\t")
                if text:
                    self.spots[run] = zlib.compress(text.encode(), 1)

    def one(self, run):
        for _ in range(2):
            if time.time() > self.end:
                break
            try:
                out = subprocess.run([self.tool, "-X", str(SPOTS), "--split-spot", "--skip-technical", "--fasta", "0",
                                      "-Z", URL.format(run)], capture_output=True, text=True, timeout=60).stdout
            except subprocess.TimeoutExpired:
                continue
            if spots := parse(out):
                return run, spots
        return run, None

    def get(self, runs):
        todo = [r for r in dict.fromkeys(runs) if r not in self.spots]
        with open(self.path, "a") as out, ThreadPoolExecutor(self.jobs) as pool:
            for run, spots in pool.map(self.one, todo):
                if spots:
                    text = ";".join(f"{k}:{','.join(v)}" for k, v in spots.items())
                    self.spots[run] = zlib.compress(text.encode(), 1)
                    out.write(f"{run}\t{text}\n")

    def held(self, run):
        if run not in self.spots:
            return {}
        parts = (s.partition(":") for s in zlib.decompress(self.spots[run]).decode().split(";"))
        return {k: v.split(",") for k, _, v in parts}

    def compare(self, a, b):
        a, b = self.held(a), self.held(b)
        return agreement(a, b), exact(a, b)


def check(con, reads):
    """Table `opened` (run pairs compared) and `verdicts` (study pairs)."""
    def rows(where):
        return con.execute(f"""select s1, s2, r1, r2 from (select *, row_number() over (partition by s1, s2 order by hash(r1 || r2)) i,
            matched / (chance + 1) strength from matches join pairs using (s1, s2)) where {where} order by strength desc, s1, s2""").fetchall()

    def run(todo):
        reads.get([r for x in todo for r in x[2:]])
        return {x: reads.compare(*x[2:]) for x in todo}

    def group(done):
        shares = defaultdict(list)
        for (s1, s2, _, _), (share, _) in done.items():
            shares[s1, s2].append(share)
        return {k: verdict(v) for k, v in shares.items()}

    done = run(rows("i <= 3"))
    chancy = set(con.execute("select s1, s2 from pairs where chance > .05 * matched").fetchall())
    mixed = {k for k, v in group(done).items() if v == "some agree" or v == "reads agree" and k in chancy}
    done |= run([x for x in rows("i > 3") if x[:2] in mixed])
    con.execute("create table opened (s1 text, s2 text, r1 text, r2 text, share double, same double)")
    con.executemany("insert into opened values (?, ?, ?, ?, ?, ?)", [(*k, *v) for k, v in done.items()] or [(None,) * 6])
    con.execute("create table verdicts (s1 text, s2 text, verdict text)")
    con.executemany("insert into verdicts values (?, ?, ?)", [(*k, v) for k, v in group(done).items()] or [(None,) * 3])


def write(con, out):
    """One row per run of the later study and earlier study it matches."""
    con.execute("""create table every as select s1, s2, r1, r2, gap, 'count and bases' basis from matches semi join pairs using (s1, s2)
        union all select v.s1, v.s2, a.run, b.run, abs(a.mb - b.mb), 'count only' from (verdicts v semi join (from pairs where chance <= .05 * matched) using (s1, s2)) v join k a on a.study = v.s1
        join k b on b.study = v.s2 and a.n = b.n and a.platform = b.platform where verdict = 'reads agree'
        and not exists (select 1 from matches m where m.r1 = a.run and m.r2 = b.run)""")
    con.execute(f"""copy (with x as (select e.*, 
            case when f1.paper <> f2.paper then f1.paper else (f1.since, s1) <= (f2.since, s2) end one_first,
            case when f1.paper <> f2.paper then 'has the paper' else 'released first' end original_by from every e
            join first f1 on f1.study = s1 join first f2 on f2.study = s2),
        how as (select s1, s2, bool_and(same >= .8) all_exact from opened where share >= .8 group by 1, 2),
        y as (select if(one_first, r2, r1) run, if(one_first, s2, s1) study, if(one_first, r1, r2) copy_of,
            if(one_first, s1, s2) copy_of_study, x.* from x)
        select y.run, y.study, copy_of, copy_of_study, basis, verdict, round(o.share, 2) opened,
            case when o.share is not null then o.share >= .8 when verdict = 'reads agree' then true end likely_copy,
            case when o.share >= .8 then if(o.same >= .8, 'exact', 'trimmed') when o.share is null and verdict = 'reads agree'
                then if(all_exact, 'exact', 'trimmed') end match,
            coalesce(o.share >= .8 and o.same >= .8, false) read_for_read, original_by,
            matched::int matched_runs, round(chance, 2) by_chance, smaller::int smaller_study_runs
        from y join pairs using (s1, s2) join verdicts using (s1, s2) left join opened o using (s1, s2, r1, r2)
            left join how using (s1, s2)
        qualify row_number() over (partition by y.run, copy_of_study order by coalesce(o.share, .5) desc, basis, gap, copy_of) = 1
        order by y.study, copy_of_study, y.run) to '{out}' (format parquet, compression zstd)""")


def group_studies(links, studies):
    """{study: group}, the group being its first study by name. links: pairs of studies to join."""
    parent = {s: s for s in studies}

    def top(s):
        while parent[s] != s:
            s = parent[s]
        return s

    for a, b in links:
        a, b = sorted((top(a), top(b)))
        parent[b] = a
    return {s: top(s) for s in studies}


def write_groups(con, out, pairs, groups, share):
    con.execute(f"""create table shared as with n as (select study, count(*) runs from runs where repeat_of is null and study is not null group by 1)
        select c.*, a.runs study_runs, b.runs copy_of_study_runs, round(least(1, copied / a.runs), 3) share_of_study,
            round(least(1, copied / b.runs), 3) share_of_copy_of_study
        from (select study, copy_of_study, least(count(distinct run), count(distinct copy_of)) copied, any_value(verdict) verdict,
            any_value(original_by) original_by from '{out}' where likely_copy group by 1, 2) c
        join n a using (study) join n b on b.study = copy_of_study""")
    links = con.execute("select study, copy_of_study from shared where least(share_of_study, share_of_copy_of_study) >= ? order by all", [share]).fetchall()
    found = group_studies(links, [s for s, in con.execute("select distinct study from runs where study is not null").fetchall()])
    con.execute("create table grouped (study text, study_group text)")
    joined = {g for s, g in found.items() if s != g}
    con.executemany("insert into grouped values (?, ?)", [x for x in found.items() if x[1] in joined] or [(None, None)])
    con.execute(f"""copy (select study, coalesce(study_group, study) study_group, count(*) over (partition by coalesce(study_group, study)) studies_in_group
        from (select distinct study from runs where study is not null) left join grouped using (study) order by study) to '{groups}' (format parquet)""")
    con.execute(f"copy (select *, least(share_of_study, share_of_copy_of_study) >= {share} joined from shared order by copied desc, study) to '{pairs}' (format parquet)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("catalogs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--reads", required=True, help="file that keeps the reads opened")
    ap.add_argument("--fastq-dump", required=True)
    ap.add_argument("--papers", help="study_status.parquet, to prefer the study with a paper as the original")
    ap.add_argument("--pairs", help="where to write the pairs of studies that share runs")
    ap.add_argument("--groups", help="where to write each study's group")
    ap.add_argument("--group-share", type=float, default=.2)
    ap.add_argument("--jobs", type=int, default=48)
    ap.add_argument("--minutes", type=float, default=20, help="stop opening runs after this long")
    a = ap.parse_args()
    con = duckdb.connect()
    load(con, a.catalogs, a.papers)
    find(con)
    print(con.execute("select count(*) from pairs").fetchone()[0], "pairs of studies to open", flush=True)
    check(con, Reads(a.reads, a.fastq_dump, a.jobs, a.minutes))
    write(con, a.out)
    if a.pairs and a.groups:
        write_groups(con, a.out, a.pairs, a.groups, a.group_share)
    print(con.sql(f"""select verdict, count(distinct (study, copy_of_study)) study_pairs, count(distinct run) runs
        , count(distinct run) filter (likely_copy) likely_copies from '{a.out}' group by 1 order by 1"""))


if __name__ == "__main__":
    main()
