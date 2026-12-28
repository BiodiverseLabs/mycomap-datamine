"""Make voucher_sequences.parquet from the files MycoMap.org publishes every night (https://mycomap.org/data-downloads).

    python voucher_files.py DOWNLOADS OUT [EARLIER]

DOWNLOADS  a folder with the files in FILES, under those names
OUT        the file to write: one row for each sequence, with its record's name, place and flags
EARLIER    a file made before. The places of ITS1 and ITS2 are copied from it for the sequences whose bases are the same
"""
import contextlib
import csv
import gzip
import multiprocessing
import os
import sys
from concurrent.futures import ProcessPoolExecutor

import duckdb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
from its_anchors import COLUMNS, OTHER_STRAND, locate  # noqa: E402

# The names of the files in MycoMap.org's list, and what they are called here.
FILES = {"mycomap-blast-fasta": "sequences.fasta.gz", "mycomap-sequences": "names.tsv.gz", "specimen-links": "links.tsv.gz",
         "validated-records": "records.csv.gz", "type-specimens": "types.csv.gz"}
NOT_ITS = "('not located', '5.8S only')"
# A validated record has at most two sequences in `sequence_ids`. Its others, in `other_sequence_ids` or known by their observation, were
# collected at the same place on the same day, so they get these from it too, unless they are flagged as something else's.
PLACE = ("observed_on", "country", "state", "latitude", "longitude", "coordinates_obscured", "fungarium_specimen")
SOMETHING_ELSE = "(contaminant|non[-_ ]?target|wrong)"
SITES = {"iNaturalist": "inat", "MO Observations": "mo", "MyCoPortal": "mp", "MycoPortal": "mp"}  # `source` of a record: how an observation there begins


def fasta(path):
    name, bases = None, []
    with gzip.open(path, "rt") as f:
        for line in f:
            if line.startswith(">"):
                if name:
                    yield name, "".join(bases).upper()
                name, bases = line[1:].split()[0].removeprefix("lcl|"), []
            else:
                bases.append(line.strip())
    if name:
        yield name, "".join(bases).upper()


def main(downloads, out, earlier=None, con=None):
    """`con` is a new connection to DuckDB, for a caller that limits its memory."""
    con, bases = con or duckdb.connect(), f"{out}.bases.tsv"
    con.execute("set preserve_insertion_order = true")
    with open(bases, "w", newline="") as f:
        csv.writer(f, delimiter="\t", lineterminator="\n").writerows(fasta(f"{downloads}/{FILES['mycomap-blast-fasta']}"))
    con.execute(f"create table fasta as select * from read_csv('{bases}', delim = '\t', header = false, quote = '', columns = {{'mm_id': 'varchar', 'bases': 'varchar'}})")
    os.remove(bases)
    turned = "reverse(translate(bases, '{}', '{}'))".format(*OTHER_STRAND)
    places = ", ".join(COLUMNS)
    con.execute(f"create table located (mm_id varchar, orientation varchar, {', '.join(f'{c} int' for c in COLUMNS[1:6])}, its1 varchar, its2 varchar, region varchar)")
    if earlier:
        con.execute(f"""insert into located select mm_id, {places} from fasta join '{earlier}' e using (mm_id)
            where e.sequence = case orientation when '-' then {turned} else bases end""")
    new = con.execute("select mm_id, bases from fasta where mm_id not in (select mm_id from located) order by mm_id").fetchall()
    # A night brings a few hundred. Only the first time are there enough to share out; DuckDB has threads, so not by forking.
    with ProcessPoolExecutor(mp_context=multiprocessing.get_context("spawn")) if len(new) > 20_000 else contextlib.nullcontext() as pool, open(bases, "w", newline="") as f:
        found = pool.map(locate, (b for _, b in new), chunksize=500) if pool else (locate(b) for _, b in new)
        csv.writer(f, delimiter="\t", lineterminator="\n").writerows((i, *places) for (i, _), places in zip(new, found))
    con.execute(f"insert into located select * from read_csv('{bases}', auto_detect = false, delim = '\t', header = false, columns = {{'mm_id': 'varchar', 'orientation': 'varchar', "
                + ", ".join(f"'{c}': '{'int' if c in COLUMNS[1:6] else 'varchar'}'" for c in COLUMNS[1:]) + "}) ")
    os.remove(bases)

    read = lambda name, form: f"read_csv('{downloads}/{FILES[name]}', header = true, all_varchar = true, null_padding = false, {form})"
    tabs, commas = "delim = '\t', quote = '', escape = ''", "delim = ',', quote = '\"', escape = '\"', parallel = false"
    con.execute(f"create table types as select split_part(trim(accession), '.', 1) as accession, regexp_extract(mycoportal_number, '\\d+') as occid from {read('type-specimens', commas)} where annotated_as_type = 'Yes'")
    con.execute(f"create table numbers as select mm_id, any_value(record_number) as record_number, any_value(run_name) as run_name, any_value(plate) as plate, any_value(well) as well from {read('specimen-links', tabs)} where mm_id <> '' group by mm_id")
    con.execute(f"create table validated as select row_number() over () as place, * exclude (place) from {read('validated-records', commas)}")
    lists = [c for c in ("sequence_ids", "other_sequence_ids") if con.execute("select count(*) from duckdb_columns() where table_name = 'validated' and column_name = ?", (c,)).fetchone()[0]]
    ids = " union all ".join(f"select unnest(string_split_regex(trim({c}), '\\s+')) as mm_id, {n} as other, * from validated where {c} <> ''" for n, c in enumerate(lists))
    # A sequence listed on two records goes with the first.
    con.execute(f"""create table records as select mm_id, other, {', '.join(PLACE)}, scientific_name as record_name from ({ids}) where mm_id <> ''
        qualify row_number() over (partition by mm_id order by other, place) = 1""")
    # A validated record can hold a site's copy of a sequence in place of the lab's own read with the same bases. The copy isn't in the FASTA file, so the read stands
    # in for it where both are of one observation and the read has the record's name.
    has_copies = con.execute(f"select count(*) from (describe select * from {read('specimen-links', tabs)}) where column_name = 'copy_of_sequence_id'").fetchone()[0]
    con.execute(f"""create table stands_in as select distinct 'MM' || l.copy_of_sequence_id as mm_id, l.observation, r.scientific_name as name from ({ids}) r
        join {read('specimen-links', tabs)} l on l.sequence_id = ltrim(r.mm_id, 'M') where r.other = 0 and l.copy_of_sequence_id <> '' and l.observation <> ''"""
                if has_copies else "create table stands_in (mm_id varchar, observation varchar, name varchar)")
    site = " ".join(f"when '{source}' then '{start}:'" for source, start in SITES.items())
    con.execute(f"""create table observations as select * from (select case source {site} end || source_id as observation, place, {', '.join(PLACE)} from validated) where observation is not null
        qualify row_number() over (partition by observation order by place) = 1""")
    not_its = f"regexp_matches(coalesce(s.flags, ''), '{SOMETHING_ELSE}')"
    own = {c: f"case when r.mm_id is null then o.{c} else r.{c} end" for c in PLACE}
    con.execute(f"""copy (select *, type_by_accession or type_by_mycoportal as is_type from (
        select l.mm_id, length(f.bases) as length, l.* exclude (mm_id), case orientation when '-' then {turned} else bases end as sequence,
               s.* exclude (mm_id, length, sequence_id) replace (coalesce(s.genbank_accession, '') as genbank_accession, coalesce(s.flags, '') as flags, coalesce(s.observation, '') as observation,
                   coalesce(s.observation_url, '') as observation_url, coalesce(s.genus, '') as genus, coalesce(s.family, '') as family, coalesce(s."order", '') as "order"),
               coalesce(n.record_number, '') as record_number, coalesce(n.run_name, '') as run_name, coalesce(n.plate, '') as plate, coalesce(n.well, '') as well,
               r.record_name, {', '.join(f"({x}){'::double' if c in ('latitude', 'longitude') else ''} as {c}" for c, x in own.items())},
               split_part(trim(coalesce(s.genbank_accession, '')), '.', 1) in (select accession from types) as type_by_accession,
               coalesce(s.observation like 'mp:%' and substr(s.observation, 4) in (select occid from types where occid <> ''), false) as type_by_mycoportal,
               s.in_reference_set = 'yes' and l.region not in {NOT_ITS} as pilot_core,
               s.on_validated_record <> 'yes' and (f.mm_id, s.observation, s.name) in (select (mm_id, observation, name) from stands_in) as validated_by_copy
          from fasta f join located l using (mm_id) join {read('mycomap-sequences', tabs)} s using (mm_id) left join numbers n using (mm_id) left join records r on r.mm_id = f.mm_id and not (r.other = 1 and {not_its})
               left join observations o on o.observation = s.observation and not {not_its}
        ) order by substr(mm_id, 3)::bigint) to '{out}' (format parquet, compression zstd)""")
    print(f"{len(new):,} new or changed sequences of {con.execute('select count(*) from fasta').fetchone()[0]:,}", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    main(*sys.argv[1:])
