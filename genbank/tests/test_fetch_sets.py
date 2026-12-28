import contextlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import fetch_sets  # noqa: E402
from test_fetch import ENTRY  # noqa: E402


def test_sets_of_its_and_of_fungal_18s_and_28s_are_wanted(monkeypatch):
    titles = {"KAAA00000000": ("TLS: soil metagenome internal transcribed spacer 1", "unclassified"), "KAAB00000000": ("TLS: fungal sp. large subunit ribosomal RNA", "Eukaryota; Fungi"),
              "KAAC00000000": ("TLS: soil metagenome 18S ribosomal RNA", "unclassified"), "KAAD00000000": ("TLS: uncultured fungus 28S ribosomal RNA, internal transcribed spacer 2", "Eukaryota; Fungi"),
              "KAAE00000000": ("TLS: uncultured bacterium 16S ribosomal RNA", "Bacteria")}
    entries = [ENTRY.format(title=title, version=f"{name}.1").replace("Eukaryota; Fungi", lineage) for name, (title, lineage) in titles.items()]
    monkeypatch.setattr(fetch_sets.genbank, "find", lambda term: (len(entries), {}))
    monkeypatch.setattr(fetch_sets, "ask", lambda *_, **__: f"<GBSet>{''.join(entries)}</GBSet>")
    pool = contextlib.nullcontext()
    pool.map = map
    assert {name: s["of"] for name, s in fetch_sets.sets(pool).items()} == {"KAAA00000000": "its", "KAAB00000000": "genes", "KAAD00000000": "its"}
