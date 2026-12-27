"""Read the sequences of a BLAST nucleotide database without BLAST. MycoMap.org publishes its Trash only as one.

The files are described in the "BLAST Database Format" notes of NCBI's C++ toolkit. This reads what `makeblastdb -parse_seqids` writes, versions 4 and 5,
in one volume: .nin says where each header and each sequence begins, .nhr holds the headers, and .nsq the bases, four to a byte. A sequence with other
letters than A, C, G and T has a list of them after its bases."""
import re
import struct

FOUR = ["".join("ACGT"[b >> s & 3] for s in (6, 4, 2, 0)) for b in range(256)]
LETTERS = "-ACMGRSVTWYHKDBN"  # a bit for each of A, C, G and T


def unpack(packed, others):
    left = packed[-1] & 3  # the last byte says how many bases it holds
    bases = "".join([FOUR[b] for b in packed[:-1]]) + FOUR[packed[-1]][:left]
    if not others:
        return bases
    count, = struct.unpack(">I", others[:4])
    out = list(bases)
    if count >> 31:  # two words each, for long sequences
        for a, start in struct.iter_unpack(">II", others[4:4 + 4 * (count & 0x7FFFFFFF)]):
            length = (a >> 16 & 0xFFF) + 1
            out[start:start + length] = LETTERS[a >> 28] * length
    else:
        for a, in struct.iter_unpack(">I", others[4:4 + 4 * count]):
            start, length = a & 0xFFFFFF, (a >> 24 & 15) + 1
            out[start:start + length] = LETTERS[a >> 28] * length
    return "".join(out)


def read(stem):
    """Yields the MM number and the bases of every sequence of the database `stem`.nin, `stem`.nhr and `stem`.nsq."""
    with open(f"{stem}.nin", "rb") as f:
        index = f.read()
    version, kind = struct.unpack(">II", index[:8])
    if version not in (4, 5) or kind:
        raise ValueError(f"{stem} is not a nucleotide database of a version this can read")
    at = 12 if version == 5 else 8
    for _ in range(3 if version == 5 else 2):  # its title, its other index, its date
        length, = struct.unpack(">I", index[at:at + 4])
        at += 4 + length
    n, = struct.unpack(">I", index[at:at + 4])
    at += 16  # that, how many bases in all, and the longest
    headers, sequences, others = (struct.unpack(f">{n + 1}I", index[at + i * 4 * (n + 1):at + (i + 1) * 4 * (n + 1)]) for i in range(3))
    with open(f"{stem}.nhr", "rb") as f:
        names = f.read()
    with open(f"{stem}.nsq", "rb") as f:
        packed = f.read()
    for i in range(n):
        name = re.search(rb"MM\d+", names[headers[i]:headers[i + 1]])
        if not name:
            raise ValueError(f"sequence {i} of {stem} has no MM number")
        yield name[0].decode(), unpack(packed[sequences[i]:others[i]], packed[others[i]:sequences[i + 1]])
