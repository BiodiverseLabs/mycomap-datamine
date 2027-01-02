import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys

import duckdb
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import build  # noqa: E402
import catalog  # noqa: E402
import controls  # noqa: E402
import refresh  # noqa: E402
import names  # noqa: E402
import public  # noqa: E402
from geo import COVERED, covered, xy  # noqa: E402
from layout import checksum, write_manifest  # noqa: E402
from specimens import specimens  # noqa: E402

RUNS = """select *, null::double as fastq_bytes, null::varchar as sample_name, null::varchar as geo_text from (values
    ('SRR1', 'SRP1', 'PRJNA1', 'SAMN1', 'ready', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Indiana', 40.0, -86.0, null, true, '2020-05-01', date '2021-01-01', 10.0, 7),
    ('SRR2', 'SRP1', 'PRJNA1', 'SAMN2', 'other organisms', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Ohio', null, null, null, false, null, date '2021-01-01', 10.0, 100),
    ('SRR3', 'SRP2', 'PRJNA2', 'SAMN3', 'check each run', 'USA west', 'ITS1', 'PACBIO_SMRT', 'USA', 'Oregon', null, null, null, false, '=1+1', date '2022-01-01', 10.0, 1000),
    ('SRR4', 'SRP3', 'PRJNA3', 'SAMN4', 'ready', 'Europe', 'ITS1', 'ILLUMINA', 'Spain', null, null, null, null, false, null, date '2022-01-01', 10.0, 5000)
  ) t(run, study, bioproject, biosample, status, region_group, read_region, platform, country, state, lat, lon, location_flag, has_date, collection_date, released, sra_mb, reads)"""
STUDIES = "select *, 1 as reads from (values ('SRP1', 'PRJNA1', 'Soil of Indiana', 'Purdue'), ('SRP2', 'PRJNA2', '=cmd', 'OSU'), ('SRP3', 'PRJNA3', 'Spain', 'X')) t(study, bioproject, title, center_name)"
# SRR2 to SRR4 are one sample each. A run that is missing here counts as a sample of its own.
UNITS = """select * from (values ('SRR1', 'SAMN1', null, 7), ('SRR2', 'SAMN2', null, 100), ('SRR3', 'SAMN3', null, 1000), ('SRR4', 'SAMN4', null, 5000)
  ) t(run, sample_unit, repeat_of, read_count)"""
TERMS = "select 'SAMN1' as sample, 'Soil' as material_group, 'Soil' as material, 'Forest' as habitat, null::varchar as host_group, null::varchar as host, 'sample' as sample_role, 'USA east' as region_group"


def tables(folder, runs=RUNS, units=UNITS):
    folder.mkdir()
    for name, query in (("runs", runs), ("studies", STUDIES), ("sample_units", units), ("sample_terms", TERMS)):
        duckdb.connect().execute(f"copy ({query}) to '{folder}/{name}.parquet' (format parquet)")
    return folder


def releases(folder, *dated, digest=None):
    """GitHub's list of releases, with files on this disk in place of downloads."""
    listed = [{"tag_name": "catalog-ena-copy", "draft": False, "assets": []}]
    for date, source in dated:
        listed.append({"tag_name": f"catalog-{date}", "draft": False, "assets": [
            {"name": t, "browser_download_url": f"file://{source}/{t}", "digest": digest or f"sha256:{checksum(f'{source}/{t}')}"} for t in refresh.TABLES]})
    (folder / "releases.json").write_text(json.dumps(listed))
    return f"file://{folder}/releases.json"


@pytest.fixture
def live(tmp_path):
    """An edition as build.py leaves it, of 2026-12-22."""
    editions = tmp_path / "editions"
    old = editions / "2026-12-22"
    for d in ("pages", "downloads"):
        (old / d).mkdir(parents=True)
    (old / "datamine.sqlite").write_text("sequences")
    (old / "pages" / "places.json").write_text("{}")
    (old / "ecology.sqlite").write_text("where they stand out")
    catalog.main(tables(tmp_path / "first"), tmp_path / "made")
    refresh.place_catalog(tmp_path / "made", old)
    write_manifest(str(old), "2026-12-22", {"sequence": 4}, [{"id": "a"}])
    return old


def content(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_study_is_shown_by_its_most_useful_runs_and_only_in_north_america(tmp_path):
    assert catalog.main(tables(tmp_path / "t"), tmp_path / "out") == 2
    first, second = json.loads((tmp_path / "out/studies.json").read_text())
    assert {s["id"]: s["status"] for s in (first, second)} == {"SRP1": "ready", "SRP2": "check"}
    ready = first if first["id"] == "SRP1" else second
    assert (ready["samples"], ready["places"], ready["habitats"]) == (1, ["Indiana"], ["Forest"])
    assert (ready["negative_controls"], ready["mock_communities"]) == (0, 0)
    facts = json.loads((tmp_path / "out/facts.json").read_text())
    assert facts["date"] == "2022-01-01" and facts["reads"] == 7 and facts["states"] == [["USA", "Indiana", 1]]


def test_ready_samples_are_counted_by_region_and_year(tmp_path):
    more = RUNS.replace("  ) t(", """, ('SRR5', 'SRP1', 'PRJNA1', 'SAMN1', 'ready', 'USA east', 'ITS1', 'ILLUMINA', 'USA', 'Indiana', null, null, null, false, null, date '2023-01-01', 10.0, 2),
    ('SRR6', 'SRP2', 'PRJNA2', 'SAMN6', 'ready', 'USA east', 'ITS1-5.8S-ITS2', 'ILLUMINA', 'USA', 'Ohio', null, null, null, false, null, date '2023-01-01', 10.0, null),
    ('SRR7', 'SRP2', 'PRJNA2', 'SAMN7', 'ready', 'USA east', '', 'ILLUMINA', 'USA', 'Ohio', null, null, null, false, null, date '2023-01-01', 10.0, null)
  ) t(""")
    units = UNITS.replace("  ) t(", ", ('SRR5', 'SAMN1', null, 2), ('SRR6', 'SAMN6', null, null), ('SRR7', 'SAMN7', null, null)\n  ) t(")
    catalog.main(tables(tmp_path / "t", more, units), tmp_path / "out")
    regions = json.loads((tmp_path / "out/facts.json").read_text())["regions"]
    assert {g: (r["studies"], r["samples"], r["reads"]) for g, r in regions.items()} == {
        "all": (2, 3, 9), "ITS1": (1, 1, 2), "ITS2": (1, 1, 7), "full": (1, 1, 0), "unknown": (1, 1, 0)}
    assert regions["all"]["years"] == [[2021, 1], [2023, 2]] and regions["ITS1"]["years"] == [[2021, 1]], "a sample counts once, in its first year"
    assert [(s["id"], s["samples"]) for s in regions["all"]["largest"]] == [("SRP2", 2), ("SRP1", 1)]
    assert [(s["id"], s["samples"], s["region"]) for s in regions["full"]["largest"]] == [("SRP2", 1, "ITS1-5.8S-ITS2")]


def test_samples_filed_under_one_biosample_are_counted_apart_and_repeated_files_add_no_reads(tmp_path):
    row = "('SRR{0}', 'SRP1', 'PRJNA1', 'SAMN1', 'ready', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Indiana', 40.0, -86.0, null, true, '2020-05-01', date '2021-01-01', 10.0, 7)"
    more = RUNS.replace("  ) t(", "".join(", " + row.format(n) for n in (11, 12, 13)) + "\n  ) t(")
    units = UNITS.replace("  ) t(", ", ('SRR11', 'SAMN1|b', null, 20), ('SRR12', 'SAMN1|c', null, null), ('SRR13', 'SAMN1|b', 'SRR11', 20)\n  ) t(")
    catalog.main(tables(tmp_path / "t", more, units), tmp_path / "out")
    listed = json.loads((tmp_path / "out/studies.json").read_text())
    study = next(s for s in listed if s["id"] == "SRP1")
    assert (study["samples"], study["reads"], study["reads_partial"], study["center"]) == (3, 27, True, "Purdue")
    [[_, _, samples, place, found]] = json.loads((tmp_path / "out/map.json").read_text())
    assert (samples, place) == (3, "Indiana") and [(listed[i]["id"], n) for i, n in found] == [("SRP1", 3)], "a dot names its studies by their place in studies.json"
    facts = json.loads((tmp_path / "out/facts.json").read_text())
    assert facts["states"] == [["USA", "Indiana", 3]] and facts["reads"] == 27


def test_raw_data_is_the_size_of_the_ready_files_each_counted_once(tmp_path):
    row = "('SRR{0}', 'SRP1', 'PRJNA1', 'SAMN1', 'ready', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Indiana', null, null, null, false, null, date '2021-01-01', {1}, 7)"
    more = RUNS.replace("  ) t(", "".join(", " + row.format(*x) for x in ((11, "0.0"), (12, "500.0"), (13, "null"))) + "\n  ) t(")
    more = more.replace("null::double as fastq_bytes", "case run when 'SRR13' then 3e12 when 'SRR1' then 9e12 end as fastq_bytes")
    units = UNITS.replace("  ) t(", ", ('SRR11', 'SAMN1', null, 1), ('SRR12', 'SAMN1', 'SRR1', 1), ('SRR13', 'SAMN1', null, 1)\n  ) t(")
    catalog.main(tables(tmp_path / "t", more, units), tmp_path / "out")
    facts = json.loads((tmp_path / "out/facts.json").read_text())
    assert facts["raw_bytes"] == 11 * 1048576 + 3e12, "10 MB and less than one, each rounded down, and one known by its FASTQ files. Not the repeat, nor what is not ready"
    assert {k: tb for k, _, _, tb in facts["status"]} == {"ready": 3.0, "check": 0.0, "other": 0.0}


def test_data_deposited_twice_is_listed_with_its_study_and_left_out_of_the_totals(tmp_path, monkeypatch):
    row = "('{0}', '{1}', 'P', '{0}', 'ready', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Indiana', 40.0, -86.0, null, true, '2020-05-01', date '2021-01-01', 10.0, 7)"
    more = RUNS.replace("  ) t(", "".join(", " + row.format(*x) for x in (("C1", "SRP2"), ("C2", "SRP2"), ("C3", "SRP2"))) + "\n  ) t(")
    units = UNITS.replace("  ) t(", ", ('C1', 'C1', null, 7), ('C2', 'C2', 'C1', 7), ('C3', 'C3', null, 9)\n  ) t(")
    # C1 is a copy of SRR1, and C2 repeats C1. What C3 copies isn't ready, so C3 is the only one of its data.
    (tmp_path / "copies.csv").write_text("run,copy_of\nC1,SRR1\nC3,SRR2\n")
    monkeypatch.setattr(catalog, "COPIES", str(tmp_path / "copies.csv"))
    catalog.main(tables(tmp_path / "t", more, units), tmp_path / "out")
    facts = json.loads((tmp_path / "out/facts.json").read_text())
    assert [facts["regions"]["all"][k] for k in ("studies", "samples", "reads")] == [2, 2, 16] and facts["states"] == [["USA", "Indiana", 2]] and facts["raw_bytes"] == 21 * 1048576
    assert facts["status"][0][:3] == ["ready", 2, 2]
    assert {s["id"]: s["samples"] for s in json.loads((tmp_path / "out/studies.json").read_text())} == {"SRP1": 1, "SRP2": 3}


def test_each_source_has_its_own_totals_and_a_run_without_one_is_from_the_sra(tmp_path):
    row = "('N{0}', 'NEON-1', 'P', 'N{0}', 'ready', 'USA, Canada, Mexico', 'ITS1', 'ILLUMINA', 'USA', 'Ohio', null, null, null, false, null, date '2021-01-01', null, 7)"
    more = RUNS.replace("  ) t(", "".join(", " + row.format(n) for n in (1, 2)) + "\n  ) t(")
    more = more.replace("null::double as fastq_bytes", "case when study = 'NEON-1' then 5e6 end as fastq_bytes, case when study = 'NEON-1' then 'NEON' when run = 'SRR1' then '' end as source")
    units = UNITS.replace("  ) t(", ", ('N1', 'N1', null, 30), ('N2', 'N2', null, 40)\n  ) t(")
    folder = tables(tmp_path / "t", more, units)
    duckdb.connect().execute(f"copy ({STUDIES} union all select 'NEON-1', 'P', 'Soil', 'NEON', 1) to '{folder}/studies.parquet' (format parquet)")
    catalog.main(folder, tmp_path / "out")
    facts = json.loads((tmp_path / "out/facts.json").read_text())
    assert facts["sources"] == [{"source": "NEON", "studies": 1, "samples": 2, "reads": 70, "raw_bytes": 10_000_000}, {"source": "SRA", "studies": 1, "samples": 1, "reads": 7, "raw_bytes": 10.5 * 1048576}]
    assert facts["raw_bytes"] == sum(s["raw_bytes"] for s in facts["sources"])
    assert facts["neon"] == {"sites": 0, "studies": [{"id": "NEON-1", "sites": 0, "samples": 2, "from": None, "to": None, "winter": 0}]}, "names that say nothing add nothing"
    with gzip.open(tmp_path / "out/datamine-runs.csv.gz", "rt") as f:
        assert {r["run"]: r["source"] for r in csv.DictReader(f)} == {"SRR1": "SRA", "SRR2": "SRA", "SRR3": "SRA", "N1": "NEON", "N2": "NEON"}

    con = duckdb.connect()
    con.execute("create table by_study as select * from (values (1, 0, 'SRP1'), (1, 0, 'SRP2'), (1, 0, 'NEON-1'), (1, 1, 'NEON-1'), (1, 2, 'SRP1'), (2, 0, 'SRP2')) t(region, number, study)")
    # Number 2 was never read from end to end.
    con.execute("create table numbered as select * from (values (1, 0, 0), (1, 1, 0), (1, 2, 1), (2, 0, 0)) t(region, number, open_ends)")
    con.execute("create table fungal as select * from (values (1, 0, 1), (1, 1, 3), (2, 0, 2)) t(region, number, mark)")
    regions = ("ITS1", "ITS2")
    assert build.by_source(con, folder, regions, "open_ends = 0") == {"NEON": {"ITS1": 2}, "SRA": {"ITS1": 1, "ITS2": 1}}, "one that both have counts under each"
    assert build.by_source(con, folder, regions, "open_ends = 0", fungal=True) == {"NEON": {"ITS1": 1}, "SRA": {"ITS1": 1}}


def test_neon_is_described_from_its_sample_names():
    con = duckdb.connect()
    # KING is what a sample of Arikaree was named by mistake.
    con.execute("""create table r as select *, case when sample <> 'D' then 'NEON site ' || case left(sample_name, 4) when 'KING' then 'ARIK' else left(sample_name, 4) end end as geo_text from (select * from (values
        ('A', 'ABBY_001-M-1-2-20170607-GEN-DNA1', '2017-06-07', true), ('A', 'ABBY_001-M-1-2-20170607-GEN-DNA2', '2017-06-07', true), ('B', 'ABBY_002-O-1-2-20190607-GEN-DNA1', '2019-06-07', true),
        ('C', 'BLAN_001-M-9-20201201-GEN-DNA1', '2020-12-01', true), ('D', 'MOCK-DNA1', null, false)) t(sample, sample_name, collection_date, ordinary)
        cross join (select 'NEON-soil' as study, 'NEON' as source, 0 as k)
        union all select 'E', 'ARIK.20140715.AMC.EPILITHON.1-DNA1', '2014-07-15', true, 'NEON-bed', 'NEON', 0 union all select 'G', 'KING.20160705.AMC.EPIXYLON.2-DNA1', '2016-07-05', true, 'NEON-bed', 'NEON', 0
        union all select 'F', 'x', null, true, 'S1', 'SRA', 0)""")
    assert catalog.neon(con, "from r where k = 0") == {"sites": 3, "studies": [
        {"id": "NEON-soil", "sites": 2, "samples": 3, "from": 2017, "to": 2020, "winter": 1, "layers": {"mineral": 2, "organic": 1}, "plots": 3, "plots_per_site": [1, 2]},
        {"id": "NEON-bed", "sites": 1, "samples": 2, "from": 2014, "to": 2016, "winter": 0, "surfaces": {"rock": 1, "wood": 1}}]}
    con.execute("drop table neon")
    assert catalog.neon(con, "from r where source = 'SRA'") is None


def test_samples_that_share_their_values_are_counted_together_for_the_filters(tmp_path):
    row = "('SRR{0}', 'SRP1', 'PRJNA1', 'SAMN1', 'ready', 'USA east', '{2}', 'ILLUMINA', 'USA', '{1}', 40.0, -86.0, null, true, '2020-05-01', date '2021-01-01', 10.0, 7)"
    more = RUNS.replace("  ) t(", "".join(", " + row.format(*x) for x in ((11, "Indiana", "ITS2"), (12, "Ohio", "ITS2"), (13, "Ohio", "ITS1"))) + "\n  ) t(")
    units = UNITS.replace("  ) t(", ", ('SRR11', 'SAMN1|b', null, 1), ('SRR12', 'SAMN1|c', null, 1), ('SRR13', 'SAMN1|c', null, 1)\n  ) t(")
    catalog.main(tables(tmp_path / "t", more, units), tmp_path / "out")
    studies, groups = (json.loads((tmp_path / f"out/{n}.json").read_text()) for n in ("studies", "groups"))
    values, names = groups["values"], ["place", "platform", "sampled", "habitat", "host", "region"]
    found = groups["studies"][[s["id"] for s in studies].index("SRP1")]
    assert [(n, *(values[k][i] for k, i in zip(names, at))) for n, *at in found] == [
        (2, ["Indiana", "USA"], ["Illumina"], ["Soil"], ["Forest"], [], ["ITS2"]),
        (1, ["Ohio", "USA"], ["Illumina"], ["Soil"], ["Forest"], [], ["ITS1", "ITS2"])], "a sample read in two runs counts once, with both regions"
    assert [sum(g[0] for g in of) for of in groups["studies"]] == [s["samples"] for s in studies]


def test_control_samples_are_counted_by_themselves(tmp_path):
    con, folder = duckdb.connect(), tables(tmp_path / "t")
    con.execute(f"copy ({TERMS} union all select 'SAMN3', null, null, null, null, null, 'negative', 'USA east') to '{folder}/sample_terms.parquet' (format parquet)")
    catalog.main(folder, tmp_path / "out")
    listed = {s["id"]: s for s in json.loads((tmp_path / "out/studies.json").read_text())}
    assert [(listed[i]["samples"], listed[i]["negative_controls"], listed[i]["mock_communities"]) for i in ("SRP1", "SRP2")] == [(1, 0, 0), (1, 1, 0)]


def test_a_studys_own_controls_are_listed_and_unread_ones_have_no_counts(tmp_path):
    con, folder, edition = duckdb.connect(), tables(tmp_path / "t"), tmp_path / "e"
    (edition / "pages").mkdir(parents=True)
    save = lambda query, name: con.execute(f"copy ({query}) to '{tmp_path}/{name}.parquet' (format parquet)")
    con.execute(f"""copy (select 'SAMN1' as sample, 'sample' as sample_role, null as sample_role_original
        union all select 'SAMN3', 'negative', 'water') to '{folder}/sample_terms.parquet' (format parquet)""")
    save("select 'SRR1' as run, 'negative' as control_role", "roles")
    save("""select 'SRP1' as study, 'SAMN1' as sample, 'SRR1' as run, 'negative' as kind, 'PCR blank' as words, 'PCR' as step, null as known_from, null as doubt,
        20 as reads_opened, 0 as its1_reads, 9 as its2_reads""", "control_samples")
    save("""select 'SRP1' as study, unnest(['AA', 'BB']) as sequence_id, 'ITS2' as region, 9 as negative_reads, 1 as negative_runs,
        null::int as positive_reads, null::int as positive_runs""", "control_sequences")
    db = sqlite3.connect(edition / "datamine.sqlite")
    db.executescript(build.SCHEMA + "insert into sample values (0, 'SAMN1', 'SRR1', 'SRP1', '{}'); insert into found values (2, 0, 0, 5); insert into sequence values (x'aa', 2, 1, 0, 0);")
    db.close()
    made = controls.controls(edition, folder, tmp_path / "roles.parquet", tmp_path)
    assert made == json.loads((edition / "pages/controls.json").read_text())
    assert made["SRP1"]["samples"][0]["step"] == "PCR" and made["SRP1"]["samples"][0]["its2_reads"] == 9
    assert made["SRP1"]["sequences"] == {"aa": [9, 1, 0, 0]}, "only sequences the edition lists for the study"
    unread = made["SRP2"]["samples"][0]
    assert (unread["words"], unread["runs_read"]) == ("water", 0) and "its2_reads" not in unread


def test_a_release_that_cannot_tell_samples_apart_is_not_used(live, tmp_path):
    url = releases(tmp_path, ("2026-12-28", tmp_path / "first"))
    listed = json.loads((tmp_path / "releases.json").read_text())
    listed[1]["assets"] = [a for a in listed[1]["assets"] if a["name"] != "sample_units.parquet"]
    (tmp_path / "releases.json").write_text(json.dumps(listed))
    assert refresh.refresh(str(live), str(live.parent), url) is None


def test_a_cell_that_looks_like_a_formula_is_made_harmless(tmp_path):
    catalog.main(tables(tmp_path / "t"), tmp_path / "out")
    with open(tmp_path / "out/datamine-studies.csv") as f:
        assert "'=cmd" in [r["title"] for r in csv.DictReader(f)]
    with gzip.open(tmp_path / "out/datamine-runs.csv.gz", "rt") as f:
        assert "'=1+1" in [r["collection_date"] for r in csv.DictReader(f)]


def test_records_of_one_specimen_are_joined_and_one_validated_sequence_validates_them_all(tmp_path):
    con = duckdb.connect()
    con.execute(f"""copy (select * from (values
        ('MM1', 'inat:1', 'iNat1', '', 'verified', 'no'), ('MM2', 'inat:1', 'iNat1', '', 'not_assessed', 'no'), ('MM3', 'inat:1', '', '', 'rejected', 'no'),
        ('MM4', 'mo:500', '', '', 'not_assessed', 'no'), ('MM5', 'mo:600', '', '', 'not_assessed', 'yes'), ('MM6', 'mo:700', '', '', 'rejected', 'yes'),
        ('MM7', 'gb:AB1', 'iNat1', 'AB1', 'not_assessed', 'no'), ('MM8', null, 'D12-MO500-2', '', 'not_assessed', 'no'), ('MM9', '', '', '', 'not_assessed', 'no'),
        ('MM10', 'gb:AB2', '', 'AB2', 'not_assessed', 'no'), ('MM11', '', 'MO193175775', '', 'not_assessed', 'no'), ('MM12', 'inat:3', 'iNat1', '', 'not_assessed', 'no'))
        t(mm_id, observation, record_number, genbank_accession, validation, on_validated_record)) to '{tmp_path}/voucher_sequences.parquet'""")
    con.execute(f"copy (select * from (values ('AB1'), ('AB2'), ('AB3')) t(accession)) to '{tmp_path}/type_sequences.parquet'")
    with pytest.raises(SystemExit, match="linked_observations.csv is missing"):
        specimens(con, tmp_path)
    (tmp_path / "linked_observations.csv").write_text("inat,mo\n1,500\n9,500\n8,600\n")
    specimens(con, tmp_path)
    found = {i: (s, v) for i, s, v in con.execute("select id, specimen, validated from specimens").fetchall()}
    assert {i for i, x in found.items() if x[0] == "inat:1"} == {"MM1", "MM2", "MM3", "MM4", "MM7", "MM8", "AB1"}
    assert found["MM5"][0] == "mo:600", "the iNaturalist side has no sequence here"
    assert (found["MM9"][0], found["MM10"][0], found["AB2"][0], found["AB3"][0], found["MM11"][0], found["MM12"][0]) == ("MM9", "gb:AB2", "gb:AB2", "AB3", "MM11", "inat:3")
    assert {i for i, x in found.items() if x[1]} == {"MM1", "MM2", "MM3", "MM4", "MM5", "MM7", "MM8"}


def test_the_map_puts_places_where_they_are():
    (indiana, oregon, florida) = (xy(-86, 40), xy(-121, 44), xy(-81, 27))
    assert oregon[0] < indiana[0] < florida[0] and florida[1] > indiana[1]


def test_a_newer_catalog_makes_a_new_edition_and_leaves_the_old_one_alone(live, tmp_path):
    before = content(live)
    newer = tables(tmp_path / "newer", RUNS.replace("'ready', 'USA east'", "'ready', 'USA new'").replace("'check each run'", "'ready'"))
    url = releases(tmp_path, ("2026-12-28", tmp_path / "first"), ("2027-01-04", newer))
    made = refresh.refresh(str(live), str(live.parent), url)
    assert made == f"{live.parent}/2027-01-04"
    assert content(live) == before
    manifest = json.load(open(f"{made}/manifest.json"))
    assert (manifest["edition"], manifest["counts"], manifest["checks"]) == ("2027-01-04", {"sequence": 4}, [{"id": "a"}])
    for name, facts in manifest["files"].items():
        assert checksum(f"{made}/{name}") == facts["sha256"], name
    assert [s["status"] for s in json.load(open(f"{made}/pages/studies.json"))] == ["ready", "ready"]
    assert os.path.samefile(f"{made}/datamine.sqlite", live / "datamine.sqlite"), "what did not change is stored once"
    assert os.path.samefile(f"{made}/ecology.sqlite", live / "ecology.sqlite") and "ecology.sqlite" in manifest["files"]
    assert refresh.refresh(made, str(live.parent), url) is None, "the same catalog is not used twice"
    assert sorted(p.name for p in live.parent.iterdir()) == ["2026-12-22", "2027-01-04"], "nothing is left behind"


def test_the_catalog_does_not_take_the_place_of_the_likely_groups_of_sequences(live, tmp_path):
    (live / "pages/groups.json").unlink(missing_ok=True)
    (live / "pages/groups.json").write_text('{"names": ["unclear", "fungus"]}')
    made = refresh.refresh(str(live), str(live.parent), releases(tmp_path, ("2027-01-04", tables(tmp_path / "newer", RUNS))))
    assert json.load(open(f"{made}/pages/likely-groups.json")) == {"names": ["unclear", "fungus"]}
    assert "studies" in json.load(open(f"{made}/pages/groups.json")), "and the study list can count by its filters again"
    assert "pages/likely-groups.json" in json.load(open(f"{made}/manifest.json"))["files"]


def test_a_catalog_that_is_damaged_or_lost_its_studies_is_refused(live, tmp_path):
    url = releases(tmp_path, ("2026-12-28", tmp_path / "first"), digest="sha256:" + "0" * 64)
    with pytest.raises(SystemExit, match="checksum"):
        refresh.refresh(str(live), str(live.parent), url)
    many = RUNS.replace("('SRR3', 'SRP2', 'PRJNA2', 'SAMN3', 'check each run'", "('SRR3', 'SRP2', 'PRJNA2', 'SAMN3', 'ready'")
    catalog.main(tables(tmp_path / "many", many), tmp_path / "made")
    refresh.place_catalog(tmp_path / "made", live)
    with pytest.raises(SystemExit, match="down from 2"):
        refresh.refresh(str(live), str(live.parent), releases(tmp_path, ("2026-12-28", tmp_path / "first")))
    assert [p.name for p in live.parent.iterdir()] == ["2026-12-22"]


def test_the_server_can_run_the_refresh_isolated(live, tmp_path):
    """The server uses python -I, which leaves out the script's own folder."""
    url = releases(tmp_path, ("2026-12-28", tmp_path / "first"))
    run = subprocess.run([sys.executable, "-I", f"{HERE}/../refresh.py", live, live.parent, url], capture_output=True, text=True)
    assert run.stdout == f"{live.parent}/2026-12-28\n", run.stderr


@pytest.mark.parametrize("record, page", [
    (("MM1", "inat:5", "https://www.inaturalist.org/observations/5"), "https://www.inaturalist.org/observations/5"),
    (("MM2", "mp:4386656", None), "https://www.mycoportal.org/portal/collections/individual/index.php?occid=4386656"),
    (("MM3", "gb:OK490279", None), "https://www.ncbi.nlm.nih.gov/nuccore/OK490279"),
    (("MM4", "seq:166184", None), "https://mycomap.org/sequences/166184"),
    (("MM5", "mp:12&x=1", None), "https://mycomap.org/sequences/5"),
    (("MM6", None, None), "https://mycomap.org/sequences/6"),
    (("MM7", "report:1535", ""), "https://mycomap.org/sequences/7")])
def test_every_voucher_record_links_to_its_own_page(record, page):
    found = duckdb.connect().execute(f"select {build.RECORD_URL} from (select ?::varchar as mm_id, ?::varchar as observation, ?::varchar as observation_url)", record).fetchone()
    assert found == (page,)


def test_the_rest_of_north_america_is_listed_by_country_and_other_continents_are_left_out(tmp_path):
    row = "('SRR{0}', 'SRP{0}', 'PRJNA1', 'SAMN{0}', 'ready', '{1}', 'ITS2', 'ILLUMINA', '{2}', {3}, 8.6, -80.1, null, true, '2020-05-01', date '2021-01-01', 10.0, 7)"
    rows = [row.format(1, "USA, Canada, Mexico", "USA", "'Indiana'"), row.format(2, "Rest of North America", "Panama", "'Chiriquí'"), row.format(3, "Rest of North America", "Panama", "null"),
            row.format(4, "Europe", "Spain", "null")]
    catalog.main(tables(tmp_path / "t", re.sub(r"values.*\) t\(", lambda _: "values " + ", ".join(rows) + ") t(", RUNS, flags=re.S)), str(tmp_path / "out"))
    facts = json.loads((tmp_path / "out" / "facts.json").read_text())
    assert facts["states"] == [["USA", "Indiana", 1]] and facts["countries"] == [["Panama", 2]]
    assert sorted(s["id"] for s in json.loads((tmp_path / "out" / "studies.json").read_text())) == ["SRP1", "SRP2", "SRP3"]


def test_every_place_in_north_america_is_inside_the_maps_frame():
    land = json.loads(open(f"{build.HERE}/land.json").read())
    left, top, width, height = land["view"]
    for lon, lat in [(-78.4, 8.0), (-59.6, 13.1), (-32, 83.6), (-168, 65.6), (-159.5, 22), (-52.7, 47.5)]:
        x, y = xy(lon, lat)
        assert left < x < left + width and top < y < top + height, (lon, lat)


def test_oceania_and_antarctica_are_in_the_maps_frame_and_apart_from_the_americas():
    left, top, width, height = json.loads(open(f"{build.HERE}/land.json").read())["view"]
    south = [(113.2, -26.1), (105.6, -10.5), (153.6, -28.6), (141, -2.6), (178.5, -37.7), (166.5, -47.2), (-179.9, -16.7), (179.9, -16.7), (-175.2, -21.1), (-149.5, -17.6), (158.9, -54.6)]
    polar = [(-59, -62.2), (166.7, -77.8), (110.5, -66.3), (69.5, -49.3), (37.8, -46.9), (0, -90), (180, -60)]
    for lon, lat in south + polar:
        x, y = xy(lon, lat)
        assert left < x < left + width and top < y < top + height, (lon, lat)
    assert abs(xy(-179.9, -16.7)[0] - xy(179.9, -16.7)[0]) < 5  # Fiji lies on both sides of the 180th meridian
    pacific = [xy(*p) for p in ((-81.3, -4.7), (-77, -12), (-71.5, -33), (-75.6, -47))]  # South America's west coast
    assert max(xy(*p)[0] for p in south) < min(x for x, _ in pacific)
    assert xy(-59, -62.2)[1] > max(xy(*p)[1] for p in south)
    assert xy(-36.8, -54.3) == (1258, 1455) and xy(-157, 20.5)[1] == 640  # South Georgia beside the Falkland Islands, and Hawaii beside Mexico


def test_the_catalog_covers_oceania_south_of_the_equator_and_antarctica():
    con = duckdb.connect()
    rows = [("USA, Canada, Mexico", "USA", 1), ("South America", "Chile", 1), ("Oceania", "Australia", 1), ("Oceania", "Kiribati", 1), ("Oceania", "Guam", 0), ("Oceania", "Palau", 0), ("Antarctica", "Antarctica", 1),
            ("Antarctica", "South Georgia", 1), ("Human studies elsewhere", "Spain", 1), ("Human studies elsewhere", None, 1), ("Europe", "Spain", 0), (None, None, 0)]
    con.execute("create table runs (region_group varchar, country varchar, here integer)")
    con.executemany("insert into runs values (?, ?, ?)", rows)
    for where in (COVERED, covered("r")):
        assert [r[:2] for r in rows if r[2]] == con.execute(f"select region_group, country from runs r where {where} order by rowid").fetchall()


def test_the_places_page_draws_the_countries_in_the_maps_frame():
    web = f"{build.HERE}/../web"
    drawn = json.loads(open(f"{web}/assets/countries.js").read().split("const COUNTRIES = ")[1].rstrip(";\n"))
    assert {"Brazil", "Costa Rica", "Curacao", "Falkland Islands", "French Guiana", "Greenland", "Guadeloupe", "Virgin Islands", "Australia", "New Zealand", "French Polynesia", "Antarctica", "South Georgia", "Christmas Island"} <= set(drawn)
    assert not {"France", "Indonesia"} & set(drawn)
    view = json.loads(open(f"{build.HERE}/land.json").read())["view"]
    assert f'id="map" viewBox="{" ".join(map(str, view))}"' in open(f"{web}/pages/places.html").read()


@pytest.mark.parametrize("record, spot", [
    ({"country": "US", "latitude": 39.3, "longitude": -86.4, "approximate": False}, {"map": list(xy(-86.4, 39.3))}),
    ({"country": "US", "latitude": 39.3, "longitude": -86.4, "approximate": True}, {"map": list(xy(-86.4, 39.3)), "approximate": True}),
    ({"country": "CR", "latitude": 9.7, "longitude": -83.8, "approximate": False}, {"map": list(xy(-83.8, 9.7))}),
    ({"country": "NZ", "latitude": -41.3, "longitude": 174.8, "approximate": False}, {"map": list(xy(174.8, -41.3))}),
    ({"country": "AQ", "latitude": -77.8, "longitude": 166.7, "approximate": False}, {"map": list(xy(166.7, -77.8))}),
    ({"country": "US", "approximate": True}, {}),  # its source hides the place altogether
    ({"country": "ES", "latitude": 40.4, "longitude": -3.7, "approximate": False}, {}),
    ({"country": "US", "latitude": -72.8, "longitude": -72.8, "approximate": False}, {})])  # a mistyped latitude
def test_a_specimen_is_mapped_only_where_the_site_covers_and_its_coordinates_are_not_published(record, spot):
    country = record["country"]
    assert build.on_map({"id": "MM1", **record}) == {"id": "MM1", "country": country, **spot}


@pytest.mark.parametrize("archive, shown", [("UNIVERSITY OF KANSAS", "University of Kansas"), ("USDA ARS, MADISON", "USDA ARS, Madison"), ("JGI", "Joint Genome Institute (JGI)"), ("SUB123", None), ("USDA-ARS CENTER", "USDA-ARS Center"), ("UNIVERSITÉ DE MONTRÉAL", "Université de Montréal"),
                                            ("ST. JOHN'S-NORTH", "St. John's-North"), ("Purdue University", "Purdue University"), (None, None)])
def test_an_institution_in_capitals_is_written_normally(archive, shown):
    assert names.center(archive) == shown


def test_sequences_go_into_as_many_search_files_as_they_need(tmp_path, monkeypatch):
    # In place of `its-search build`: numbers the sequences by their bases, as it does, and keeps its input as the "segment".
    tool = tmp_path / "tool"
    tool.write_text(f"""#!{sys.executable}
import sys
lines = sys.stdin.read().splitlines()
open(sys.argv[2], "w").write("\\n".join(lines))
order = sorted(x.split("\\t")[2] for x in lines)
for x in lines:
    print(x.split("\\t")[0], order.index(x.split("\\t")[2]), sep="\\t")
""")
    tool.chmod(0o755)
    monkeypatch.setattr(build.prepare_vouchers, "TOOL", str(tool))
    pieces = tmp_path / "pieces.tsv"

    def made(lines, most):
        pieces.write_text("".join(f"{x}\n" for x in lines))
        build.segments(str(pieces), str(tmp_path / f"s{most}.seg"), str(tmp_path / "numbers.tsv"), most)
        return [x.split("\t") for x in (tmp_path / "numbers.tsv").read_text().splitlines()], len(list(tmp_path.glob(f"s{most}.*seg")))

    lines = ["a\t0\tTT", "b\t1\tAA", "c\t0\tGG", "d\t0\tCC"]
    second = build.PART
    assert made(lines, 3) == ([["a", "0", "2"], ["b", "1", "0"], ["c", "0", "1"], ["d", "0", str(second)]], 2)
    assert made(lines, 2) == ([["a", "0", "1"], ["b", "1", "0"], ["c", "0", str(second + 1)], ["d", "0", str(second)]], 2), "a full last file is not followed by an empty one"
    assert made([], 5) == ([], 1), "a region without sequences still gets its file"
    assert sorted(p.name for p in tmp_path.glob("pieces*")) == ["pieces.tsv"]


def test_rows_are_copied_in_parts_and_none_is_lost(tmp_path):
    db = sqlite3.connect(tmp_path / "x.sqlite")
    db.execute("create table t (a int, b text)")
    build.copy(duckdb.connect(), db, "t", "select i, i::varchar from range(250001) x(i)")
    assert db.execute("select count(*), sum(a), max(length(b)) from t").fetchone() == (250001, 250000 * 250001 // 2, 6)


def test_samples_that_share_a_biosample_are_counted_apart_and_controls_never_count_as_samples(tmp_path):
    con = duckdb.connect()
    con.execute(f"""copy (select * from (values
        ('R1', 'S1', 'sample', 'B1|a', 'B1'), ('R2', 'S1', 'sample', 'B1|b', 'B1'), ('R3', 'S2', 'sample', 'B3', 'B3'), ('R4', 'S2', 'sample', 'B3', 'B3'), ('R5', 'S2', 'negative', 'B5', 'B5'), ('R6', 'S2', 'sample', 'R6', null))
        t(run, study, control_role, sample, biosample)) to '{tmp_path}/runs.csv' (header)""")
    con.execute(f"""copy (select * from (values
        ('R1', 'ITS2', 'AAAA', 'closed', 'closed', 5, 1), ('R2', 'ITS2', 'AAAA', 'closed', 'open', 2, 0),
        ('R3', 'ITS2', 'CCCC', 'closed', 'closed', 3, 0), ('R4', 'ITS2', 'CCCC', 'closed', 'closed', 3, 0),
        ('R3', 'ITS1', 'GGGG', 'closed', 'open', 1, 0), ('R6', 'ITS1', 'GGGG', 'closed', 'open', 1, 0),
        ('R3', 'ITS1', 'TTTT', 'closed', 'closed', 1, 0), ('R6', 'ITS1', 'TTTT', 'closed', 'closed', 2, 2),
        ('R5', 'ITS2', 'AAAA', 'closed', 'closed', 9, 0), ('R9', 'ITS2', 'CCCC', 'closed', 'closed', 9, 0))
        t(run, region, sequence, left_edge, right_edge, copies, copies_mate)) to '{tmp_path}/observations.parquet'""")
    out = tmp_path / "out"
    public.main(f"{tmp_path}/*.parquet", f"{tmp_path}/runs.csv", str(out))
    ask = lambda q: duckdb.connect().execute(q.replace("@", f"{out}/")).fetchall()
    assert ask("select id, run, study, biosample from '@samples.parquet' order by number") == [("B3", "R3", "S2", "B3"), ("R1", "R1", "S1", "B1"), ("R2", "R2", "S1", "B1"), ("R6", "R6", "S2", "R6")]
    assert ask("select region, sequence, open_ends, id = unhex(sha256(sequence)) from '@sequences/*.parquet' order by 1, 2") == [(1, "GGGG", 2, True), (2, "AAAA", 0, True)], "one sample's two runs are one sample, and a run not on the list is not counted"
    assert ask("select sequence, s.id, reads from '@found/*.parquet' f join '@sequences/*.parquet' using (key) join '@samples.parquet' s on s.number = f.sample order by 1, 2") == [
        ("AAAA", "R1", 4), ("AAAA", "R2", 2), ("GGGG", "B3", 1), ("GGGG", "R6", 1)]
    assert ask("select negatives, mocks from '@controls/*.parquet'") == [(1, 0)]
    assert json.loads((out / "bins.json").read_text()) == {"1": {"1": 1}, "2": {"1": 2}}
    assert ask("select run, reads from '@totals.parquet' where region = 2 order by 1") == [("R1", 4), ("R2", 2), ("R3", 3), ("R4", 3), ("R5", 9)]


def test_every_sequence_but_a_single_read_is_in_one_of_the_two_counts(tmp_path):
    (tmp_path / "runs.csv").write_text("run,study,control_role,sample,biosample\nR1,S1,sample,a,A\nR2,S1,sample,a,A\nR3,S2,sample,c,C\nR4,S2,negative,d,D\n")
    con = duckdb.connect()
    con.execute(f"""copy (select *, 'ITS2' as region, 'closed' as left_edge, 'closed' as right_edge from (values
        ('R1', 'AAAA', 1000, 0), ('R4', 'AAAA', 3, 0), ('R1', 'CCCC', 1, 0), ('R2', 'CCCC', 1, 0), ('R1', 'GGGG', 1, 0), ('R3', 'GGGG', 1, 0),
        ('R1', 'TTTT', 1, 0), ('R4', 'TTTT', 5, 0), ('R3', 'ACGT', 2, 1), ('R4', 'TGCA', 9, 0)) t(run, sequence, copies, copies_mate)) to '{tmp_path}/o.parquet' (format parquet)""")
    held = {}
    for name, keep in ("two", public.REPEATED), ("one", public.ONE_SAMPLE):
        public.main(f"{tmp_path}/o.parquet", f"{tmp_path}/runs.csv", f"{tmp_path}/{name}", parts=2, keep=keep)
        held[name] = con.execute(f"select sequence, reads from '{tmp_path}/{name}/found/*.parquet' join '{tmp_path}/{name}/sequences/*.parquet' using (key) order by 1, 2").fetchall()
    assert held == {"two": [("GGGG", 1), ("GGGG", 1)], "one": [("AAAA", 1000), ("CCCC", 2)]}, "a pair whose ends overlap is one read, and a control adds nothing"
    assert con.execute(f"select negatives from '{tmp_path}/one/controls/*.parquet'").fetchall() == [(1,)]


def test_studies_of_one_group_count_as_one_study(tmp_path):
    con = duckdb.connect()
    con.execute(f"""copy (select *, biosample as sample from (values ('R1', 'S1', 'S1', 'sample', 'B1'), ('R2', 'S2', 'S1', 'sample', 'B2'), ('R3', 'S3', '', 'sample', 'B3'))
        t(run, study, study_group, control_role, biosample)) to '{tmp_path}/runs.csv' (header)""")
    con.execute(f"""copy (select run, 'ITS2' as region, sequence, 'closed' as left_edge, 'closed' as right_edge, 1 as copies, 0 as copies_mate
        from (values ('R1', 'AAAA'), ('R2', 'AAAA'), ('R1', 'CCCC'), ('R2', 'CCCC'), ('R3', 'CCCC')) t(run, sequence)) to '{tmp_path}/observations.parquet'""")
    for parts in (1, 7):
        out = tmp_path / f"out{parts}"
        public.main(f"{tmp_path}/observations.parquet", f"{tmp_path}/runs.csv", str(out), parts=parts)
        assert json.loads((out / "bins.json").read_text())["2"] == {"1": 1, "2": 1}
        assert con.execute(f"select study, study_group from '{out}/samples.parquet' order by number").fetchall() == [("S1", "S1"), ("S2", "S1"), ("S3", "S3")]


def test_a_study_whose_samples_are_in_several_groups_counts_once_for_each_and_is_listed_once():
    con = duckdb.connect()
    con.execute("""create table found as select * from (values (1, 0, 1, 'NEON-soil', 'NEON-UKFS', 5), (1, 0, 2, 'NEON-soil', 'NEON-HARV', 7), (1, 0, 3, 'NEON-water', 'NEON-HARV', 1), (1, 0, 4, 'S1', 'S1', 2), (1, 0, 5, 'S2', 'S1', 2))
        t(region, number, sample, study, study_group, reads)""")
    build.count_studies(con)
    assert con.execute("from summary").fetchall() == [(1, 0, 5, 3, 17)], "two sites, and two studies that are one group"
    assert con.execute(f"select study, samples, reads from {build.EACH_STUDY} order by 1").fetchall() == [("NEON-soil", 2, 12), ("NEON-water", 1, 1), ("S1", 1, 2), ("S2", 1, 2)]


def test_the_total_counts_a_study_in_several_groups_once_and_studies_of_one_group_as_one():
    assert build.studies_in([("NEON-soil", "NEON-UKFS"), ("NEON-soil", "NEON-HARV"), ("NEON-water", "NEON-HARV"), ("NEON-water", "NEON-UKFS"), ("S1", "S1"), ("S2", "S1"), ("S3", "S3")]) == 4


def test_every_sequence_is_counted_once_however_many_there_are():
    con, many = duckdb.connect(), 3 * build.SLICES + 1
    con.execute(f"create table found as select region, number, sample, 'S' || sample as study, 'S' || sample as study_group, 2 as reads from range({many}) n(number), range(3) s(sample), (values (1), (2)) r(region)")
    build.count_studies(con)
    assert sorted(con.execute("from summary").fetchall()) == [(r, n, 3, 3, 6) for r in (1, 2) for n in range(many)]
    assert con.execute(f"select count(*), sum(reads) from {build.EACH_STUDY}").fetchone() == (6 * many, 12 * many)


def test_an_edition_keeps_the_checksums_of_files_it_shares_with_the_one_it_was_made_from(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    for d in (old, new):
        d.mkdir()
    (old / "large").write_text("sequences")
    (old / "small").write_text("before")
    write_manifest(str(old), "old", {}, [])
    said = json.loads((old / "manifest.json").read_text())
    said["files"]["large"]["sha256"] = "as the old edition says"
    (old / "manifest.json").write_text(json.dumps(said))
    os.link(old / "large", new / "large")
    (new / "small").write_text("after")
    write_manifest(str(new), "new", {}, [], old=str(old))
    files = json.loads((new / "manifest.json").read_text())["files"]
    assert files["large"]["sha256"] == "as the old edition says" and files["small"]["sha256"] == checksum(new / "small")


def test_the_second_count_leaves_out_flagged_sequences_and_those_seen_once_too(tmp_path):
    con = duckdb.connect()
    con.execute("create table runs as select 'R1' as run, 'sample' as role")
    con.execute(f"copy (select 'R1' as run) to '{tmp_path}/totals.parquet'")
    (tmp_path / "bins.json").write_text(json.dumps({"1": {"1": 7}, "2": {"1": 100, "2": 10, "4": 3, "60": 1}}))
    con.execute("create table summary as select * from (values (2, 0, 2), (2, 1, 4), (2, 2, 1), (2, 3, 60)) t(region, number, studies)")
    # Number 3 was never read from end to end in the samples, and number 1's namesake is a specimen's.
    con.execute("create table numbered as select * from (values (2, 1, 0, 0), (2, 1, 1, 0), (2, 1, 2, 0), (2, 1, 3, 2), (2, 0, 3, 0)) t(region, collection, number, open_ends)")
    # Number 2 is in two samples of one study. The fourth flag is on a sequence that only one sample holds, so the edition doesn't list it.
    con.execute("create table likely_error as select * from (values (2, 0), (2, 1), (2, 2)) t(region, number)")
    con.execute(f"copy (select unnest(['ITS2', 'ITS2', 'ITS2', 'ITS2', 'ITS1']) as region) to '{tmp_path}/flags.parquet'")
    said = build.pilot_facts(con, [], [], tmp_path, f"{tmp_path}/flags.parquet")
    assert said["bins"]["ITS2"] == [[1, 1, 100], [2, 2, 10], [3, 5, 3], [6, 10, 0], [11, 20, 0], [21, 50, 0], [51, None, 1]]
    assert said["unflagged"]["ITS2"] == [[1, 1, 98], [2, 2, 9], [3, 5, 2], [6, 10, 0], [11, 20, 0], [21, 50, 0], [51, None, 1]]
    assert said["unflagged"]["ITS1"][0] == [1, 1, 6]
    assert (said["repeated"], said["complete"]) == ({"ITS1": 0, "ITS2": 4}, {"ITS1": 0, "ITS2": 3})
    assert "unflagged" not in build.pilot_facts(con, [], [], tmp_path), "an edition without flags shows one count"


def test_windows_of_other_genes_are_counted_as_regions_of_their_own(tmp_path):
    (tmp_path / "runs.csv").write_text("run,study,control_role,sample,biosample\nR1,S1,sample,a,A\nR2,S2,sample,b,B\n")
    con = duckdb.connect()
    con.execute(f"""copy (select * from (values
        ('R1', 'ITS2', 'ACGT', 'closed', 'closed', 3, 0), ('R2', 'ITS2', 'ACGT', 'closed', 'closed', 1, 0),
        ('R1', '18S_V4', 'ACGT', 'closed', 'closed', 5, 1), ('R2', '18S_V4', 'ACGT', 'closed', 'closed', 2, 0),
        ('R1', '28S_AGF', 'GGGG', 'closed', 'closed', 2, 0), ('R1', 'a region not known here', 'TTTT', 'closed', 'closed', 2, 0))
        t(run, region, sequence, left_edge, right_edge, copies, copies_mate)) to '{tmp_path}/o.parquet' (format parquet)""")
    public.main(f"{tmp_path}/o.parquet", f"{tmp_path}/runs.csv", f"{tmp_path}/out", parts=2)
    assert con.execute(f"select region, open_ends from '{tmp_path}/out/sequences/*.parquet' order by 1").fetchall() == [(2, 0), (4, 0)]
    assert con.execute(f"select region, sum(reads)::int from '{tmp_path}/out/totals.parquet' group by 1 order by 1").fetchall() == [(2, 4), (4, 6), (11, 2)]
    assert json.load(open(f"{tmp_path}/out/bins.json")) == {"1": {}, "2": {"2": 1}, "4": {"2": 1}, "11": {"1": 1}}


def test_a_build_says_which_files_are_missing_before_it_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "PREVIEW", [f"{tmp_path}/preview/README.md"])
    given = {n: f"{tmp_path}/{n}" for n in ("out", "catalog", "terms", "places", "vouchers", "leave_out")}
    with pytest.raises(SystemExit, match="preview/README.md.*places/genera.json.*terms/run_roles.parquet"):
        build.main(argparse.Namespace(name="2026-01-01", **given))
    assert not os.path.exists(given["out"]) and not os.path.exists(given["out"] + ".work"), "nothing was begun"


def test_a_newer_catalog_that_lacks_studies_of_the_site_is_refused_however_large(live, tmp_path):
    more = RUNS.replace("  ) t(", "".join(f""", ('SRR{n}', 'SRP2', 'PRJNA2', 'SAMN{n}', 'ready', 'USA east', 'ITS2', 'ILLUMINA', 'USA', 'Ohio', null, null, null, false, null, date '2023-01-01', 10.0, 9)"""
                                          for n in range(20, 30)) + "\n  ) t(")
    larger = releases(tmp_path, ("2026-12-29", tables(tmp_path / "second", more)))
    pages = live / "pages/studies.json"
    whole = json.loads(pages.read_text())
    pages.write_text(json.dumps(whole + [{"id": i, "status": "ready"} for i in ("NEON-SOIL", "ERP9")] + [{"id": "SRP99", "status": "check"}]))
    with pytest.raises(SystemExit, match="lacks 2 of the 3 ready studies .* ERP9, NEON-SOIL"):
        refresh.refresh(live, tmp_path / "editions", larger)
    assert os.listdir(tmp_path / "editions") == ["2026-12-22"], "nothing is left behind"
    pages.write_text(json.dumps(whole))
    assert refresh.refresh(live, tmp_path / "editions", larger), "without them the same catalog goes in"


def test_samples_from_people_elsewhere_are_in_the_totals_and_on_no_map(tmp_path):
    runs = RUNS.replace("'USA east'", "'USA, Canada, Mexico'").replace("'ready', 'Europe', 'ITS1', 'ILLUMINA', 'Spain', null, null, null", "'ready', 'Human studies elsewhere', 'ITS1', 'ILLUMINA', 'Spain', null, 40.4, -3.7")
    catalog.main(str(tables(tmp_path / "tables", runs=runs)), str(tmp_path / "out"))
    facts, spots = (json.loads((tmp_path / "out" / f).read_text()) for f in ("facts.json", "map.json"))
    assert facts["human_elsewhere"] == {"studies": 1, "samples": 1, "countries": 1, "no_place": 0} and facts["countries"] == []
    assert facts["regions"]["all"]["samples"] == 2 and len(spots) == 1
    con = duckdb.connect()
    con.execute("create table s as select 1 as number, 'x' as id, 'SRR4' as run, 'SRP3' as study, 'SRP3' as study_group, 'SAMN4' as biosample")
    con.execute("create table totals (sample int, region int, reads bigint)")
    (tmp_path / "terms").mkdir()
    con.execute(f"""copy (select 'SAMN4' as sample, 'Spain' as country, 'skin' as material_original, 40.4 as lat, -3.7 as lon, 'submitter''s coordinates' as location_quality, {", ".join(f"null::varchar as {c}" for c in
        "state material material_group material_basis habitat habitat_basis setting host host_common_name host_relation collected_from collected_to collected_precision ecoregion".split())}) to '{tmp_path}/terms/sample_terms.parquet' (format parquet)""")
    con.execute(f"copy (select *, null::varchar as instrument from '{tmp_path}/tables/runs.parquet') to '{tmp_path}/runs.parquet' (format parquet)")
    (listed,) = build.described(con, str(tmp_path), str(tmp_path / "terms"), "s", ("ITS1",))
    assert listed["country"] == "Spain" and "map" not in listed and "region_group" not in listed
