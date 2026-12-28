"""The sorted wells of an old run, with the specimens as MycoMap.org has them today."""
import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import sorted_wells  # noqa: E402

READ = "@r\nACGT\n+\nIIII\n"


@pytest.fixture
def downloads(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()

    def save(name, text):
        (d / name).write_bytes(gzip.compress(text.encode()))
    # MM1 was sorted as iNat 11 and belongs to 12 today. MM2 is of the rerun, MM5 shares its place with MM4.
    save("links.tsv.gz", "\n".join("\t".join(r) for r in [("mm_id", "observation", "run_name", "plate", "well"), ("MM1", "inat:12", "Run075_Summary", "03", "07"), ("MM2", "inat:20", "Rerun075_Summary", "03", "08"),
                                   ("MM4", "inat:40", "ONT075-BH1", "04", "01"), ("MM5", "inat:50", "Run075_Summary", "04", "01"), ("MM6", "inat:12", "Run090_Summary", "01", "01")]) + "\n")
    save("names.tsv.gz", "\n".join("\t".join(r) for r in [("mm_id", "record_read", "flags"), ("MM1", "main", ""), ("MM2", "", "low,wrong"), ("MM4", "main", ""), ("MM5", "main", ""), ("MM6", "other", "contaminant")]) + "\n")
    save("sequences.fasta.gz", "".join(f">lcl|MM{n} x\nACGT\n{'ACGT'[n % 4]}\n" for n in (1, 2, 4, 5, 6)))
    return d


def made(tmp_path, downloads, *names):
    folder = tmp_path / "wells"
    (folder / "ITS1F-ITS4").mkdir(parents=True)
    (folder / "ITS1F-ITS4" / "ONT03.07-G01-iNat11.fastq").write_text(READ)
    for n in names:
        (folder / n).write_text(READ)
    return sorted_wells.main("Run075", [folder], downloads, "specimux")


def test_a_well_holds_the_specimen_that_mycomap_has_there_today(tmp_path, downloads):
    info, said, _ = made(tmp_path, downloads, "sample_ONT03.07-G01-CM24-1-iNat11.fastq")
    well, = info["wells"]
    assert (well["plate"], well["well"], well["observation"], well["sequences"]) == ("3", "7", "inat:12", [1, 6]), "with its sequences of every run"
    assert said["another one in the file's name"] == 1 and len(well["reads"]) == 1, "and the subfolders are not read"
    assert [(s["id"], s["record_read"], s["flags"], s["bases"]) for s in info["sequences"]] == [(1, "main", [], "ACGTC"), (6, "other", ["contaminant"], "ACGTG")]


def test_the_name_of_the_file_counts_only_for_a_public_specimen_that_is_nowhere_else_in_the_run(tmp_path, downloads):
    info, _, _ = made(tmp_path, downloads, "ONT03.08-H01--iNat20.fastq", "ONT03.09-A02--iNat12.fastq", "ONT03.10-B02-iNat99.fastq", "ONT03.11-C02-DD-3.fastq")
    assert [w["observation"] for w in info["wells"]] == ["inat:20", "", "", ""], "a rerun is another run"


def test_two_specimens_at_one_place_are_not_guessed_between(tmp_path, downloads):
    info, said, _ = made(tmp_path, downloads, "ONT04.01-A01-iNat40.fastq")
    assert info["wells"][0]["observation"] == "" and said["two specimens at one place"] == 1


def test_a_file_of_several_wells_belongs_to_none(tmp_path, downloads):
    info, _, odd = made(tmp_path, downloads, "ONT03.07-G01-iNat11_ONT03.08-H01-iNat20.fastq", "unknown.fastq", "Index.txt")
    assert info["wells"] == [] and odd == ["ONT03.07-G01-iNat11_ONT03.08-H01-iNat20.fastq", "unknown.fastq"]
