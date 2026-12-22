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
