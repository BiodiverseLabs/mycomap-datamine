"""The full download files: every ITS1, ITS2 and whole-ITS sequence of the public samples, with its reads in every run.

  python make.py split  WORK --observations 'OBS/*.parquet' --runs runs.csv [--jobs 12]
  python make.py files  WORK OUT --likely-errors likely_errors.parquet [--jobs 6] [--memory 60GB]
  python make.py tables WORK OUT --catalog DIR --terms DIR --papers ../seed
  python make.py finish WORK OUT --name EDITION

runs.csv comes from ../sequences/run_list.py, and the observations from ../sequences. Use those an edition of the site was built from: sequences, samples and
studies are then counted as the site counts them (site/edition/public.py), and `finish` can be compared with its totals (check.py).
split and files go on where they stopped. WORK needs about as much disk as the observations, and OUT somewhat more. --memory is for each job.

README.txt, written by `finish`, tells users what each file and column is. Keep it true when something changes here.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "site" / "edition"))
import public  # noqa: E402

REGIONS = ("ITS1", "ITS2", "ITS")
HEX = "0123456789abcdef"
PARTS = [a + b for a in HEX for b in HEX]
# Never cut at both ends in one read, but at the left one in some reads and at the right one in others: either open. The site calls these few whole.
ENDS = "case when whole then 'whole' when starts and stops then 'either open' when starts then 'right open' when stops then 'left open' else 'both open' end"
PARQUET = "(format parquet, compression zstd, compression_level 9, row_group_size 250000)"
STEP = 10**9  # a file's sequences are numbered from its own multiple of this, so numbers never meet


def connect(work, memory=None, threads=None):
    con = duckdb.connect()
    con.execute(f"set temp_directory = '{work}/spill-{os.getpid()}'; set preserve_insertion_order = false; set enable_progress_bar = false")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    if threads:
        con.execute(f"set threads = {threads}")
    return con


def write(con, query, path):
    """A file under its final name is a finished one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"copy ({query}) to '{path}.tmp' {PARQUET}")
    os.replace(f"{path}.tmp", path)


def each(function, tasks, jobs):
    with ProcessPoolExecutor(jobs, max_tasks_per_child=8) as pool:
        for n, _ in enumerate(pool.map(function, tasks), 1):
            print(f"{function.__name__}: {n} of {len(tasks)}", flush=True)


# ---------------------------------------------------------------- split

def split_one(task):
    """One file of observations, in 256 folders by the first two letters of the SHA-256 of the bases."""
    n, path, work, threads = task
    done = Path(work) / "split" / f"{n}.done"
    if done.exists():
        return
    con = connect(work, threads=threads)
    con.execute("set partitioned_write_max_open_files = 256")
    con.execute(f"""copy (select left(sha256(o.sequence), 2) as part, u.n, o.region::varchar as region, o.sequence, o.left_edge::varchar = 'closed' as l,
            o.right_edge::varchar = 'closed' as e, (o.copies - o.copies_mate)::int as reads
          from read_parquet('{path}') o join '{work}/used.parquet' u using (run) where o.region::varchar in {REGIONS} and o.copies > o.copies_mate)
        to '{work}/split/parts' (format parquet, compression zstd, partition_by (part), filename_pattern 'f{n}_{{i}}', overwrite_or_ignore)""")
    done.touch()


def split(a):
    work = Path(a.work)
    (work / "split").mkdir(parents=True, exist_ok=True)
    files = sorted(glob.glob(a.observations))
    if not files:
        sys.exit(f"no files match {a.observations}")
    if not (work / "used.parquet").exists():
        con = connect(work)
        public.use(con, a.runs, work)  # the site's own numbering of samples, and its rule for a sample whose runs are in two studies
        con.execute(f"""copy (select u.n, u.run, u.study, u.study_group as run_group, u.role, u.biosample, u.s, s.id as sample, s.study_group
            from used u left join samples s on s.number = u.s order by n) to '{work}/used.parquet' (format parquet)""")
    each(split_one, [(n, f, a.work, max(1, os.cpu_count() // a.jobs)) for n, f in enumerate(files)], a.jobs)


# ---------------------------------------------------------------- files

def count_part(task):
    """Sorts the sequences of one of the 256 parts into four kinds. Nothing is left out: every read is in exactly one of them.

    repeated    whole, in two or more samples. A sequence is whole if any read of it was cut at both ends, in any run
    one-sample  whole, in one sample
    partial     never whole
    controls    what the runs that are not ordinary samples hold, whichever kind it is"""
    part, work, out, memory, threads = task
    work, out = Path(work), Path(out)
    done = work / "counted" / f"{part}.json"
    if done.exists():
        return
    done.parent.mkdir(exist_ok=True)
    con = connect(work, memory, threads)
    con.execute(f"create table used as from '{work}/used.parquet'")
    con.execute(f"""create table held as select region, sequence, n, sum(reads)::bigint as reads, bool_or(l) as starts, bool_or(e) as stops, bool_or(l and e) as whole
        from read_parquet('{work}/split/parts/part={part}/*.parquet', hive_partitioning = false) group by all""")
    con.execute(f"""create table seqs as select *, {ENDS} as ends from (select region, sequence, bool_or(whole) as whole, bool_or(starts) as starts, bool_or(stops) as stops, sum(reads)::bigint as reads,
            count(distinct u.s)::int as samples, count(distinct u.study_group)::int as studies
        from held h join used u using (n) where u.role = 'sample' group by all)""")
    con.execute("""create table kept as select *, substr(sha256(sequence), 1, 32)::uuid as key from seqs where whole and samples > 1""")
    controls = "(select region, sequence, count(*) filter (role = 'negative')::int as negative_controls, count(*) filter (role = 'mock')::int as mock_communities from held join used using (n) where role in ('negative', 'mock') group by all)"
    errors = f"(select distinct region::varchar as region, sequence_key as key from read_parquet('{work}/errors/part={part}/*.parquet', hive_partitioning = false))"
    if not (work / "errors" / f"part={part}").exists():
        errors = "(select null::varchar as region, null::uuid as key where false)"
    write(con, f"""select k.region, k.key, k.sequence, k.reads, k.samples, k.studies, coalesce(c.negative_controls, 0) as negative_controls, coalesce(c.mock_communities, 0) as mock_communities,
            case when k.region <> 'ITS' then e.key is not null end as likely_error
        from kept k left join {controls} c using (region, sequence) left join {errors} e using (region, key)""", work / "repeated" / f"{part}.parquet")
    write(con, "select k.region, k.key, h.n, h.reads from kept k join held h using (region, sequence) join used u using (n) where u.role = 'sample'", work / "found" / f"{part}.parquet")
    for region in REGIONS:
        write(con, f"""select q.sequence, h.n as run_no, h.reads, {'e.key is not null' if region != 'ITS' else 'null::boolean'} as likely_error
            from seqs q join held h using (region, sequence) join used u using (n) left join {errors} e on e.region = q.region and e.key = substr(sha256(q.sequence), 1, 32)::uuid
            where q.region = '{region}' and q.whole and q.samples = 1 and u.role = 'sample' order by q.sequence, run_no""", out / "one-sample" / region / f"{part}.parquet")
        write(con, f"""select q.sequence, q.ends, h.n as run_no, h.reads
            from seqs q join held h using (region, sequence) join used u using (n)
            where q.region = '{region}' and not q.whole and u.role = 'sample' order by q.sequence, run_no""", out / "partial" / region / f"{part}.parquet")
    write(con, f"select region, sequence, {ENDS} as ends, n, reads from held join used using (n) where role <> 'sample'", work / "controls" / f"{part}.parquet")
    found = con.execute("""select region, case when not whole then 'partial' when samples > 1 then 'repeated' else 'one-sample' end, count(*), sum(reads)::bigint, count(*) filter (reads = 1),
        count(*) filter (studies > 1) from seqs group by all""").fetchall()
    runs = con.execute("select n, region, sum(reads)::bigint, coalesce(sum(reads) filter (whole), 0)::bigint from held group by all").fetchall()
    con.execute("create table t (n int, region varchar, reads bigint, whole bigint)")
    if runs:
        con.execute("insert into t select unnest($1), unnest($2), unnest($3), unnest($4)", [list(x) for x in zip(*runs)])
    write(con, "from t", work / "runs" / f"{part}.parquet")
    done.write_text(json.dumps(found))


def join_digit(task):
    """The repeated sequences whose SHA-256 starts with one digit: numbered, with their counts and as FASTA."""
    digit, region, work, out, memory, threads = task
    work, out = Path(work), Path(out)
    last = out / "fasta" / "parts" / f"{region}.{digit}.gz"
    if last.exists():
        return
    con = connect(work, memory, threads)
    first = (REGIONS.index(region) * 16 + HEX.index(digit)) * STEP
    con.execute(f"""create table s as select {first} + row_number() over (order by sequence) as seq_no, * exclude (region)
        from read_parquet('{work}/repeated/{digit}?.parquet') where region = '{region}'""")
    write(con, """select seq_no, 'DM' || left(replace(key::varchar, '-', ''), 12) as dm, sequence, reads, samples, studies, negative_controls, mock_communities, likely_error
        from s order by seq_no""", out / "repeated" / region / f"{digit}.parquet")
    write(con, f"""select seq_no, f.n as run_no, f.reads from read_parquet('{work}/found/{digit}?.parquet') f join s using (key) where f.region = '{region}'
        order by seq_no, run_no""", out / "counts" / region / f"{digit}.parquet")
    write(con, f"select sequence, ends, n as run_no, reads from read_parquet('{work}/controls/{digit}?.parquet') where region = '{region}' order by sequence, run_no",
          out / "controls" / region / f"{digit}.parquet")
    write(con, f"""select u.study, count(distinct seq_no)::bigint as sequences from '{out}/counts/{region}/{digit}.parquet' c join '{work}/used.parquet' u on u.n = c.run_no group by all""",
          work / "supplied" / f"{region}.{digit}.parquet")
    last.parent.mkdir(parents=True, exist_ok=True)
    con.execute("set preserve_insertion_order = true")
    # No quotes and a delimiter that no line holds, so that the two lines of a sequence are written as they are
    con.execute(f"""copy (select '>DM' || left(replace(key::varchar, '-', ''), 12) || ';size=' || reads || ';samples=' || samples || ';studies=' || studies
            || case when likely_error then ';likely_error=yes' else '' end || chr(10) || sequence from s order by seq_no)
        to '{last}.tmp' (format csv, header false, quote '', escape '', delimiter '\t', compression gzip)""")
    os.replace(f"{last}.tmp", last)


def files(a):
    work, out = Path(a.work), Path(a.out)
    if not (work / "errors").exists():
        con = connect(work, a.memory)
        con.execute(f"""copy (select left(sequence_key::varchar, 2) as part, sequence_key, region from '{a.likely_errors}')
            to '{work}/errors.tmp' (format parquet, partition_by (part), overwrite_or_ignore)""")
        os.replace(work / "errors.tmp", work / "errors")
    threads = max(1, os.cpu_count() // a.jobs)
    parts = [p for p in PARTS if p[0] in a.digits and (work / "split" / "parts" / f"part={p}").exists()]
    each(count_part, [(p, a.work, a.out, a.memory, threads) for p in parts], a.jobs)
    each(join_digit, [(d, r, a.work, a.out, a.memory, threads) for r in REGIONS for d in HEX if any(p[0] == d for p in parts)], a.jobs)
    for region in REGIONS:  # gzip files one after the other are one gzip file
        with open(out / "fasta" / f"{region}.fasta.gz", "wb") as whole:
            for d in HEX:
                if (piece := out / "fasta" / "parts" / f"{region}.{d}.gz").exists():
                    with open(piece, "rb") as f:
                        shutil.copyfileobj(f, whole, 1 << 24)


# ---------------------------------------------------------------- tables

def both(con, query, path):
    """As Parquet and as CSV, for spreadsheets."""
    write(con, query, f"{path}.parquet")
    con.execute(f"copy ({query}) to '{path}.csv' (header)")


def bibtex(papers):
    for key, title, authors, journal, year, doi in papers:
        safe = [re.sub(r"[{}\\]", "", re.sub(r"<[^>]+>|\s+", " ", x or "")).strip() for x in (title, authors, journal, year, doi)]
        people = " and ".join(x.strip() for x in safe[1].rstrip(".").split(",") if x.strip())
        yield "@article{%s,\n  title = {%s},\n  author = {%s},\n  journal = {%s},\n  year = {%s},\n  doi = {%s}\n}\n" % (key, safe[0], people, safe[2], safe[3], safe[4])


def tables(a):
    work, out = Path(a.work), Path(a.out) / "catalog"
    out.mkdir(parents=True, exist_ok=True)
    con = connect(work)
    con.execute(f"""create table used as from '{work}/used.parquet';
        create table had as select n, region, sum(reads)::bigint as reads, sum(whole)::bigint as whole from '{work}/runs/*.parquet' group by all;
        create table k as from '{a.catalog}/runs.parquet';
        create table t as select * from '{a.terms}/sample_terms.parquet' qualify row_number() over (partition by sample order by runs desc nulls last) = 1""")
    source = "k.source" if "source" in [r[0] for r in con.execute("describe k").fetchall()] else "null"
    reads = ", ".join(f"coalesce(max(h.{of}) filter (h.region = '{r}'), 0) as {'whole_' if of == 'whole' else ''}reads_{r.lower()}" for r in REGIONS for of in ("reads", "whole"))
    safe = "case when regexp_matches({0}, '^[=+@-]') then '''' || {0} else {0} end"
    both(con, f"""select u.n as run_no, u.run, u.study, nullif(u.run_group, u.study) as counted_with, u.role, u.sample, u.biosample, any_value(k.platform) as platform,
            any_value(coalesce({source}, 'SRA')) as source, {reads}
        from used u left join k using (run) left join had h using (n) group by all order by run_no""", out / "runs")
    spot = "case when t.location_quality in ('submitter''s coordinates', 'recovered coordinates') then round(t.{}, 4) end"  # as on the site
    both(con, f"""select u.sample, any_value(u.study) as study, min(u.run) as first_run, count(*)::int as runs, any_value(t.country) as country, any_value(t.state) as state,
            any_value({spot.format('lat')}) as latitude, any_value({spot.format('lon')}) as longitude, any_value(t.material) as material, any_value(t.material_group) as material_group,
            any_value(t.material_basis) as material_basis, any_value(t.habitat) as habitat, any_value(t.habitat_basis) as habitat_basis, any_value({safe.format('t.host')}) as host,
            any_value(t.host_relation) as host_relation, any_value(t.collected_from) as collected_from, any_value(t.collected_to) as collected_to,
            any_value(t.collected_precision) as collected_precision, any_value(t.ecoregion) as ecoregion, any_value(t.biome) as biome
        from used u left join t on t.sample = u.biosample where u.role = 'sample' group by u.sample order by u.sample""", out / "samples")
    con.execute(f"""create table supplied as select study, {', '.join(f"coalesce(sum(sequences) filter (region = '{r}'), 0)::bigint as repeated_{r.lower()}" for r in REGIONS)}
        from (select study, sequences, regexp_extract(filename, '([^/.]+)[.][^/]+$', 1) as region from read_parquet('{work}/supplied/*.parquet', filename = true)) group by study;
        create table paper as select l.study, l.confidence <> 'low' as confirmed, p.* from '{a.papers}/study_papers.parquet' l join '{a.papers}/papers.parquet' p using (paper_key)
          where p.doi is not null and l.relation in ('made the data', 'probably made the data') and l.study in (select study from used)
          qualify row_number() over (partition by l.study, p.doi order by l.confidence = 'high' desc, l.confidence = 'medium' desc) = 1""")
    both(con, f"""select s.study, any_value(s.bioproject) as bioproject, any_value({safe.format('s.title')}) as title, any_value({safe.format('s.center_name')}) as submitter,
            (select count(*) from used where used.study = s.study)::int as runs, (select count(distinct s) from used where used.study = s.study)::int as samples,
            {', '.join(f'coalesce(any_value(repeated_{r.lower()}), 0) as repeated_{r.lower()}' for r in REGIONS)},
            (select string_agg(doi, '; ' order by doi) from paper where paper.study = s.study and confirmed) as papers,
            (select string_agg(doi, '; ' order by doi) from paper where paper.study = s.study and not confirmed) as probable_papers
        from '{a.catalog}/studies.parquet' s left join supplied using (study) where s.study in (select study from used) group by s.study order by s.study""", out / "studies")
    papers = con.execute("select doi, any_value(title), any_value(authors), any_value(journal), left(any_value(published), 4), doi from paper where confirmed group by doi order by doi").fetchall()
    (out / "papers.bib").write_text("\n".join(bibtex(papers)))
    missing = con.execute("select (select count(distinct study) from used) - (select count(*) from read_parquet(?)), (select count(*) from used where run not in (select run from k))", [str(out / "studies.parquet")]).fetchone()
    if any(missing):
        sys.exit(f"{missing[0]} studies and {missing[1]} runs are not in the catalog")


# ---------------------------------------------------------------- finish

def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def finish(a):
    work, out = Path(a.work), Path(a.out)
    shutil.rmtree(out / "fasta" / "parts", ignore_errors=True)
    if left := [str(p) for p in out.rglob("*.tmp")]:
        sys.exit(f"unfinished: {left[:5]}")
    counts = {}
    for path in (work / "counted").glob("*.json"):
        for region, kind, *numbers in json.loads(path.read_text()):
            have = counts.setdefault(kind, {}).setdefault(region, dict.fromkeys(("sequences", "reads", "single_read", "in_two_studies"), 0))
            for name, n in zip(have, numbers):
                have[name] += n
    text = (HERE / "README.txt").read_text()
    lines = [f"{kind:<12}{region:<6}{n['sequences']:>16,}{n['reads']:>18,}" for kind in ("repeated", "one-sample", "partial") for region in REGIONS if (n := counts.get(kind, {}).get(region))]
    (out / "README.txt").write_text(text.replace("{EDITION}", a.name).replace("{COUNTS}", "\n".join(lines)))
    shutil.copy(HERE.parent / "DATA_LICENSE.md", out / "LICENSE.md")
    paths = sorted(p for p in out.rglob("*") if p.is_file() and p.name not in ("SHA256SUMS", "manifest.json"))
    with ProcessPoolExecutor() as pool:
        sums = list(pool.map(digest, paths))
    con = duckdb.connect()
    listed = []
    for p, s in zip(paths, sums):
        one = {"name": str(p.relative_to(out)), "bytes": p.stat().st_size, "sha256": s}
        if p.suffix == ".parquet":
            one["rows"] = con.execute("select num_rows from parquet_file_metadata(?)", [str(p)]).fetchone()[0]
        listed.append(one)
    sets = {}
    for f in listed:
        have = sets.setdefault(f["name"].split("/")[0] if "/" in f["name"] else "about", {"files": 0, "bytes": 0})
        have["files"] += 1
        have["bytes"] += f["bytes"]
    commit = a.program or subprocess.run(["git", "-C", str(HERE), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (out / "manifest.json").write_text(json.dumps({"edition": a.name, "program": commit, "license": "CC-BY-4.0", "sets": sets, "counts": counts, "files": listed}, indent=1))
    (out / "SHA256SUMS").write_text("".join(f"{f['sha256']}  {f['name']}\n" for f in listed))
    print(json.dumps(sets, indent=1))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="step", required=True)
    for name, needs in ("split", ("observations", "runs")), ("files", ("likely-errors",)), ("tables", ("catalog", "terms", "papers")), ("finish", ("name",)):
        s = sub.add_parser(name)
        s.add_argument("work")
        if name != "split":
            s.add_argument("out")
        for n in needs:
            s.add_argument(f"--{n}", required=True)
        if name in ("split", "files"):
            s.add_argument("--jobs", type=int, default=6)
        if name == "files":
            s.add_argument("--memory", default="8GB")
            s.add_argument("--digits", default=HEX, help="for a trial: only the sequences whose SHA-256 starts with one of these, such as 0 for a sixteenth")
        if name == "finish":
            s.add_argument("--program", help="the commit. Needed where this is not a git checkout")
    a = p.parse_args()
    {"split": split, "files": files, "tables": tables, "finish": finish}[a.step](a)


if __name__ == "__main__":
    main()
