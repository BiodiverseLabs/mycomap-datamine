"""What the reads of a sequencing run add, counted for a trial of old runs: what is new first and what may not belong to it last.

  python counts.py mycomap DOWNLOADS mycomap.parquet --flanks flanks.tsv      # every whole ITS1 and ITS2 of MycoMap's sequences, once for a nightly set of files
  python counts.py known RUN LISTED                                           # RUN/known.parquet: what the public samples have of the run. LISTED: ../uploads/listed.py
  python counts.py make RUN mycomap.parquet [--with RUN2 ...]                 # RUN/counts.json. The other runs may have the same specimens, or their variants

RUN is a folder that wells.py is done with. The counts hold no names of people, files or places.

    reads           of the run's wells, before and after cleaning, and the wells that were too noisy or had too few reads
    consensus       different whole ITS1 and ITS2 of the run's own MycoMap sequences without mixed letters. new: in no public sample and in no specimen outside the run.
                    first_specimen, specimens_only and known make up the rest
    links           each ITS1 and ITS2 that one of these sequences holds, and those that no specimen outside the run has
    raw_variants    the specimens' own variants beyond their consensus sequences that cleaning kept, counted by the same rule. finds: one for each well that has it
    come_back       of those finds, how many are in another run's reads or sequences of the same specimen, and how many in another specimen
    raw_links       links that single reads hold, between the consensus and kept variants of the specimen itself
    others          other organisms: kept, over 10% from the validated sequence, and not likely carryover. possible_strays are among them
    set_apart       likely carryover, sequences that are neither own nor other, wells without a validated sequence, likely errors, and those read once or twice. All of it is stored
"""
import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import duckdb
import pandas as pd

sys.path[:0] = [str(Path(__file__).parent)]
import wells  # noqa: E402  (first, because it puts the folders of the others on the path)
import derive  # noqa: E402
import sorted_wells  # noqa: E402
from carryover import run_of  # noqa: E402
from common import write_table  # noqa: E402

KEY = "substr(sha256(sequence), 1, 32)::uuid"
COLUMNS = "mm observation run region sequence main".split()


def cut_some(task):
    sequences, path = task
    return wells.cut_consensus(sequences, derive.flank_list(path, os.stat(path).st_mtime_ns)[1])


def mycomap(downloads, out, flanks, jobs):
    """main: the validated sequence of its specimen. Sequences on the wrong specimen are left out."""
    links = {r["mm_id"]: r for r in sorted_wells.table(f"{downloads}/links.tsv.gz")}
    about = {}
    for r in sorted_wells.table(f"{downloads}/names.tsv.gz"):
        flags = {f.strip() for f in r["flags"].split(",")}
        if "wrong" not in flags:
            about[r["mm_id"]] = (r["observation"], r["record_read"] == "main" and "contaminant" not in flags)
    bases = [{"id": m, "bases": b} for m, b in sorted_wells.bases_of(f"{downloads}/sequences.fasta.gz", about.keys()).items()]
    rows = []
    with ProcessPoolExecutor(jobs, mp_context=get_context("spawn")) as ex:
        for found in ex.map(cut_some, [(bases[i:i + 5000], str(flanks)) for i in range(0, len(bases), 5000)]):
            rows += [(m, about[m][0], run_of(links.get(m, {}).get("run_name")), region, s, about[m][1]) for (m, region), s in found.items()]
    con = duckdb.connect()
    con.register("found", pd.DataFrame(rows, columns=COLUMNS))
    write_table(con, "found", out)
    return len(rows)


def known(run, listed):
    con = duckdb.connect()
    con.execute(f"create table q as select distinct region, sequence, {KEY} key from '{run}/finds.parquet'")
    con.execute(f"""copy (select q.region, q.sequence, l.samples, l.studies from q join read_parquet('{listed}/*.parquet') l using (key, region) where l.samples > 0
        order by all) to '{run}/known.parquet' (format parquet)""")


def make(run, specimens, others):
    con = duckdb.connect()
    info = json.loads((Path(run) / "reads.json").read_text())
    number = run_of(info["run"])

    def one(sql, *values):
        found = con.execute(sql, values)
        return dict(zip([c[0] for c in found.description], found.fetchone()))
    for name in ("finds", "wells", "links", "known"):
        con.execute(f"create table {name} as from '{run}/{name}.parquet'")
    con.execute(f"create table all_mm as from '{specimens}'")
    con.execute("create table mm as from all_mm where not regexp_matches(sequence, '[^ACGT]')")
    con.execute("create table elsewhere as select region, sequence, count(distinct observation) specimens from mm where run <> ? group by all", [number])
    con.execute("create table shared (run varchar, observation varchar, region varchar, sequence varchar, reads bigint, standing varchar, belongs varchar)")
    con.execute("create table shared_wells (run varchar, observation varchar, region varchar)")
    for other in others:
        label = run_of(json.loads((Path(other) / "reads.json").read_text())["run"])
        con.execute(f"insert into shared select ?, observation, region, sequence, reads, standing, belongs from '{other}/finds.parquet' where not carryover", [label])
        for n, region in enumerate(("ITS1", "ITS2"), 1):
            con.execute(f"insert into shared_wells select ?, observation, '{region}' from '{other}/wells.parquet' where its{n}_status in ('built', 'experimental') and observation <> ''", [label])
    counted = """count(*) variants, count(*) filter (samples is null and specimens is null) as new, count(*) filter (samples > 0 and specimens is null) first_specimen,
        count(*) filter (samples is null and specimens > 0) specimens_only, count(*) filter (samples > 0 and specimens > 0) known"""
    where = "left join known using (region, sequence) left join elsewhere using (region, sequence)"

    con.execute("create table consensus as select region, sequence, observation from mm where run = ?", [number])
    con.execute("create table own as from finds where belongs = 'own' and standing = 'kept' and not in_consensus")
    con.execute("create table other as from finds where belongs = 'other' and standing = 'kept' and not carryover and observation <> ''")
    report = {"run": info["run"], "reads_from": info["reads_from"], "sorting": info.get("sorting", ""), "compared_with": [json.loads((Path(o) / "reads.json").read_text())["run"] for o in others]}
    report["reads"] = one("""select count(*) wells, count(distinct observation) filter (observation <> '') specimens, sum(reads)::bigint reads, sum(its1_whole)::bigint its1, sum(its2_whole)::bigint its2,
        median(its1_error) its1_error, median(its2_error) its2_error from wells""")
    for n in (1, 2):
        report["reads"][f"its{n}_wells"] = dict(con.execute(f"select coalesce(nullif(its{n}_status, ''), 'none'), count(*) from wells group by 1 order by 2 desc").fetchall())
    report["consensus"] = one(f"select {counted} from (select distinct region, sequence from consensus) {where}")
    report["consensus"]["specimens_with_new"] = one(f"select count(distinct observation) n from consensus {where} where samples is null and specimens is null")["n"]
    pairs = "select distinct a.sequence one, b.sequence two from mm a join mm b using (mm) where a.region = 'ITS1' and b.region = 'ITS2' and a.run {} ?"
    report["links"] = one(f"with here as ({pairs.format('=')}), there as ({pairs.format('<>')}) select count(*) links, count(*) filter ((one, two) not in (from there)) as new from here", number, number)
    report["raw_variants"] = {**one("select count(*) finds, count(distinct observation) specimens from own"), **one(f"select {counted} from (select distinct region, sequence from own) {where}")}
    # Another specimen: in the same run, not where its wells could have got it from this one, or in any other
    report["come_back"] = one("""select count(*) finds,
        count(*) filter (exists (from shared_wells s where s.observation = o.observation and s.region = o.region)) rerun,
        count(*) filter (exists (from shared s where s.observation = o.observation and s.region = o.region and s.sequence = o.sequence)) in_rerun,
        count(*) filter (exists (from shared s where s.observation = o.observation and s.region = o.region and s.sequence = o.sequence and s.standing = 'kept')) kept_in_rerun,
        count(*) filter (exists (from mm m where m.observation <> o.observation and m.region = o.region and m.sequence = o.sequence)) in_other_specimens_sequences,
        count(*) filter (exists (from shared s where s.observation <> o.observation and s.region = o.region and s.sequence = o.sequence and s.standing = 'kept')) in_other_runs_reads,
        count(*) filter (exists (from finds s where s.observation <> o.observation and s.region = o.region and s.sequence = o.sequence and s.standing = 'kept' and s.belongs = 'own')) in_other_wells_of_the_run
        from own o""")
    # The measure of how often a rare variant is real: by how it was read here, how many come back when the same specimen is sequenced again
    report["rerun_by_standing"] = [dict(zip(("standing", "reads", "finds", "in_rerun", "in_another_specimen_of_that_run"), r)) for r in con.execute("""
        select standing, case when reads < 3 then '1-2' when reads < 10 then '3-9' when reads < 30 then '10-29' else '30 or more' end, count(*),
          count(*) filter (exists (from shared s where s.observation = f.observation and s.region = f.region and s.sequence = f.sequence)),
          count(*) filter (exists (from shared s where s.observation <> f.observation and s.region = f.region and s.sequence = f.sequence))
        from finds f where belongs = 'own' and not in_consensus and exists (from shared_wells s where s.observation = f.observation and s.region = f.region)
        group by all order by standing, min(reads)""").fetchall()]
    report["raw_links"] = one("""with fine as (select well, region, sequence from finds where belongs = 'own' and standing = 'kept'),
        held as (select l.its1, l.its2, l.observation, sum(l.reads) reads from links l join fine a on a.well = l.well and a.region = 'ITS1' and a.sequence = l.its1
          join fine b on b.well = l.well and b.region = 'ITS2' and b.sequence = l.its2 group by all),
        there as (select distinct a.sequence one, b.sequence two from mm a join mm b using (mm) where a.region = 'ITS1' and b.region = 'ITS2')
        select count(distinct (its1, its2)) links, count(distinct (its1, its2)) filter (reads >= 3) read_3_times, count(distinct (its1, its2)) filter (reads >= 3 and (its1, its2) not in (from there)) read_3_times_and_new from held""")
    report["others"] = {**one("""select count(*) finds, count(distinct observation) specimens, count(*) filter (stray_of <> '') possible_strays, count(*) filter (in_wells >= 3) in_3_or_more_other_wells from other"""),
                        **one(f"select {counted} from (select distinct region, sequence from other) {where}")}
    if os.path.exists(f"{run}/names.parquet"):
        report["others"]["groups"] = dict(con.execute(f"select coalesce(group_, 'unknown'), count(distinct (region, sequence)) from other left join '{run}/names.parquet' using (region, sequence) group by 1 order by 2 desc").fetchall())
    report["set_apart"] = one("""select count(*) filter (carryover and standing = 'kept') carryover, count(distinct (region, sequence)) filter (carryover and standing = 'kept') carryover_variants,
        count(*) filter (belongs = 'unclear' and standing = 'kept') unclear, count(*) filter (belongs = 'unsorted' and standing = 'kept') no_validated_sequence,
        count(*) filter (standing = 'doubtful') doubtful, count(*) filter (standing = 'error') likely_errors, count(*) filter (standing = 'joined') joined,
        count(*) filter (standing = 'few') read_once_or_twice from finds where not in_consensus""")
    (Path(run) / "counts.json").write_text(json.dumps(report, indent=1))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="action", required=True)
    a = sub.add_parser("mycomap")
    a.add_argument("downloads")
    a.add_argument("out")
    a.add_argument("--flanks", required=True)
    a.add_argument("--jobs", type=int, default=os.cpu_count())
    b = sub.add_parser("known")
    b.add_argument("run")
    b.add_argument("listed")
    c = sub.add_parser("make")
    c.add_argument("run")
    c.add_argument("mycomap")
    c.add_argument("--with", dest="others", nargs="*", default=[])
    a = p.parse_args()
    if a.action == "mycomap":
        print(f"{mycomap(a.downloads, a.out, a.flanks, a.jobs):,} whole pieces")
    elif a.action == "known":
        known(a.run, a.listed)
    else:
        print(json.dumps(make(a.run, a.mycomap, a.others), indent=1))


if __name__ == "__main__":
    main()
