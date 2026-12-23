import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
import screen  # noqa: E402

rnd = random.Random(3)


def dna(n):
    return "".join(rnd.choice("ACGT") for _ in range(n))


ITS1, ITS2 = dna(180), dna(200)
S58 = "AACAACGGATCTCTTGGTTCTGGCATCGATGAAGAACGCAGCGAAATGCGATAAGTAATGTGAATTGCAGAATTCAGTGAATCATCGAATCTTTGAACGCACATTGCGCCCCTTGGTATTCCGGGGGGCATG"
WHOLE = "AAGTCGTAACAAGGTTTCCGTAGGTGAACCTGCGGAAGGATCATTA" + ITS1 + S58 + ITS2 + "TTGACCTCAAATCAGGTAGGAGTACCC"


def test_trimmed_its(monkeypatch):
    trimmed = [[ITS2[20:170], ITS2[60:190].translate(screen.COMP)[::-1]]] * 60
    assert screen.call_reads(trimmed)["call"] == "unclear"
    monkeypatch.setattr(screen, "SPACERS", screen.spacer_pieces(">x\n" + WHOLE[:300] + "\n" + WHOLE[300:] + "\n"))
    got = screen.call_reads(trimmed)
    assert (got["call"], got["region"], got["fungal"]) == ("fungal ITS", "ITS2", 1)
    assert screen.call_reads([[ITS1[10:150]]] * 10 + [[dna(150)]] * 50)["call"] == "some fungal ITS"
    assert screen.call_reads([[S58]] * 60)["call"] != "unclear"
    assert screen.call_reads([[dna(200)] for _ in range(60)])["call"] == "unclear"


def test_pieces_leave_out_the_conserved_genes():
    pieces = screen.spacer_pieces(">x\n" + WHOLE + "\n")
    assert set(pieces.values()) == {"ITS1", "ITS2"}
    assert not any(p in S58 for p in pieces)
    assert all(p in ITS1 for p, n in pieces.items() if n == "ITS1")
