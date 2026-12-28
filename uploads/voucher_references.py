"""Make the naming references of MycoMap's validated specimens: the ones that vote in names.py.

  python voucher_references.py VOUCHERS ITS_SEARCH OUT --flanks ../sequences/flanks-2026-12-27.tsv [--leave-out IDS]

VOUCHERS  a folder with voucher_sequences.parquet, made by ../site/edition/voucher_files.py from MycoMap.org's nightly files, linked_observations.csv and
          type_sequences.parquet
IDS       MycoMap numbers of sequences to leave out, one on a line, such as suspected chimeras

OUT gets M.ITS1.seg and M.ITS2.seg (for the programs in ../search), and M.ITS1.names.parquet and M.ITS2.names.parquet with a row for each sequence, name and
specimen: number in the segment, name, whether it names a species, genus, family, phylum, kingdom, the MycoMap number of one record, the specimen, and how many
records it has.

A sequence is used when its specimen is validated, MycoMap has it in its reference set, and it isn't rejected or flagged as a contaminant, the wrong specimen,
from a mycotroph's host or of low quality. One that a validated record holds only as another site's copy of the same bases (validated_by_copy) is used too, if it is of a fungus
with a genus: MycoMap's reference set has neither the copy nor the read. Names are MycoMap's current ones. Only pieces cut at both ends are used, as in references.py.
"""
import argparse
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb
import pandas as pd

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "sequences"), str(HERE.parent / "site" / "edition"), str(HERE.parent / "edition")]  # the last on the site's server
import boundaries  # noqa: E402
import names  # noqa: E402
from common import reverse_complement  # noqa: E402
from references import LONGEST, SHORTEST  # noqa: E402
from specimens import specimens  # noqa: E402

BLOCKING = "(contaminant|non[-_ ]?target|wrong|low|mycotroph)"
COLUMNS = ("number", "name", "named", "genus", "family", "phylum", "kingdom", "record", "specimen", "records")


def cut(task):
    rows, flanks = task
    flanks, out = boundaries.load(flanks), []
    for record, s in rows:
        p = boundaries.place(s, flanks)
        if not p.cuts:
            continue
        s = reverse_complement(s) if p.reversed else s
        for region, i, j, left, right in boundaries.regions(s, p.cuts, flanks):
            if region != "ITS" and left == right == "closed" and SHORTEST <= j - i <= LONGEST and set(s[i:j]) <= set("ACGTRYSWKMBDHVN"):
                out.append((region, record, s[i:j]))
    return out


def validated(con, vouchers):
    """The rule, in SQL, for the sequences that are on a validated record. Voucher files made before 2026-12-29 don't say which are there only as a copy."""
    columns = {c for c, *_ in con.execute(f"describe select * from '{vouchers}/voucher_sequences.parquet'").fetchall()}
    return "v.on_validated_record = 'yes'" + (" or v.validated_by_copy" if "validated_by_copy" in columns else "")


def used(con, vouchers):
    """Makes the table `used`: record, sequence, name, ranks and specimen (a number) of each sequence that votes."""
    specimens(con, vouchers)
    rule = validated(con, vouchers)
    con.execute(f"""create table used as select v.mm_id as record, v.sequence, trim(v.name) as name, coalesce(v.genus, '') as genus, coalesce(v.family, '') as family,
            coalesce(v.phylum, '') as phylum, dense_rank() over (order by s.specimen) as specimen
        from '{vouchers}/voucher_sequences.parquet' v join specimens s on s.id = v.mm_id
        where ({rule}) and (v.in_reference_set = 'yes' or v.on_validated_record <> 'yes' and v.kingdom = 'Fungi' and v.genus <> '') and v.validation <> 'rejected' and not regexp_matches(lower(v.flags), '{BLOCKING}') and trim(v.name) <> ''
          and v.mm_id not in (select id from left_out)""")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("vouchers", "its_search", "out"):
        p.add_argument(x)
    p.add_argument("--flanks", required=True)
    p.add_argument("--leave-out")
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    con = duckdb.connect()
    con.register("left_out", pd.DataFrame({"id": Path(a.leave_out).read_text().split() if a.leave_out else []}, dtype=str))
    used(con, a.vouchers)
    rows, jobs = con.execute("select record, sequence from used order by record").fetchall(), os.cpu_count()
    with ProcessPoolExecutor(jobs) as ex:
        pieces = [r for part in ex.map(cut, [(rows[i::16 * jobs], a.flanks) for i in range(16 * jobs)]) for r in part]
    con.register("pieces", pd.DataFrame(pieces, columns=["region", "record", "bases"]))
    con.create_function("is_species", names.is_species, ["VARCHAR"], "BOOLEAN")
    for region in ("ITS1", "ITS2"):
        bases = [s for s, in con.execute("select distinct bases from pieces where region = ? order by 1", [region]).fetchall()]
        text = "".join(f"{i}\t0\t{s}\n" for i, s in enumerate(bases))
        done = subprocess.run([a.its_search, "build", f"{a.out}/M.{region}.seg"], input=text, capture_output=True, text=True, check=True).stdout
        con.register("numbers", pd.DataFrame([(bases[int(k)], int(n)) for k, n in (x.split("\t") for x in done.splitlines())], columns=["bases", "number"]))
        con.execute(f"""copy (select number, name, is_species(name) as named, any_value(genus) as genus, any_value(family) as family, any_value(phylum) as phylum, 'Fungi' as kingdom,
                arg_min(record, substr(record, 3)::bigint) as record, specimen, count(*)::int as records
            from pieces join numbers using (bases) join used using (record) where region = '{region}' group by number, name, specimen order by number, name, specimen)
            to '{a.out}/M.{region}.names.parquet' (format parquet, compression zstd)""")
        print(region, "%d sequences of %d specimens, %d names" % con.execute(
            f"select count(distinct number), count(distinct specimen), count(distinct name) filter (named) from '{a.out}/M.{region}.names.parquet'").fetchone(), flush=True)


if __name__ == "__main__":
    main()
