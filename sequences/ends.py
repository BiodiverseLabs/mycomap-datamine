"""Cut ITS pieces in runs whose conserved ends were trimmed off before the reads were deposited.

  python ends.py learn 'observations/*.parquet' > ends-DATE.tsv      list the ends of known complete sequences
  python derive.py RUN DIR --flanks LIST --ends ends-DATE.tsv        use them

Trimming the primers can take away the flanks that boundaries.py looks for. What is left on the gene side is the few bases
between the primer and the boundary, so in one run the boundary sits the same number of bases from the end of every read. The number is
learned from the run's commonest reads, by looking near their ends for the first and last 16 bases of ITS1 and ITS2 sequences
that were already seen complete in 2 or more runs. A read is then cut there only if it has such a known end at exactly that place.

So a read that starts or stops inside the region stays partial, and a read with no known end stays unplaced: with the gene
gone, nothing else shows that it is ITS. Sequences unlike anything seen before are therefore missed in these runs.

Only reads that the flank list leaves unplaced are tried. Their placements have method "ends".
"""
import argparse
import collections
import csv
import sys

from boundaries import K, MIN_REGION, Placement
from common import reverse_complement

RULES = 1
REGIONS = {"ITS1": ("ssu_end", "s58_start"), "ITS2": ("s58_end", "lsu_start")}
LEFT = {left for left, _ in REGIONS.values()}
BOUNDARIES = [b for pair in REGIONS.values() for b in pair]
FARTHEST = 20                  # gene bases that may be left at the end of a read
SAMPLE = 5000                  # commonest reads of a run that show where its boundaries are
MIN_SHOWING = 20               # different reads that must show the same place
MIN_AGREE = 0.5                # share of the reads with a known end that must show it
MIN_PIECES = 5                 # different known ends that must show it, and twice as many as show any other place


def load(path):
    """{16 bases: boundaries they are the known end of}"""
    ends = collections.defaultdict(set)
    with open(path) as f:
        for r in csv.DictReader(f, delimiter="\t"):
            ends[r["bases"]].add(r["boundary"])
    return dict(ends)


def end_at(s, boundary, distance):
    """The 16 ITS bases beside a boundary that is distance bases from the end of s."""
    if boundary in LEFT:
        return s[distance:distance + K]
    return s[len(s) - distance - K:len(s) - distance] if len(s) >= distance + K else ""


def distances(reads, ends):
    """{boundary: bases between the end of the read and the boundary}, for the boundaries the run's reads agree on. The primers
    were trimmed the same way whichever strand was read, so both strands count together."""
    pieces, shown, showing = collections.defaultdict(set), collections.Counter(), collections.Counter()
    for read in reads:
        strands = read, reverse_complement(read)
        for boundary in BOUNDARIES:
            found = {}
            for distance in range(FARTHEST + 1):
                for s in strands:
                    piece = end_at(s, boundary, distance)
                    if boundary in ends.get(piece, ()):
                        found.setdefault(distance, set()).add(piece)
            showing[boundary] += bool(found)
            for distance, some in found.items():
                pieces[boundary, distance] |= some
                shown[boundary, distance] += 1
    agreed = {}
    for boundary in BOUNDARIES:
        # A few known ends are listed a base off, so one common fungus can point beside the true place. Different ends decide.
        ranked = sorted(((len(some), -d) for (b, d), some in pieces.items() if b == boundary), reverse=True)
        if not ranked:
            continue
        n, distance = ranked[0][0], -ranked[0][1]
        clear = len(ranked) == 1 or n >= 2 * ranked[1][0]
        if clear and n >= MIN_PIECES and shown[boundary, distance] >= max(MIN_SHOWING, MIN_AGREE * showing[boundary]):
            agreed[boundary] = distance
    return agreed


def place(s, ends, run_distances):
    """Placement of a read the flanks could not place. Conflict if it fits both strands or both regions."""
    fits = {}
    for rev, oriented in ((False, s), (True, reverse_complement(s))):
        for region, sides in REGIONS.items():
            cuts = {}
            for boundary in sides:
                distance = run_distances.get(boundary)
                if distance is not None and boundary in ends.get(end_at(oriented, boundary, distance), ()):
                    cuts[boundary] = distance if boundary in LEFT else len(s) - distance
            start, end = cuts.get(sides[0], 0), cuts.get(sides[1], len(s))
            if cuts and end - start >= MIN_REGION:
                fits[rev, region] = cuts
    if not fits:
        return Placement("unplaced", None, {})
    if len(fits) > 1:
        return Placement("conflict", None, {})
    (rev, _), cuts = next(iter(fits.items()))
    return Placement("placed", rev, cuts)


def learn(observations, out, min_runs=2):
    import duckdb
    con = duckdb.connect()
    known = f"""(select region::varchar region, sequence, count(distinct run) from read_parquet(?)
        where region::varchar in ('ITS1', 'ITS2') and left_edge::varchar = 'closed' and right_edge::varchar = 'closed'
            and length(sequence) >= {MIN_REGION} group by all having count(distinct run) >= {min_runs})"""
    con.execute(f"create table known as select * from {known}", [observations])
    sides = " union all ".join(f"select '{b}' boundary, {cut} bases from known where region = '{region}'"
                               for region, pair in REGIONS.items()
                               for b, cut in zip(pair, (f"sequence[1:{K}]", f"sequence[-{K}:]")))
    rows = con.execute(f"select boundary, bases, count(*) from ({sides}) where bases not similar to '.*[^ACGT].*' "
                       "group by all order by 1, 3 desc, 2").fetchall()
    out.write("boundary\tbases\tsequences\n")
    out.writelines("\t".join(map(str, r)) + "\n" for r in rows)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["learn"])
    p.add_argument("observations", help="observations files, as a DuckDB glob")
    learn(p.parse_args().observations, sys.stdout)


if __name__ == "__main__":
    main()
