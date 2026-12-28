"""Which of MycoMap's sequences vote on a name."""
import sys
from pathlib import Path

import duckdb
import pandas as pd

sys.path[:0] = [str(Path(__file__).parent.parent)]
import voucher_references  # noqa: E402

COLUMNS = "mm_id name on_validated_record in_reference_set validation flags observation"
ROWS = [
    ("MM1", "Amanita alba", "yes", "yes", "verified", "", "inat:1"),
    ("MM2", "Amanita alba", "yes", "yes", "not_assessed", "", "inat:1"),
    ("MM3", "Amanita alba", "yes", "yes", "verified", "", "mo:7"),
    ("MM4", "Amanita alba", "no", "yes", "verified", "", "inat:4"),
    ("MM5", "Amanita alba", "yes", "no", "verified", "", "inat:5"),
    ("MM6", "Amanita alba", "yes", "yes", "rejected", "", "inat:6"),
    ("MM7", "Amanita alba", "yes", "yes", "verified", "Non-target", "inat:7"),
    ("MM8", "Amanita alba", "yes", "yes", "verified", "", "inat:8"),
    ("MM9", " ", "yes", "yes", "verified", "", "inat:9"),
]


def test_only_validated_reference_sequences_vote(tmp_path):
    rows = pd.DataFrame(ROWS, columns=COLUMNS.split()).assign(sequence="ACGT", genus="Amanita", family="Amanitaceae", phylum="Basidiomycota", kingdom="Fungi", record_number="", genbank_accession="")  # noqa: F841
    types = pd.DataFrame({"accession": ["X1"]})  # noqa: F841
    duckdb.execute(f"copy (from rows) to '{tmp_path}/voucher_sequences.parquet'; copy (from types) to '{tmp_path}/type_sequences.parquet'")
    (tmp_path / "linked_observations.csv").write_text("mo,inat\n7,1\n")
    # A record can hold a site's copy in place of the lab's read. The read then votes, unless it is flagged, and never for a name without a genus.
    copies = pd.DataFrame([("MM10", "Amanita rubra", "no", "no", "verified", "", "inat:10"), ("MM11", "Amanita rubra", "no", "no", "verified", "contaminant", "inat:11")], columns=COLUMNS.split()).assign(  # noqa: F841
        sequence="ACGT", genus="Amanita", family="Amanitaceae", phylum="Basidiomycota", kingdom="Fungi", record_number="", genbank_accession="", validated_by_copy=True)
    (tmp_path / "new").mkdir()
    duckdb.execute(f"copy (from rows union all by name from copies) to '{tmp_path}/new/voucher_sequences.parquet'; copy (from types) to '{tmp_path}/new/type_sequences.parquet'")
    (tmp_path / "new" / "linked_observations.csv").write_text("mo,inat\n7,1\n")
    new = duckdb.connect()
    new.register("left_out", pd.DataFrame({"id": ["MM8"]}))
    voucher_references.used(new, tmp_path / "new")
    assert {r for r, in new.execute("select record from used").fetchall()} == {"MM1", "MM2", "MM3", "MM10"}
    con = duckdb.connect()
    con.register("left_out", pd.DataFrame({"id": ["MM8"]}))
    voucher_references.used(con, tmp_path)
    assert con.execute("select record from used order by 1").fetchall() == [("MM1",), ("MM2",), ("MM3",)]
    assert con.execute("select count(distinct specimen) from used").fetchone() == (1,), "one collection on two sites is one specimen"
