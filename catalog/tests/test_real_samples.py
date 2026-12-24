import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from real_samples import norm, read_counts, repeats, units  # noqa: E402


def count(rows):
    return len({u for u, _ in units(rows).values()})


def test_one_record_for_a_whole_study():
    # SRP241995: 149 samples filed under one BioSample
    assert count([(f"R{i}", "S", "B", f"{41221 + i:06}", "MiSeq of Soil Fungi") for i in range(149)]) == 149


def test_repeats_in_a_registered_study_are_one_sample():
    rows = [(f"R{b}_{i}", "S", f"B{b}", f"Bee{b}_Rep{i}_ITS1-F", "bee") for b in range(20) for i in range(3)]
    assert count(rows) == 20


def test_pcr_replicates_and_markers_are_one_sample():
    assert count([(f"R{i}", "S", "B", f"StP2_FITS_PCR_replicate{i}", "") for i in range(48)]) == 1
    assert norm("KM38_ITS1") == norm("KM38_ITS2") == norm("KM38")
    assert norm("CMN3B_S16_L001_R1_001.fastq.gz") == norm("CMN3B_S39_L001_R1_001.fastq.gz")


def test_numbers_that_name_samples_are_kept():
    assert norm("DOE23-ITS-1-1") != norm("DOE23-ITS-2-1")
    assert norm("Lib1") != norm("Lib2")
    assert count([(f"R{i}", "S", "B", f"FuAg{i // 5}Rep{i % 5}", "") for i in range(40)]) == 40


def test_qsip_fractions_are_one_sample():
    assert count([(f"R{i}", "S", "B", f"N56{i:02}_ITS", f"N56 qSIP fraction {i}") for i in range(13)]) == 1


def test_no_names():
    assert count([(f"R{i}", "S", "B", None, "x") for i in range(3)]) == 1
    assert count([(f"R{i}", "S", "B", "Fungal-1", "x") for i in range(96)]) == 96
    assert count([("R1", "S", None, None, None), ("R2", "S", None, None, None)]) == 2


def test_same_data_deposited_again():
    rows = [("ERR9", "B", 147572, 36), ("ERR10", "B", 147572, 36), ("ERR11", "B", 5000, 1), ("ERR12", "C", 147572, 36)]
    assert repeats([(*r, False) for r in rows]) == {"ERR10": "ERR9"}
    assert repeats([("R1", "B", 105, 1, False), ("R2", "B", 105, 1, False)]) == {}


def test_a_mislabelled_copy_is_the_repeat():
    assert repeats([("ERR9", "B", 147572, 36, True), ("ERR10", "B", 147572, 36, False)]) == {"ERR9": "ERR10"}


def test_read_counts():
    pairs = [(f"ERR{i}", "E", "PAIRED", 1000 + 2 * i) for i in range(6)]
    assert read_counts(pairs, {})["ERR1"] == 501              # both mates were counted
    odd = pairs[:-1] + [("ERR5", "E", "PAIRED", 1011)]
    assert read_counts(odd, {})["ERR1"] == 1002
    many = [(f"ERR{i}", "E", "PAIRED", 1000 + 2 * i) for i in range(99)] + [("ERR99", "E", "PAIRED", 1011)]
    assert (read_counts(many, {})["ERR1"], read_counts(many, {})["ERR99"]) == (501, 1011)
    assert read_counts([("SRR1", "S", "PAIRED", 1000)] * 6, {})["SRR1"] == 1000
    rows = [("SRR1", "S", "PAIRED", None), ("SRR2", "S", "PAIRED", 0), ("SRR3", "S", "PAIRED", 7)]
    assert read_counts(rows, {"SRR1": 10, "SRR3": 99}) == {"SRR1": 10, "SRR2": None, "SRR3": 7}


def test_a_sample_registered_again_for_each_sequencing_run():
    names = [(f"SE400_3_L0{r}_lj{i}" if r > 2 else f"lj{i}_run{r}") for i in range(20) for r in (1, 2, 3, 4)]
    assert count([(f"R{n}", "S", f"B{n}", n, "") for n in names]) == 20
    names = [f"myc_run{r}_{i}" for i in range(20) for r in (1, 2)]  # may be two plates, so left alone
    assert count([(f"R{n}", "S", f"B{n}", n, "") for n in names]) == 40
    assert count([(f"R{i}", "S", f"B{i}", f"PE150-{i}_ITS", "") for i in range(9)]) == 9
