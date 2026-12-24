"""Count the studies and samples that each sequence is in, for the ecological labels.

  python count.py WORK --runs runs.csv --terms DIR --papers DIR --observations 'packed/*.parquet' --likely-errors likely_errors.parquet

--runs           from ../sequences/run_list.py: the same list the edition is made from, or the labels won't fit it
--terms          sample_terms.parquet, from ../terms
--papers         study_status.parquet, from ../papers, for the primers that each study's paper names
--observations   one row per run, region and sequence, from ../sequences
--likely-errors  from ../sequences/likely_errors.py, for the same runs. Sequences in it get no label

WORK gets samples.parquet, and for ITS1 and ITS2:

  depth.parquet      sid, reads: whole sequences read in each sample
  sequences.parquet  k, sequence_id128 (the start of the sequence's ID), sequence, samples, study_groups, reads
  found.parquet      k, sid: which samples each of them is in

Only whole sequences in 3 or more samples and 2 or more study groups, read 10 times or more, are kept. A study group is studies that hold
the same data (run_list.py); it counts as one study everywhere here.
"""
import argparse
import os
import shutil

import duckdb

from classes import INDOORS, MATERIALS, OTHER_MATERIALS, REGIONS

PARTS = 32
LEAST_SAMPLES, LEAST_STUDIES, LEAST_READS = 3, 2, 10


def connect(work, memory=None):
    con = duckdb.connect()
    con.execute(f"set temp_directory = '{work}/spill'; set preserve_insertion_order = false; set partitioned_write_max_open_files = {2 * PARTS}; set partitioned_write_flush_threshold = 2000000")
    if memory:
        con.execute(f"set memory_limit = '{memory}'")
    return con


def samples(con, runs, terms, papers, out):
    """Outdoor samples of a material the labels cover, one row each, and `run_sample` for the runs they were read in."""
    con.execute("""create table run_sample as select r.run, r.sample, r.study, r.study_group, t.material, t.habitat, t.host_family, t.biome
        from read_csv($runs, all_varchar = true) r join (select distinct on (sample) * from read_parquet($terms || '/sample_terms.parquet')) t on t.sample = coalesce(nullif(r.biosample, ''), r.sample)
        where r.control_role = 'sample' and list_contains($materials, t.material)
          and not list_contains($indoors, coalesce(t.setting, '')) and not list_contains($indoors, coalesce(t.habitat, ''))""",
                {"runs": runs, "terms": terms, "materials": [*MATERIALS, *OTHER_MATERIALS], "indoors": list(INDOORS)})
    # A sample can have several BioSamples; they very rarely disagree.
    con.execute("""create table samples as select (row_number() over (order by sample))::int as sid, * from (
        select sample, min(study_group) as study_group, min(study) as study, min(material) as material, min(habitat) as habitat, min(host_family) as host_family, min(biome) as biome
        from run_sample group by sample)""")
    con.execute(f"""copy (select s.*, p.primers_found from samples s left join (select study, any_value(primers_found) as primers_found from read_parquet('{papers}/study_status.parquet') group by 1) p
        using (study) order by sid) to '{out}' (format parquet)""")


def split(con, observations, folder):
    """The whole sequences of the listed runs, in parts that hold every row of a sequence. A pair whose two reads both cover it counts once.
    Runs of one sample are added up later, part by part: doing it here would hold every sequence at once."""
    con.execute(f"""copy (select right(o.region::varchar, 1)::tinyint as r, o.sequence, s.sid, o.copies - o.copies_mate as reads, md5_number_lower(o.sequence) % {PARTS} as part
          from read_parquet({observations!r}) o join run_sample using (run) join samples s using (sample)
          where o.region::varchar in ('ITS1', 'ITS2') and o.left_edge::varchar = 'closed' and o.right_edge::varchar = 'closed' and o.copies > o.copies_mate)
        to '{folder}' (format parquet, compression zstd, partition_by (r, part), overwrite_or_ignore)""")


def count(con, folder, likely_errors, region, out):
    os.makedirs(out, exist_ok=True)
    con.execute("create or replace temp table depth (sid int, reads bigint); create or replace temp table kept (sequence varchar, samples int, study_groups int, reads bigint)")
    parts = [p for p in (f"{folder}/r={region[-1]}/part={n}" for n in range(PARTS)) if os.path.isdir(p)]
    for part in parts:
        con.execute(f"create or replace temp table rows as select sequence, sid, sum(reads)::bigint as reads from read_parquet('{part}/*.parquet', hive_partitioning = false) group by all")
        con.execute("insert into depth select sid, sum(reads) from rows group by sid")
        con.execute(f"""insert into kept select sequence, count(*), count(distinct study_group), sum(reads)::bigint from rows join samples using (sid) group by sequence
            having count(*) >= {LEAST_SAMPLES} and count(distinct study_group) >= {LEAST_STUDIES} and sum(reads) >= {LEAST_READS}""")
    con.execute(f"copy (select sid, sum(reads)::bigint as reads from depth group by sid order by sid) to '{out}/depth.parquet' (format parquet)")
    con.execute(f"""create or replace temp table s as with ids as (select cast(substr(sha256(sequence), 1, 32) as uuid) as sequence_id128, * from kept)
        select (row_number() over (order by reads desc, sequence))::int as k, * from ids
        where sequence_id128 not in (select e.sequence_key from read_parquet('{likely_errors}') e semi join ids on ids.sequence_id128 = e.sequence_key where e.region = '{region}')""")
    con.execute(f"copy (select * from s order by k) to '{out}/sequences.parquet' (format parquet, compression zstd)")
    pieces = f"{folder}/found{region[-1]}"
    os.makedirs(pieces)
    for n, part in enumerate(parts):
        con.execute(f"copy (select distinct k, sid from read_parquet('{part}/*.parquet', hive_partitioning = false) join s using (sequence)) to '{pieces}/{n}.parquet' (format parquet, compression zstd)")
        shutil.rmtree(part)
    con.execute(f"copy (select k, sid from read_parquet('{pieces}/*.parquet')) to '{out}/found.parquet' (format parquet, compression zstd)")
    print(region, "sequences kept", con.execute("select count(*), count(*) filter (study_groups >= 5) from s").fetchone(), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("work")
    for name in ("runs", "terms", "papers", "observations", "likely-errors"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--memory", help="such as 24GB; what does not fit waits on the disk")
    a = p.parse_args()
    os.makedirs(a.work, exist_ok=True)
    con, folder = connect(a.work, a.memory), f"{a.work}/split"
    if os.path.exists(folder):
        raise SystemExit(f"{folder} exists: left by a run that stopped. Delete it first")
    samples(con, a.runs, a.terms, a.papers, f"{a.work}/samples.parquet")
    print("samples", con.execute("select count(*), count(distinct study_group) from samples").fetchone(), flush=True)
    split(con, a.observations, folder)
    for region in REGIONS:
        count(con, folder, a.likely_errors, region, f"{a.work}/{region}")
    shutil.rmtree(folder)


if __name__ == "__main__":
    main()
