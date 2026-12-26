"""Turn the MycoMap voucher and type files into ITS1 and ITS2 search segments, with a table of which record has which.

    python prepare_vouchers.py VOUCHERS_DIR FLANKS OUT_DIR [LEAVE_OUT]

Writes ITS1.seg, ITS2.seg and links.parquet (region, number, open_ends, cut, record). `number` is the sequence's place in the
segment. `cut` says how the boundary was found: flanks (the list that also cuts the reads) or motifs (the voucher file's
own, less exact cut, used where the list finds nothing; both ends then count as open).

LEAVE_OUT is a file with one record ID a line, such as reads suspected of being chimeras or of sitting on the wrong specimen.
"""
import os
import subprocess
import sys

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "target", "release", "its-search")
OPEN = "(case left_edge when 'open' then 1 else 0 end + case right_edge when 'open' then 2 else 0 end)"
MIN_BASES = 40


def cut(rows, flanks, out):
    """Cut a tab-separated file in one process per processor."""
    parts = os.cpu_count() or 1
    subprocess.run(["split", "-n", f"l/{parts}", "-d", rows, rows + "."], check=True)
    jobs = []
    for i in range(parts):
        with open(f"{rows}.{i:02}") as source, open(f"{out}.{i:02}", "w") as target:
            jobs.append(subprocess.Popen([TOOL, "cut", flanks], stdin=source, stdout=target))
    if any([job.wait() for job in jobs]):
        sys.exit("cutting failed")
    return [f"{out}.{i:02}" for i in range(parts)]


def main(vouchers, flanks, out, leave_out=None, con=None):
    """`con` is a new connection to DuckDB, for a caller that limits its memory."""
    work = os.path.join(out, "work")
    os.makedirs(work, exist_ok=True)
    con = con or duckdb.connect()
    con.execute(f"""create table records as
        select mm_id as record, sequence, start_58S, end_58S, ssu_end, lsu_start, its1, its2
          from '{vouchers}/voucher_sequences.parquet'
        union all
        select accession, sequence, start_58S, end_58S, ssu_end, lsu_start, its1, its2
          from '{vouchers}/type_sequences.parquet' where length(sequence) < 10000""")
    if leave_out:
        listed = [(line.strip(),) for line in open(leave_out) if line.strip()]
        con.execute("create table leave_out (record varchar)")
        con.executemany("insert into leave_out values (?)", listed)
        gone = con.execute("delete from records where record in (select record from leave_out)").fetchone()[0]
        print(f"{gone:,} of {len(listed):,} listed records left out")
    raw = os.path.join(work, "raw.tsv")
    con.execute(f"copy (select record, sequence from records) to '{raw}' (header false, delimiter '\t', quote '')")
    names = "{'record': 'varchar', 'status': 'varchar', 'region': 'varchar', 'left_edge': 'varchar', 'right_edge': 'varchar', 'bases': 'varchar'}"
    pieces = cut(raw, flanks, os.path.join(work, "pieces.tsv"))
    con.execute(f"create table cuts as select * from read_csv({pieces}, auto_detect=false, delim='\t', header=false, quote='', columns={names})")
    con.execute(f"""create table pieces as
        select record, region, {OPEN} as open_ends, 'flanks' as cut, bases from cuts
         where region is not null and 'missed' not in (left_edge, right_edge)""")
    for region, start, end in (("ITS1", "ssu_end", "start_58S"), ("ITS2", "end_58S", "lsu_start")):
        con.execute(f"""insert into pieces
            select record, '{region}', 3, 'motifs', sequence[coalesce({start}, 0) + 1 : coalesce({end}, length(sequence))] as bases
              from records where {region.lower()} <> 'none' and length(bases) >= {MIN_BASES}
               and record not in (select record from pieces where region = '{region}')""")
    parts = []
    for region in ("ITS1", "ITS2"):
        source, numbers = (os.path.join(work, f"{region}.{x}.tsv") for x in ("pieces", "numbers"))
        con.execute(f"""copy (select record, open_ends, bases from pieces where region = '{region}')
                        to '{source}' (header false, delimiter '\t', quote '')""")
        with open(source) as i, open(numbers, "w") as o:
            subprocess.run([TOOL, "build", os.path.join(out, f"{region}.seg")], stdin=i, stdout=o, check=True)
        parts.append(f"""select '{region}' as region, number, open_ends, cut, record from read_csv('{numbers}', auto_detect=false, delim='\t',
            header=false, quote='', columns={{'record': 'varchar', 'number': 'integer'}})
            join pieces using (record) where region = '{region}'""")
    con.execute(f"copy ({' union all '.join(parts)} order by all) to '{out}/links.parquet' (format parquet, compression zstd)")
    print(con.sql(f"""select region, open_ends, cut, count(*) as records, count(distinct number) as sequences
                        from '{out}/links.parquet' group by all order by all"""))


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__)
    main(*sys.argv[1:])
