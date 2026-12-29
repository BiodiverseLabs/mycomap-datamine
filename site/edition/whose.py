"""Whose DNA a sequence from a specimen's well is, by the validated sequences of that specimen on MycoMap.org. As in ../../specimens/wells.py."""
import edlib

OWN, OTHER = 0.03, 0.10
# The bases that a mixed letter of a consensus may stand for
MIXED = [(letter, base) for letter, bases in dict(R="AG", Y="CT", S="CG", W="AT", K="GT", M="AC", B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT").items() for base in bases]


def differs(bases, own):
    """The share of bases that differ from the nearest of a specimen's validated sequences, whose mixed letters agree with each base they stand for."""
    return min((edlib.align(bases, s, additionalEqualities=MIXED)["editDistance"] / max(len(bases), len(s)) for s in own), default=None)


def whose(bases, own):
    """Whose DNA it is, by a specimen's validated sequences. Without one nothing can be called its own or another's."""
    d = differs(bases, own)
    return "unsorted" if d is None else "own" if d <= OWN else "other" if d > OTHER else "unclear"
