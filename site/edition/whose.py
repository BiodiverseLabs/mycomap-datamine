"""Whose DNA a sequence from a specimen's well is, by the validated sequences of that specimen on MycoMap.org.

A record can have a second sequence beside its main one. Most are another copy of the same organism's ITS, but of about 81,000 specimens with one, some 3,200 have one that is
over 10% from the main one, mostly 30% to 70% (2026-12-29): that is another organism, so it doesn't count as the specimen's own."""
import edlib

OWN, OTHER = 0.03, 0.10
# The reads of a find: those that are exactly it, or the reads it was rebuilt from where every one of them has an error
READS = "case when reads = 0 then used else reads end"
COMMONER = 5  # a sequence this many times as common, and a few bases away, explains another as its error
# The bases that a mixed letter of a consensus may stand for
MIXED = [(letter, base) for letter, bases in dict(R="AG", Y="CT", S="CG", W="AT", K="GT", M="AC", B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT").items() for base in bases]


def differs(bases, own):
    """The share of bases that differ from the nearest of a specimen's validated sequences, whose mixed letters agree with each base they stand for."""
    return min((edlib.align(bases, s, additionalEqualities=MIXED)["editDistance"] / max(len(bases), len(s)) for s in own), default=None)


def own_of(mains, seconds):
    """The sequences of one region that stand for a specimen: its main ones, and those second ones that are no other organism's. Without a main one nothing can tell."""
    return set(mains) | {s for s in seconds if not mains or differs(s, mains) <= OTHER}


def alike(a, b):
    """Whether two sequences could be one organism's: at most OWN of their bases differ."""
    most = int(OWN * max(len(a), len(b)))
    return abs(len(a) - len(b)) <= most and edlib.align(a, b, k=most)["editDistance"] >= 0


def stands_alone(found):
    """The doubtful sequences of one well and region that stand for DNA no kept sequence of the well shows. found: [(bases, exact reads, reads it was rebuilt from, standing, error_of)]

    A doubtful sequence is within a few bases of a commoner read, and most are errors beside a kept sequence that shows the same DNA. But long ITS, and that of older noisy runs, may have
    no read without an error. Then any read is commoner than the rebuilt sequence, and all that stands for the DNA would be called an error. So the best supported one counts,
    unless the commoner read has more support than an error would leave it."""
    support = {bases: max(exact, used or 0) for bases, exact, used, *_ in found}
    shown, out = [f[0] for f in found if f[3] == "kept"], set()
    for bases, _, _, standing, error_of in sorted(found, key=lambda f: (-support[f[0]], f[0])):
        if standing == "doubtful" and support.get(error_of, 0) < COMMONER * support[bases] and not any(alike(bases, s) for s in shown):
            shown.append(bases)
            out.add(bases)
    return out


def kept_after_all(con, folder):
    """{(well, region, bases)} that stand alone in a run that was cleaned before `stands_alone` was there. In later runs it finds nothing more."""
    wells = {}
    for well, region, *found in con.execute(f"""select well, region, sequence, reads, used, standing, error_of from '{folder}/finds.parquet'
            where standing in ('kept', 'doubtful') or (well, region, sequence) in (select (well, region, error_of) from '{folder}/finds.parquet' where standing = 'doubtful')""").fetchall():
        wells.setdefault((well, region), []).append(found)
    return {(*at, bases) for at, found in wells.items() if any(f[3] == "doubtful" for f in found) for bases in stands_alone(found)}


def whose(bases, own):
    """Whose DNA it is, by a specimen's validated sequences. Without one nothing can be called its own or another's."""
    d = differs(bases, own)
    return "unsorted" if d is None else "own" if d <= OWN else "other" if d > OTHER else "unclear"
