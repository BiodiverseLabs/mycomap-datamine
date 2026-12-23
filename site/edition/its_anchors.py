"""Where ITS1, 5.8S and ITS2 lie in a specimen's sequence, found by conserved stretches of fungal ribosomal DNA, a few errors allowed.

The search cuts by the flank list (sequences/). These less exact places are used where the list finds nothing, to turn a
sequence round that was read backwards, and to tell which sequences hold ITS at all."""
import edlib

CODES = {"R": "AG", "Y": "CT", "S": "CG", "W": "AT", "K": "GT", "M": "AC", "B": "CGT", "D": "AGT", "H": "ACT", "V": "ACG", "N": "ACGT"}
EQUAL = [(code, base) for code, bases in CODES.items() for base in bases]
OTHER_STRAND = ("ACGTRYSWKMBDHVN", "TGCAYRSWMKVHDBN")
COMPLEMENT = str.maketrans(*OTHER_STRAND)
SSU_END, LSU_START = "GGAAGGATCATTA", "TTGACCTCRRATCAGGTAG"
# 5.8S from its start to its end.
FIRST, MIDDLE, LATER, LAST = "AACTTTCAACAACGGATCTCTTGG", "GATGAAGAACGCAGCGAAATGCGATA", "AATTGCAGAATTCAGTGAATCATCGAATCTTTGAA", "GCATGCCTGTTTGAGTGTCATT"
LEAST = 40  # bases between two boundaries, for a region to count as whole
COLUMNS = ("orientation", "anchors_58S", "ssu_end", "start_58S", "end_58S", "lsu_start", "its1", "its2", "region")


def find(anchor, bases, errors):
    """The first best place of an anchor: start, end and errors."""
    r = edlib.align(anchor, bases, mode="HW", task="locations", k=errors, additionalEqualities=EQUAL)
    return (r["locations"][0][0] or 0, r["locations"][0][1] + 1, r["editDistance"]) if r["editDistance"] >= 0 else None


def one_way(bases):
    first, middle, later, last = find(FIRST, bases, 6), find(MIDDLE, bases, 6), find(LATER, bases, 8), find(LAST, bases, 5)
    known = first or middle or later
    # An anchor counts only where it stands in the right order around the others.
    if middle and first and not 0 < middle[0] - first[0] < 80 and first[2] > 3:
        first = None
    start = first[0] if first else max(0, middle[0] - 45) if middle else None
    reached = next((x[1] for x in (later, middle, first) if x), None)
    if last and reached is not None and not -5 < last[0] - reached < 60:
        last = None
    end = last[1] if last else min(len(bases), later[1] + 38) if later else None
    ssu = None
    if start is None or start >= len(SSU_END):
        at = find(SSU_END, bases if start is None else bases[:start], 1)
        ssu = at[1] if at else None
    past = end or 0
    at = find(LSU_START, bases[past:], 4)
    lsu = past + at[0] if at else None
    anchors = sum(x is not None for x in (first, middle, later, last))
    if anchors < 1 or known is None:
        start = end = None
    its1 = its2 = "none"
    if ssu and start and start - ssu >= LEAST:
        its1 = "full"
    elif (start and start >= 50) or (ssu and start is None and len(bases) - ssu >= 50):
        its1 = "partial"
    if lsu and end and lsu - end >= LEAST:
        its2 = "full"
    elif (end and lsu is None and len(bases) - end >= 50) or (lsu and end is None and lsu >= 50):
        its2 = "partial"
    return anchors, ssu, start, end, lsu, its1, its2


def locate(bases):
    """COLUMNS for one sequence. With orientation "-", the places are those in its other strand."""
    found, way = one_way(bases), "+"
    if found[0] < 2:
        turned = one_way(bases.translate(COMPLEMENT)[::-1])
        if turned[0] > found[0] or (turned[0] == found[0] == 0 and found[5:] == ("none", "none") != turned[5:]):
            found, way = turned, "-"
    anchors, *_, its1, its2 = found
    if (its1, its2) == ("full", "full"):
        region = "full ITS"
    elif "none" not in (its1, its2):
        region = "ITS1+ITS2, an end missing"
    elif its1 != "none" or its2 != "none":
        region = "ITS1 only" if its1 != "none" else "ITS2 only"
    else:
        region = "5.8S only" if anchors > 1 else "not located"
    return (way, *found, region)
