import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "benchmark"))
import mock


def test_published_figures_come_out_of_the_files():
    found = mock.score(mock.read_mock())
    counts = lambda label, *who: [found[label][w] for w in who]
    assert counts("chimera", "rows", "ours", "dada2", "uchime2", "uchime3", "vsearch_long", "uchime") == [2025, 1881, 1884, 1622, 1529, 1528, 1065]
    assert counts("chimera, 3 pieces", "rows", "ours", "dada2") == [170, 79, 118]
    assert counts("member", "rows", "ours") == [1151, 0]
    assert counts("near member", "rows", "ours", "dada2") == [56191, 99, 12053]


def test_labels_come_from_the_members_alone():
    data, members = mock.read_mock(), mock.read_members()
    some = {k: data[k] for k in [("SRR5314337", "ITS1"), ("SRR7109409", "ITS2")]}
    some = {k: v[:150] for k, v in some.items()}
    assert mock.check_labels(some, members) == 0


def test_example_on_the_website(capsys):
    mock.example(mock.read_mock(), mock.read_members())
    said = capsys.readouterr().out
    assert "join between bases 95 and 110, 8 differences from the nearer parent, in 32 datasets" in said
