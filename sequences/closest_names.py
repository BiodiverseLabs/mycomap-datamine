"""Name repeated sequences by their closest named reference, and count the names by place.

    python closest_names.py COUNTED LIKELY_ERRORS REFERENCES CLOSEST OUT [--parts 128] [--memory 90GB]

COUNTED        what site/edition/public.py wrote: samples.parquet, and sequences/ and found/ with one file for each part
LIKELY_ERRORS  likely_errors.parquet from likely_errors.py. Sequences in it get no name.
REFERENCES     for M, T, U, G and N, and A for the first four together: X.ITS1.seg and X.ITS2.seg, and beside each X.ITS1.names.tsv with number,
               name, genus, records, one record. M is MycoMap's specimens named to species (or with a provisional name), T GenBank's types,
               U UNITE, G specimens named only to genus, and N everything that is no fungus.
               Also places.parquet: biosample, place (a number), for the outdoor samples with a known state.
CLOSEST        the program search/src/bin/closest.rs

A sequence gets a name when it is complete, in two or more samples, in at least one of those places, and 99.2% or more like a reference by
adjusted identity. M is asked first, then T, then U; all names equally close are kept. It gets none when something that is no fungus is as close.
Plants and animals would otherwise take the name of the nearest fungus.

OUT gets these parquet files, which site/edition/place_names.py reads:

named         each named sequence: key (its number in COUNTED), region, tier (M, T or U), edits, scored, k (the first 128 bits of its ID),
              samples, studies, here (samples in a place), names, record, nonfungal
groups        g, tier, names: sequences with the same closest names are one group
samples       number, study_group, place
group_sample  g, sample, reads, seqs
group_place   g, place, n, top (the three sequences in the most studies)
other         sequences in two or more studies without a name, 95% or more like some reference
other_place   the same by genus and place (-1 is everywhere), where all the closest names agree on the genus
"""
import argparse
import os
import subprocess

import duckdb

NAMED = 0.8  # percent different, at most
OTHER = 5
SHORTEST, LONGEST = 60, 1500
# How far to look by plain count, in percent, for matches within NAMED, NONFUNGAL and OTHER percent by adjusted identity.
LOOK = {NAMED: 4, 1.5: 4, OTHER: 7}
NONFUNGAL = 1.5
TIERS = "MTU"


def tsv(path, columns):
    return f"read_csv('{path}', delim = '\t', header = false, quote = '', auto_detect = false, columns = {columns})"


class Names:
    def __init__(self, counted, errors, references, closest, work, parts, memory):
        self.counted, self.errors, self.references, self.closest, self.work, self.parts = counted, errors, references, closest, work, parts
        self.con = duckdb.connect(f"{work}/names.duckdb")
        self.con.execute(f"set memory_limit = '{memory}'; set temp_directory = '{work}/spill'; set preserve_insertion_order = false")

    def write(self, query, path):
        self.con.execute(f"copy ({query}) to '{path}' (format csv, header false, delimiter '\t', quote '')")

    def queries(self, pattern):
        return tsv(f"{self.work}/{pattern}", "{'key': 'bigint', 'bases': 'varchar'}")

    def match(self, tier, region, source, table, percent):
        """Fills `table` with the closest references of the sequences in `source`."""
        out = f"{self.work}/{table}.tsv"
        with open(out, "w") as f:
            cat = subprocess.Popen(f"cat {self.work}/{source}", shell=True, stdout=subprocess.PIPE)
            subprocess.run([self.closest, f"{self.references}/{tier}.ITS{region}.seg", str(percent), str(LOOK[percent])], stdin=cat.stdout, stdout=f, check=True)
            if cat.wait():
                raise SystemExit(f"could not read {source}")
        self.con.execute(f"create or replace table {table} as select * from {tsv(out, "{'key': 'bigint', 'edits': 'int', 'scored': 'int', 'refs': 'varchar'}")}")
        print(f"{tier} ITS{region} {percent}%: {self.con.execute(f'select count(*) from {table}').fetchone()[0]:,} matched", flush=True)

    def candidates(self):
        con = self.con
        con.execute(f"create table sample as select s.*, p.place from '{self.counted}/samples.parquet' s left join '{self.references}/places.parquet' p using (biosample)")
        con.execute(f"create table flagged as select distinct sequence_key as k from '{self.errors}'")
        con.execute("create table candidate (key bigint, region tinyint, k uuid, samples int, studies int, here int)")
        for i in range(self.parts):
            con.execute(f"""create or replace temp table c as
                with n as (select key, count(*)::int as samples, count(distinct study_group)::int as studies, count(*) filter (place is not null)::int as here
                    from '{self.counted}/found/{i}.parquet' f join sample s on s.number = f.sample group by key),
                s as (select key, region::tinyint as region, substr(hex(id), 1, 32)::uuid as k, sequence from '{self.counted}/sequences/{i}.parquet'
                    where open_ends = 0 and length(sequence) between {SHORTEST} and {LONGEST})
                select s.key, region, s.k, samples, studies, here, sequence from s join n using (key) anti join flagged on flagged.k = s.k where here > 0 and samples > 1""")
            con.execute("insert into candidate select key, region, k, samples, studies, here from c")
            for region in (1, 2):
                self.write(f"select key, sequence from c where region = {region}", f"{self.work}/all.{region}.{i}.tsv")
        print("to name (region, sequences, in 2+ studies):", con.execute("select region, count(*), count(*) filter (studies > 1) from candidate group by region order by region").fetchall(), flush=True)

    def name(self, out):
        con = self.con
        con.execute("create table hit (key bigint, region tinyint, tier varchar, edits int, scored int, refs varchar)")
        for region in (1, 2):
            source = f"all.{region}.*.tsv"
            for tier in TIERS:
                self.match(tier, region, source, "found_now", NAMED)
                con.execute(f"insert into hit select key, {region}, '{tier}', edits, scored, refs from found_now")
                rest = f"rest.{region}.{tier}.tsv"
                self.write(f"select key, bases from {self.queries(source)} anti join found_now using (key)", f"{self.work}/{rest}")
                source = rest
            self.write(f"select key, bases from {self.queries(f'all.{region}.*.tsv')} semi join (select key from hit where region = {region}) using (key)", f"{self.work}/named.{region}.tsv")
            self.match("N", region, f"named.{region}.tsv", f"nonfungal{region}", NONFUNGAL)
        columns = "{'n': 'int', 'name': 'varchar', 'genus': 'varchar', 'records': 'int', 'record': 'varchar'}"
        con.execute("create table reference as " + " union all ".join(
            f"select '{t}' as tier, {r}::tinyint as region, * from {tsv(f'{self.references}/{t}.ITS{r}.names.tsv', columns)}" for t in TIERS + "A" for r in (1, 2)))
        # Two shares of differences are compared as products.
        con.execute("""create table named as
            with one as (select key, name, sum(records) as records, min(record) as record
                from (select key, region, tier, unnest(string_split(refs, ','))::int as n from hit) join reference using (tier, region, n) group by key, name),
            called as (select key, list_sort(list(name)) as names, arg_max(record, records) as record from one group by key),
            other as (select * from nonfungal1 union all select * from nonfungal2)
            select h.key, h.region, h.tier, h.edits, h.scored, c.k, c.samples, c.studies, c.here, names, record, coalesce(o.edits * h.scored <= h.edits * o.scored, false) as nonfungal
            from hit h join candidate c using (key) join called using (key) left join other o using (key)""")
        con.execute("create table grp as select row_number() over (order by tier, names)::int as g, tier, names from (select distinct tier, names from named where not nonfungal)")
        con.execute("create table member as select key, region, studies, k, g from named join grp using (tier, names) where not nonfungal")
        con.execute("create table group_sample (g int, sample int, reads bigint, seqs int)")
        con.execute("create table group_place (g int, place int, key bigint, samples int, studies int)")
        for i in range(self.parts):
            con.execute(f"""create or replace temp table z as select g, key, f.sample, f.reads, s.place, s.study_group
                from '{self.counted}/found/{i}.parquet' f join member using (key) join sample s on s.number = f.sample where s.place is not null""")
            con.execute("insert into group_sample select g, sample, sum(reads)::bigint, count(*)::int from z group by all")
            con.execute("insert into group_place select g, place, key, count(*)::int, count(distinct study_group)::int from z group by all")
        for query, name in (
                ("from named", "named"), ("from grp", "groups"), ("select number, study_group, place from sample where place is not null", "samples"),
                ("select g, sample, sum(reads)::bigint as reads, sum(seqs)::int as seqs from group_sample group by all", "group_sample"),
                ("""select g, place, count(*)::int as n, list({'k': k, 'region': region, 'samples': p.samples, 'studies': p.studies, 'all': m.studies}
                    order by p.studies desc, p.samples desc, m.studies desc, k)[:3] as top from group_place p join member m using (g, key) group by all""", "group_place")):
            con.execute(f"copy ({query}) to '{out}/{name}.parquet' (compression zstd)")

    def others(self, out):
        con = self.con
        for region in (1, 2):
            self.write(f"select key, bases from {self.queries(f'rest.{region}.U.tsv')} semi join (select key from candidate where studies > 1) using (key)", f"{self.work}/other.{region}.tsv")
            self.match("A", region, f"other.{region}.tsv", f"near{region}", OTHER)
            self.match("N", region, f"other.{region}.tsv", f"near_nonfungal{region}", OTHER)
        con.execute("""create table other as
            with near as (select 1::tinyint as region, * from near1 union all select 2, * from near2),
            nonfungal as (select * from near_nonfungal1 union all select * from near_nonfungal2),
            called as (select key, list_sort(list(distinct genus)) as genera, arg_max(name, records) as name, arg_max(record, records) as record
                from (select key, region, unnest(string_split(refs, ','))::int as n from near) join (from reference where tier = 'A') using (region, n) group by key)
            select key, near.region, near.edits, near.scored, c.k, c.samples, c.studies, genera, name, record
            from near join candidate c using (key) join called using (key) left join nonfungal o using (key) where not coalesce(o.edits * near.scored <= near.edits * o.scored, false)""")
        con.execute("create table other_place (genus varchar, place int, key bigint, samples int, studies int)")
        for i in range(self.parts):
            con.execute(f"""insert into other_place select genera[1], s.place, key, count(*)::int, count(distinct s.study_group)::int
                from '{self.counted}/found/{i}.parquet' f join other using (key) join sample s on s.number = f.sample where s.place is not null and len(genera) = 1 group by all""")
        con.execute("insert into other_place select genus, -1, key, sum(p.samples)::int, any_value(o.studies) from other_place p join other o using (key) group by genus, key")
        con.execute(f"copy other to '{out}/other.parquet' (compression zstd)")
        con.execute(f"""copy (select genus, place, count(*)::int as n, count(*) filter (o.edits * 1000 <= {NAMED * 10:.0f} * o.scored)::int as only_genus,
            list({{'k': k, 'region': o.region, 'samples': p.samples, 'studies': p.studies, 'name': o.name, 'pct': floor(1000 - 1000.0 * o.edits / o.scored) / 10}}
                order by p.studies desc, p.samples desc, k)[:20] as top from other_place p join other o using (key) group by all) to '{out}/other_place.parquet' (compression zstd)""")


def main(counted, errors, references, closest, out, parts=128, memory="90GB"):
    work = f"{out}.work"
    os.makedirs(work)  # an earlier run's files would be mixed in
    os.makedirs(out, exist_ok=True)
    names = Names(counted, errors, references, closest, work, parts, memory)
    names.candidates()
    names.name(out)
    names.others(out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ("counted", "errors", "references", "closest", "out"):
        p.add_argument(a)
    p.add_argument("--parts", type=int, default=128)
    p.add_argument("--memory", default="90GB")
    main(**vars(p.parse_args()))
