"""Cut stored observations again with a longer flank list, without their reads.

  python recut.py IN.parquet OUT.parquet --flanks flanks-2026-12-26.tsv --recut ../search/target/release/recut

IN and OUT are observations (schema.sql). OUT has the same rows, but a piece with one open edge ends at the boundary there if the new flanks show it.
A stored piece holds all that its read had beyond the open edge, so the cut is the one the whole read would get. Pieces cut at both ends never change.

Two things need the reads and are not done here: reads in which no boundary was found (they are not in observations), and a region that shows only now
beside another one of the same read. A cut piece has no error estimate, because the stored one is over the longer piece.
"""
import argparse
import os
import subprocess
import tempfile
from pathlib import Path

import duckdb

ONE_OPEN = """region::varchar in ('ITS1', 'ITS2') and (left_edge::varchar, right_edge::varchar) in (('open', 'closed'), ('closed', 'open'))"""


def recut(source, out, flanks, program, memory="4GB", threads=2):
    """(pieces with an open edge, those that are whole now, reads in them)"""
    out = Path(out)
    with tempfile.TemporaryDirectory(prefix=f".{out.stem}.", dir=out.parent) as work:
        con = duckdb.connect(f"{work}/db")
        con.execute(f"set memory_limit = '{memory}'; set threads = {threads}; set temp_directory = '{work}/spill'; set preserve_insertion_order = false")
        con.execute(f"""create table piece as select row_number() over () as n, * from (
            select distinct region::varchar region, left_edge::varchar = 'open' as at_left, sequence from read_parquet('{source}') where {ONE_OPEN})""")
        con.execute(f"""copy (select n, region, if(at_left, 'left', 'right'), sequence from piece)
            to '{work}/pieces.tsv' (format csv, header false, delimiter '\t', quote '')""")
        with open(f"{work}/pieces.tsv") as i, open(f"{work}/cuts.tsv", "w") as o:
            subprocess.run([str(program), str(flanks)], stdin=i, stdout=o, check=True)
        os.remove(f"{work}/pieces.tsv")
        con.execute(f"""create table cut as select region, at_left, sequence, substr(sequence, (a + 1)::bigint, (b - a)::bigint) made from piece
            join read_csv('{work}/cuts.tsv', delim = '\t', header = false, auto_detect = false, columns = {{'n': 'bigint', 'a': 'int', 'b': 'int'}}) using (n)""")
        pieces, whole = con.execute("select (select count(*) from piece), (select count(*) from cut)").fetchone()
        con.execute("drop table piece")
        con.execute(f"""create table counted (reads hugeint)""")
        con.execute(f"""insert into counted select sum(copies - copies_mate) from read_parquet('{source}') o join cut c
            on c.region = o.region::varchar and c.sequence = o.sequence and c.at_left = (o.left_edge::varchar = 'open') where {ONE_OPEN.replace('region::', 'o.region::')}""")
        con.execute(f"""copy (select o.* replace (coalesce(c.made, o.sequence) as sequence, if(c.made is null, left_edge::varchar, 'closed') as left_edge,
                if(c.made is null, right_edge::varchar, 'closed') as right_edge, if(c.made is null, ee_mean, null) as ee_mean, if(c.made is null, ee_min, null) as ee_min)
            from read_parquet('{source}') o left join cut c on c.region = o.region::varchar and c.sequence = o.sequence and c.at_left = (o.left_edge::varchar = 'open')
                and {ONE_OPEN.replace('region::', 'o.region::')}) to '{work}/out.parquet' (format parquet, compression zstd)""")
        same = con.execute(f"select (select count(*) from read_parquet('{source}')) = (select count(*) from read_parquet('{work}/out.parquet'))").fetchone()[0]
        if not same:
            raise RuntimeError(f"{source}: rows were lost")
        reads = con.execute("select coalesce(reads, 0) from counted").fetchone()[0]
        os.replace(f"{work}/out.parquet", out)
    return pieces, whole, int(reads)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("source")
    p.add_argument("out")
    p.add_argument("--flanks", required=True)
    p.add_argument("--recut", required=True)
    p.add_argument("--memory", default="4GB")
    p.add_argument("--threads", type=int, default=2)
    a = p.parse_args()
    pieces, whole, reads = recut(a.source, a.out, a.flanks, a.recut, a.memory, a.threads)
    print(f"{a.source}: {whole} of {pieces} open pieces are whole now, with {reads} reads")


if __name__ == "__main__":
    main()
