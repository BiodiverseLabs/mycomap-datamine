"""Shared pieces: orientation, identifiers, Parquet output."""
import hashlib
import os
import uuid

COMPLEMENT = str.maketrans("ACGTURYSWKMBDHVN", "TGCAAYRSWMKVHDBN")


def reverse_complement(s):
    return s.translate(COMPLEMENT)[::-1]


def sequence_id(oriented):
    """ID of a trimmed, 5'->3' sequence. seqhesion's tip ID is its first 16 hex digits."""
    return hashlib.sha256(oriented.encode()).hexdigest()


def sequence_key(oriented):
    """First 128 bits of sequence_id, for joins and sorting."""
    return uuid.UUID(sequence_id(oriented)[:32])


def read_id(s):
    """seqhesion's input ID of an untrimmed read: the same for both strands."""
    return min(sequence_id(s), sequence_id(reverse_complement(s)))


def write_table(con, table, path):
    """Write a table to Parquet, so that a half-written file never carries the final name."""
    con.execute(f"copy {table} to '{path}.tmp' (format parquet, compression zstd)")
    os.replace(path + ".tmp", path)


def read_runs(con, path):
    """Load runs.csv (from run_list.py) as the table run_info. A study without a study_group is its own group."""
    con.execute("create or replace table run_info as select * from read_csv(?, all_varchar = true)", [str(path)])
    have = {r[0] for r in con.execute("describe run_info").fetchall()}
    for column in ("platform", "center", "study_group"):
        if column not in have:
            con.execute(f"alter table run_info add column {column} varchar")
    con.execute("update run_info set study_group = study where study_group is null")


def insert_sorted(con, table, source, group, tail="", rows=None):
    """Insert source into table, ordered by group, copies (most first), sequence and tail, a slice at a time.

    DuckDB cannot sort whole reads that are larger than its memory, so each slice is made small enough. rows: the most in a slice."""
    text = f"{group}::varchar"
    if rows is None:
        n, bases = con.execute(f"select count(*), sum(length(sequence)) from {source}").fetchone()
        rows = max(1, int(memory_limit(con) / 8 / (bases / n + 100))) if n else 1
    counts = con.execute(f"select {group}, copies, count(*) from {source} group by all order by 1, 2 desc").fetchall()
    slices = []                                     # [group, most copies, fewest copies, rows]
    for g, copies, n in counts:
        if slices and slices[-1][0] == g and slices[-1][3] + n <= rows:
            slices[-1][2:] = [copies, slices[-1][3] + n]
        else:
            slices.append([g, copies, copies, n])
    for g, most, fewest, n in slices:
        where, values, edges = f"{text} = ? and copies between ? and ?", [str(g), fewest, most], [None, None]
        if n > rows:                                # so many with the same number of copies: split them by sequence
            sample = sorted(x for x, in con.execute(
                f"select sequence from {source} where {where} order by random() limit 2000", values).fetchall())
            pieces = 2 * n // rows + 1
            edges = [None, *sorted({sample[len(sample) * i // pieces] for i in range(1, pieces)}), None]
        for low, high in zip(edges, edges[1:]):
            limits = [(c, v) for c, v in ((" and sequence >= ?", low), (" and sequence < ?", high)) if v is not None]
            con.execute(f"insert into {table} select * from {source} where {where}{''.join(c for c, _ in limits)} "
                        f"order by copies desc, sequence{tail}", values + [v for _, v in limits])


def memory_limit(con):
    value, unit = con.execute("select current_setting('memory_limit')").fetchone()[0].split()
    return float(value) * 1024 ** ("bytes", "KiB", "MiB", "GiB", "TiB").index(unit)
