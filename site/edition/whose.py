"""Whose DNA a sequence from a specimen's well is, by the validated sequences of that specimen on MycoMap.org.

A record can have a second sequence beside its main one. Most are another copy of the same organism's ITS, but of about 81,000 specimens with one, some 3,200 have one that is
over 10% from the main one, mostly 30% to 70% (2026-12-29): that is another organism, so it doesn't count as the specimen's own."""
import edlib

OWN, OTHER = 0.03, 0.10
# The bases that a mixed letter of a consensus may stand for
MIXED = [(letter, base) for letter, bases in dict(R="AG", Y="CT", S="CG", W="AT", K="GT", M="AC", B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT").items() for base in bases]


def differs(bases, own):
    """The share of bases that differ from the nearest of a specimen's validated sequences, whose mixed letters agree with each base they stand for."""
    return min((edlib.align(bases, s, additionalEqualities=MIXED)["editDistance"] / max(len(bases), len(s)) for s in own), default=None)


def own_of(mains, seconds):
    """The sequences of one region that stand for a specimen: its main ones, and those second ones that are no other organism's. Without a main one nothing can tell."""
    return set(mains) | {s for s in seconds if not mains or differs(s, mains) <= OTHER}


def whose(bases, own):
    """Whose DNA it is, by a specimen's validated sequences. Without one nothing can be called its own or another's."""
    d = differs(bases, own)
    return "unsorted" if d is None else "own" if d <= OWN else "other" if d > OTHER else "unclear"
