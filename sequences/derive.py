"""Place reads on ITS and count observations. Repeatable: it needs only the per-run files.

  python derive.py RUN DIR --flanks flanks.tsv

Reads the flank list cannot fully place are left for pyitsx: status "incomplete" or "unplaced" when the read was seen
2 or more times in the run, "deferred" when it was seen once. DIR/RUN.todo.fa lists the first kind.

With a windows-*.tsv list the reads are cut into the 18S and 28S windows of windows.py instead. Reads that hold none are "unplaced",
RUN.window_cuts.parquet says where the cuts are, and no RUN.todo.fa is written.

With --ends, reads the flanks leave unplaced are also tried against the ends of known sequences (ends.py). It is only for runs whose
conserved ends were trimmed off before deposit. Those placements have method "ends".

If the run's read_quality file was not kept, expected errors are carried over from the observations already in DIR for
every piece whose sequence, edges and copies did not change, and left empty for the rest.

The reads are cut in parts by --jobs processes, and counted by DuckDB, which writes to disk beyond --memory (such as 20GB).
"""
import argparse
import json
import shutil
import tempfile
from functools import lru_cache
from pathlib import Path

import duckdb
import numpy as np

import boundaries
import ends
import windows
from common import insert_sorted, reverse_complement, write_table
from write_run import SCHEMA, load, workers

PART = 50_000               # reads cut at a time


def region_errors(quality, start, end, reversed_):
    """Expected errors of oriented bases start..end from the 7-level quality (middle of each level)."""
    q = np.frombuffer(quality.encode(), np.uint8).astype(int) - 48
    q = q[::-1] if reversed_ else q
    return float(np.power(10.0, -(q[start:end] * 6 + 2.5) / 10).sum())


def pieces_of(reads, quality, flanks, rules=boundaries, trimmed=None):
    """reads: [(read_no, kind, sequence, copies)]. Yields (read_no, placement, pieces), pieces being the ITS parts to count.
    trimmed: (known ends, distances) for a run to cut with ends.py too."""
    its = rules is boundaries
    for no, kind, s, copies in reads:
        p, method = rules.place(s, flanks), "flanks"
        if trimmed and p.status == "unplaced":
            p, method = ends.place(s, *trimmed), "ends"
        status = p.status
        if its and status in ("unplaced", "incomplete", "conflict") and copies == 1:
            status = "deferred"
        oriented = reverse_complement(s) if p.reversed else s
        q = quality.get(no)
        found = boundaries.whole(boundaries.regions(oriented, p.cuts, flanks)) if its else windows.regions(oriented, p.cuts)
        yield no, (status, method if p.cuts else "", p.reversed, p.cuts), [
            (name, oriented[i:j], left, right, "" if q is None else region_errors(q, i, j, p.reversed), i, j)
            for name, i, j, left, right in found]


@lru_cache(1)
def flank_list(path, _changed):
    """The code that cuts with this list, boundaries or windows, and the list."""
    code = windows if windows.is_list(path) else boundaries
    return code, code.load(path)


def cut_part(run, directory, flanks_path, first, last, out, trimmed=None, rules=None):
    """Cut reads first..last, and write OUT.placements.parquet, OUT.pieces.parquet and OUT.todo.fa."""
    d, con = Path(directory), duckdb.connect()
    con.execute("set threads = 1")
    con.execute(SCHEMA)
    con.execute(PIECES)
    read = lambda name, cols: con.execute(
        f"select {cols} from '{d / run}.{name}.parquet' where read_no between ? and ? order by read_no", [first, last]).fetchall()
    reads = read("reads", "read_no, kind, sequence, copies")
    quality = dict(read("read_quality", "read_no, quality7")) if (d / f"{run}.read_quality.parquet").exists() else {}
    code, flanks = cutter(flanks_path)
    rules, placements, rows, cut = rules or rules_of(flanks_path), [], [], []
    with open(f"{out}.todo.fa", "w") as todo:
        for (no, kind, s, copies), (_, (status, method, rev, cuts), pieces) in zip(reads, pieces_of(reads, quality, flanks, code, trimmed)):
            placements.append((run, no, rules, status, method, "" if rev is None else rev,
                               *(cuts.get(b, "") for b in boundaries.ORDER)))
            rows += [(no, kind in ("joined", "single"), copies, *piece[:5]) for piece in pieces]
            cut += [(run, no, rules, name, "" if left == "open" else i, "" if right == "open" else j) for name, _, left, right, _, i, j in pieces]
            if code is boundaries and status in ("unplaced", "incomplete", "conflict"):
                todo.write(f">{run}.{no}\n{s}\n")
    load(con, "placements", "run, read_no, rules, status, method, reversed, ssu_end, s58_start, s58_end, lsu_start", placements)
    load(con, "pieces", "read_no, alone, copies, region, sequence, left_edge, right_edge, ee", rows)
    load(con, "window_cuts", "run, read_no, rules, region, cut_start, cut_end", cut if code is windows else [])
    write_table(con, "placements", f"{out}.placements.parquet")
    write_table(con, "window_cuts", f"{out}.window_cuts.parquet")
    write_table(con, "pieces", f"{out}.pieces.parquet")


PIECES = """create table pieces (read_no integer, alone boolean, copies integer, region region, sequence varchar, left_edge edge,
    right_edge edge, ee double)"""

# One pair is one count per region, and a complete read beats a partial one. When neither is complete, both are kept and the second
# is a mate. A read has at most one piece per region, so the two name a piece. The choice is made on those alone, so the sequences need not be sorted.
COUNTED = """create table counted as
    with piece as (select read_no * 16::bigint + enum_code(region::region) id, * from pieces_file),
    sides as (select p.rowid pair, p.copies, 0 side, x.id, x.region, x.left_edge = 'closed' and x.right_edge = 'closed' complete
            from pairs p join piece x on x.read_no = p.r1_no
        union all select p.rowid, p.copies, 1, x.id, x.region, x.left_edge = 'closed' and x.right_edge = 'closed'
            from pairs p join piece x on x.read_no = p.r2_no),
    ranked as (select *, row_number() over side k, bool_or(complete) over (partition by pair, region) any_complete
        from sides window side as (partition by pair, region order by complete desc, side)),
    chosen as (select id, sum(copies) copies, sum(if(k > 1, copies, 0)) mates from ranked where k = 1 or not any_complete group by id)
    select region, sequence, left_edge, right_edge, copies::bigint copies, 0::bigint mates, ee from piece where alone
    union all select region, sequence, left_edge, right_edge, c.copies, c.mates, ee from chosen c join piece using (id)"""


def cutter(flanks_path):
    return flank_list(str(flanks_path), Path(flanks_path).stat().st_mtime_ns)


def rules_of(flanks_path):
    return f"{Path(flanks_path).stem}+{cutter(flanks_path)[0].RULES}"


def derive(run, directory, flanks_path, jobs=1, memory=None, part=PART, out=None, ends_path=None):
    """jobs processes cut the reads, part reads at a time. The files do not depend on either. out: the folder to write to, if not directory.
    ends_path: known ends to try on reads the flanks leave unplaced."""
    d, flanks_path, rules = Path(directory), str(flanks_path), rules_of(flanks_path)
    to = Path(out or directory)
    to.mkdir(parents=True, exist_ok=True)
    trimmed = None
    if ends_path:
        if cutter(flanks_path)[0] is windows:
            raise ValueError("known ends are for ITS runs only")
        known = ends.load(ends_path)
        commonest = duckdb.execute(f"select sequence from '{d / run}.reads.parquet' order by copies desc, read_no limit {ends.SAMPLE}").fetchall()
        trimmed = known, ends.distances([s for s, in commonest], known)
        rules += f"+{Path(ends_path).stem}+{ends.RULES}"
    with tempfile.TemporaryDirectory(prefix=f".{run}.", dir=to) as work:
        con = duckdb.connect(f"{work}/db")
        con.execute(f"set temp_directory = '{work}/spill'")
        if memory:
            con.execute(f"set memory_limit = '{memory}'")
        con.execute(f"set threads = {jobs}")
        con.execute(SCHEMA)
        n = con.execute(f"select coalesce(max(read_no), 0) from '{d / run}.reads.parquet'").fetchone()[0]
        tasks = [(run, str(d), flanks_path, i + 1, i + part, f"{work}/{i // part:06}", trimmed, rules) for i in range(0, max(n, 1), part)]
        with workers(jobs if len(tasks) > 1 else 1) as start:
            for done in [start(cut_part, *t) for t in tasks]:
                done.result()
        con.execute(f"create view placed as select * from read_parquet('{work}/*.placements.parquet')")
        write_table(con, "(select * from placed order by read_no)", str(to / f"{run}.placements.parquet"))
        by_window = cutter(flanks_path)[0] is windows
        if by_window:
            write_table(con, f"(select * from read_parquet('{work}/*.window_cuts.parquet') order by read_no, region)", str(to / f"{run}.window_cuts.parquet"))
        con.execute(f"create view pieces_file as select * from read_parquet('{work}/*.pieces.parquet')")
        con.execute(f"insert into pairs select * from '{d / run}.pairs.parquet'")
        con.execute(COUNTED)
        old = to / f"{run}.observations.parquet"
        keep = not (d / f"{run}.read_quality.parquet").exists() and old.exists()
        kept = f"select region, sequence, left_edge, right_edge, copies, ee_mean, ee_min from '{old}'" if keep else \
            "select region, sequence, left_edge, right_edge, copies, ee_mean, ee_min from observations where false"
        con.execute(f"""create table result as
            with n as (select region, sequence, left_edge, right_edge, sum(copies)::int copies, sum(mates)::int copies_mate,
                fsum(ee * copies) / sum(copies) ee_mean, min(ee) ee_min from counted group by all)
            select ?::varchar run, ?::varchar rules, n.region::varchar region, n.sequence, n.left_edge, n.right_edge, n.copies, n.copies_mate,
                coalesce(n.ee_mean::float, k.ee_mean) ee_mean, coalesce(n.ee_min::float, k.ee_min) ee_min
            from n left join ({kept}) k on k.region::varchar = n.region::varchar and k.sequence = n.sequence and k.copies = n.copies
                and k.left_edge::varchar = n.left_edge::varchar and k.right_edge::varchar = n.right_edge::varchar""", [run, rules])
        insert_sorted(con, "observations", "result", "region", ", left_edge, right_edge")
        write_table(con, "observations", str(old))
        if not by_window:
            with open(to / f"{run}.todo.fa", "wb") as f:
                for _, _, _, _, _, name, *_ in tasks:
                    with open(f"{name}.todo.fa", "rb") as g:
                        shutil.copyfileobj(g, f)
        return {"reads": dict(con.execute("select status, count(*) from placed group by 1 order by 2 desc, 1").fetchall()),
                "observations": con.execute("select count(*) from result").fetchone()[0]}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("run")
    p.add_argument("directory")
    p.add_argument("--flanks", required=True)
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--memory")
    p.add_argument("--out", help="folder to write to, if not DIR. Keeps the windows of an ITS run apart from its ITS files")
    p.add_argument("--ends", help="list of known ITS ends, for a run whose conserved ends were trimmed off")
    a = p.parse_args()
    print(json.dumps(derive(a.run, a.directory, a.flanks, a.jobs, a.memory, out=a.out, ends_path=a.ends)))


if __name__ == "__main__":
    main()
