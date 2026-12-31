import json
import random
import sqlite3
import subprocess
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).parents[1]
sys.path.insert(0, str(HERE))
import classes  # noqa: E402
import classes  # noqa: E402
import links  # noqa: E402
import specimens  # noqa: E402
import tables  # noqa: E402
import traits  # noqa: E402

SEQUENCES = {name: "".join(random.Random(name).choices("ACGT", k=120)) for name in ("leaf", "everywhere", "error", "rare", "one study")}


@pytest.fixture(scope="module")
def work(tmp_path_factory):
    """Sixty studies of five samples, half of leaves and half of soil. One sequence is only in leaves, and one is everywhere."""
    d = tmp_path_factory.mktemp("work")
    runs, terms, rows = [], [], []

    def see(run, name, copies=600, mate=0, edge="closed", region="ITS1"):
        rows.append((run, region, SEQUENCES[name], edge, "closed", copies, mate))

    for s in range(60):
        for n in range(5):
            run, material = f"R{s:02}{n}", "leaf" if s % 2 else "soil"
            runs.append((run, f"S{run}", f"S{run}", f"P{s:02}", "sample", f"P{s:02}"))
            terms.append((f"S{run}", material, "forest", None, "Fagaceae", "Temperate Broadleaf & Mixed Forests", "USA, Canada, Mexico"))
            for region in ("ITS1", "ITS2"):
                see(run, "everywhere", region=region)
                see(run, "everywhere", 1200, 600, region=region)
                if material == "leaf":
                    see(run, "leaf", region=region)
                see(run, "error", 5, region=region)
            if s < 2 and n < 1:
                see(run, "rare")
            if s == 0:
                see(run, "one study")
            see(run, "rare", edge="open")
    # A control, a run without terms and an indoor sample are not counted.
    runs += [("C1", "SC1", "SC1", "P00", "negative", "P00"), ("U1", "SU1", "SU1", "P00", "sample", "P00"), ("I1", "SI1", "SI1", "P99", "sample", "P99")]
    terms += [("SC1", "leaf", None, None, None, None, None), ("SI1", "leaf", "indoor", None, None, None, None)]
    for run in ("C1", "U1", "I1"):
        see(run, "everywhere")
    con = duckdb.connect()

    def save(name, data, names):
        frame = pd.DataFrame(data, columns=names)  # noqa: F841
        con.execute(f"copy frame to '{d}/{name}' " + ("(header)" if name.endswith("csv") else "(format parquet)"))

    save("runs.csv", runs, ["run", "sample", "biosample", "study", "control_role", "study_group"])
    save("sample_terms.parquet", terms, ["sample", "material", "habitat", "setting", "host_family", "biome", "region_group"])
    save("study_status.parquet", [("P00", "ITS1F, ITS2")], ["study", "primers_found"])
    save("observations.parquet", rows, ["run", "region", "sequence", "left_edge", "right_edge", "copies", "copies_mate"])
    con.execute(f"copy (select cast(substr(sha256('{SEQUENCES['error']}'), 1, 32) as uuid) as sequence_key, unnest(['ITS1', 'ITS2']) as region) to '{d}/errors.parquet' (format parquet)")
    subprocess.run([sys.executable, HERE / "count.py", d / "work", "--runs", d / "runs.csv", "--terms", d, "--papers", d, "--observations", d / "observations.parquet",
                    "--likely-errors", d / "errors.parquet"], check=True)
    return d / "work"


def test_count(work):
    con = duckdb.connect()
    kept = con.execute(f"select sequence, samples, study_groups, reads, sequence_id128 from '{work}/ITS1/sequences.parquet' order by k").fetchall()
    # The likely error, the sequence in two samples and the one in a single study are left out.
    assert [r[:3] for r in kept] == [(SEQUENCES["everywhere"], 300, 60), (SEQUENCES["leaf"], 150, 30)]
    assert kept[0][3] == 300 * 1200  # a pair whose two reads both cover the sequence counts once
    assert con.execute(f"select count(*), min(reads) from '{work}/ITS1/depth.parquet'").fetchone() == (300, 1205)  # errors are still reads
    assert con.execute(f"select k, count(*) from '{work}/ITS1/found.parquet' group by k order by k").fetchall() == [(1, 300), (2, 150)]
    assert con.execute(f"select count(*), count(primers_found) from '{work}/samples.parquet'").fetchone() == (300, 5)
    assert not (work / "split").exists()


def test_count_from_the_edition(work, tmp_path):
    d = work.parent
    subprocess.run([sys.executable, HERE.parent / "site" / "edition" / "public.py", "--observations", d / "observations.parquet", "--runs", d / "runs.csv", "--out", tmp_path / "counted", "--parts", "4"], check=True)
    subprocess.run([sys.executable, HERE / "count.py", tmp_path / "work", "--runs", d / "runs.csv", "--terms", d, "--papers", d, "--counted", tmp_path / "counted", "--likely-errors", d / "errors.parquet"], check=True)
    con = duckdb.connect()
    for region in classes.REGIONS:
        rows = lambda folder: con.execute(f"""select sequence_id128, sequence, s.samples, s.study_groups, s.reads, list(sid order by sid) from '{folder}/{region}/sequences.parquet' s join '{folder}/{region}/found.parquet' using (k)
            where sequence <> '{SEQUENCES['rare']}' group by all order by 1""").fetchall()
        assert rows(tmp_path / "work") == rows(work) and rows(work)
    # Whole in two samples and cut short in the rest: the edition counts it in all of them.
    assert con.execute(f"select samples from '{tmp_path}/work/ITS1/sequences.parquet' where sequence = '{SEQUENCES['rare']}'").fetchall() == [(300,)]
    # Here depth holds the reads that miss an end too.
    assert con.execute(f"select count(*), min(reads) from '{tmp_path}/work/ITS1/depth.parquet'").fetchone() == (300, 1805)


@pytest.fixture(scope="module")
def linked(work):
    con = duckdb.connect()
    # Company for the two sequences: 40 more in half of the studies, so that what is usual can be worked out.
    for region in ("ITS1", "ITS2"):
        con.execute(f"""copy (select k, sid from '{work}/{region}/found.parquet' union all select 10 + x, sid from '{work}/samples.parquet', range(40) t(x) where hash((sid - 1) // 5, x) % 2 = 0)
            to '{work}/found.new' (format parquet)""")
        (work / "found.new").rename(work / region / "found.parquet")
        for kind in classes.KINDS:
            links.main(str(work), region, kind)
    return work


def test_links(linked):
    con = duckdb.connect()
    assert pd.read_csv(linked / "ITS1" / "classes_material.csv").values.tolist() == [["leaf", 30], ["soil", 30]]
    rows = con.execute(f"""select k, link, within_yes, n_leaf, n_soil, x_leaf > 0 from '{linked}/ITS1/links_material.parquet' where k < 10 order by k""").fetchall()
    # No study sampled both, so the link can't be checked inside single studies.
    assert rows == [(1, 0, 0, 30, 30, False), (2, 1, 0, 30, 0, True)]
    assert con.execute(f"select count(*) from '{linked}/ITS1/links_material.parquet' where link > 0").fetchone()[0] == 1
    # Everything was in a forest, so being found there says nothing.
    assert con.execute(f"select max(link) from '{linked}/ITS1/links_habitat.parquet'").fetchone()[0] == 0


def test_sites_of_one_lab():
    s = pd.DataFrame({"sid": range(2), "study_group": ["NEON-UKFS", "a"], "study": ["NEON-DP1.10108.001", "a"], "material": "soil", "habitat": "forest", "host_family": None, "biome": None, "region_group": None, "primers_found": None})
    assert links.classify(s, "habitat").sort_values("sid").stratum.tolist() == ["north|soil|NEON", "north|soil|unknown"]


def test_south_america_is_apart():
    s = pd.DataFrame({"sid": range(3), "study_group": list("abc"), "study": list("abc"), "material": "soil", "habitat": "farmland", "host_family": None, "primers_found": None,
                      "biome": ["Tropical & Subtropical Grasslands, Savannas & Shrublands", "Temperate Grasslands, Savannas & Shrublands", "Temperate Grasslands, Savannas & Shrublands"],
                      "region_group": ["South America", "South America", "USA, Canada, Mexico"]})
    assert links.classify(s, "material").sort_values("sid").stratum.tolist() == ["south|tropical grass|unknown", "south|grass|unknown", "north|grass|unknown"]
    assert links.classify(s, "habitat").sort_values("sid").stratum.tolist() == ["south|soil|unknown", "south|soil|unknown", "north|soil|unknown"]


def test_oceania_and_antarctica_are_apart():
    found = pd.Series(["Oceania", "Antarctica", "Rest of North America", "South America", None])
    assert classes.continents(found).tolist() == ["oceania", "antarctica", "north", "south", "north"]


def test_a_lab_with_one_material_changes_no_link(linked, tmp_path):
    """Twenty sites of soil only, which hold every sequence, count as studies but don't weaken the link to leaf."""
    con = duckdb.connect()
    (tmp_path / "ITS1").mkdir()
    con.execute(f"""copy (select * from '{linked}/samples.parquet' union all by name select 1000 + x as sid, 'N' || x as sample, 'NEON-' || x as study_group, 'NEON-DP1' as study, 'soil' as material,
        'forest' as habitat, 'Temperate Broadleaf & Mixed Forests' as biome from range(20) t(x)) to '{tmp_path}/samples.parquet' (format parquet)""")
    con.execute(f"copy (from '{linked}/ITS1/depth.parquet' union all select 1000 + x, 5000 from range(20) t(x)) to '{tmp_path}/ITS1/depth.parquet' (format parquet)")
    con.execute(f"copy (from '{linked}/ITS1/found.parquet' union all select k, 1000 + x from (select distinct k from '{linked}/ITS1/found.parquet'), range(20) t(x)) to '{tmp_path}/ITS1/found.parquet' (format parquet)")
    links.main(str(tmp_path), "ITS1", "material")
    rows = "select k, link, n_leaf, n_soil from '{}/ITS1/links_material.parquet' order by k"
    assert con.execute(rows.format(tmp_path)).fetchall() == [(k, link, leaf, soil + 20) for k, link, leaf, soil in con.execute(rows.format(linked)).fetchall()]


def test_left_out():
    s = pd.DataFrame({"sid": range(4), "study_group": list("abcd"), "study": ["SRP622593", "SRP144641", "SRP1", "SRP1"], "material": ["leaf", "air", "dust or surface", "air"],
                      "habitat": None, "host_family": None, "biome": None, "region_group": None, "primers_found": None})
    assert links.classify(s, "material")[["sid", "class", "stratum"]].values.tolist() == [[3, "air", "north|other|unknown"]]


@pytest.mark.parametrize("found, group", [(None, "unknown"), ("ITS1F-KYO1, ITS2-KYO2", "KYO"), ("ITS1F, ITS2", "ITS1F-ITS2"), ("ITS1-F and ITS4", "other"), ("fITS7; ITS4", "ITS7"), ("ITS1F ITS4", "ITS1F-ITS4")])
def test_primers(found, group):
    assert classes.primers(found) == group


@pytest.fixture(scope="module")
def databases(tmp_path_factory):
    d = tmp_path_factory.mktemp("traits")
    (d / "ft.csv").write_text("GENUS,primary_lifestyle,Secondary_lifestyle\nAmanita,ectomycorrhizal,\nInocybe,ectomycorrhizal,\nMycena,litter_saprotroph,root_endophyte\nPhoma,plant_pathogen,\nEpicoccum,foliar_endophyte,\n")
    (d / "fg.csv").write_text("taxon,taxonomicLevel,guild\nMycena,13,Leaf Saprotroph-|Undefined Saprotroph|\nAmanita,20,Animal Pathogen\nPhoma,13,Endophyte-Plant Pathogen\n")
    return traits.Traits(d / "ft.csv", d / "fg.csv")


def test_one_genus(databases):
    said = traits.predict([(99.0, "Mycena", "Mycena pura", 30), (98.0, "Mycena", "Mycena rosea", 1), (90.0, "Amanita", "Amanita muscaria", 500)], databases)
    assert said == {"match_identity": 99.0, "genus": "Mycena", "lifestyle": "saprotroph", "genus_uncertain": "", "fungaltraits_primary": "litter_saprotroph",
                    "fungaltraits_secondary": "root_endophyte", "funguild": "saprotroph"}


def test_genera_that_share_a_lifestyle(databases):
    said = traits.predict([(97.0, "Amanita", "Amanita a", 1), (96.0, "Inocybe", "Inocybe b", 1)], databases)
    assert (said["genus"], said["lifestyle"], said["genus_uncertain"]) == ("", "ectomycorrhizal", "yes")


def test_votes_are_capped(databases):
    # 400 records of one species count as 20, so they don't drown the five other species.
    said = traits.predict([(99.0, "Amanita", "Amanita a", 400)] + [(99.0, "Mycena", f"Mycena {x}", 5) for x in "bcdef"], databases)
    assert (said["genus"], said["lifestyle"]) == ("", "")


def test_too_far_and_unsure(databases):
    assert traits.predict([(89.9, "Amanita", "Amanita a", 9)], databases)["genus"] == ""
    assert traits.predict([], databases)["match_identity"] == 0
    near, far = (traits.predict([(i, "Epicoccum", "Epicoccum nigrum", 9)], databases) for i in (99, 95))
    assert (near["lifestyle"], far["lifestyle"], far["genus"]) == ("endophyte", "", "Epicoccum")


def test_guilds(databases):
    assert databases.guilds("Phoma") == "endophyte+plant pathogen"
    assert databases.guilds("Amanita") == ""  # that row is for a species


def test_tables_fit_the_website(linked, databases, tmp_path):
    con = duckdb.connect()
    for region in classes.REGIONS:
        said = pd.DataFrame([{"k": k, **traits.predict([(99.0, "Mycena", "Mycena pura", 3)] if k == 2 else [], databases)} for k in (1, 2)])  # noqa: F841
        con.execute(f"copy said to '{linked}/{region}/lifestyles.parquet' (format parquet)")
        con.execute(f"copy (select 1::int as k, 'Viridiplantae' as other_group, 90.0 as other_identity, null::double as fungal_identity) to '{linked}/{region}/nonfungi.parquet' (format parquet)")
    out = tmp_path / "out"
    subprocess.run([sys.executable, HERE / "tables.py", linked, out], check=True)
    row = con.execute(f"select material_across_only, material_within, \"material: leaf\", may_not_be_a_fungus, genus from '{out}/ITS1_ecology.parquet' order by k").fetchall()
    assert row == [(None, None, 30, "Viridiplantae", ""), ("leaf", None, 30, None, "Mycena")]
    subprocess.run([sys.executable, HERE.parent / "site" / "edition" / "ecology.py", "make", out, tmp_path / "ecology.sqlite"], check=True)
    facts = [json.loads(r[0]) for r in sqlite3.connect(tmp_path / "ecology.sqlite").execute("select facts from ecology where region = 1")]
    leaf = next(f for f in facts if f["studies"] == 30)
    assert leaf["stands_out"] == {"leaf": "across_only"} and leaf["predicted"]["genus"] == "Mycena"
    # What an earlier table marked stays marked.
    con.execute(f"copy (select 2::int as k, 'x' as other_group where false) to '{linked}/ITS1/nonfungi.parquet' (format parquet)")
    subprocess.run([sys.executable, HERE / "tables.py", linked, tmp_path / "again", "--known", out], check=True)
    assert con.execute(f"select may_not_be_a_fungus from '{tmp_path}/again/ITS1_ecology.parquet' order by k").fetchall() == [("Viridiplantae",), (None,)]


@pytest.mark.parametrize("bits, tier", [({"within_yes": 1}, "within"), ({}, "across_only"), ({"within_mixed": 1}, "mixed"), ({"within_no": 1}, "conflicting"), ({"link": 0}, "raw_only")])
@pytest.mark.parametrize("name, region, hide", [("forest", "ITS1", False), ("wetland", "ITS1", True), ("grassland", "ITS1", False), ("grassland", "ITS2", True)])
def test_tiers(bits, tier, name, region, hide):
    row = {"t": 9, "raw": 1, "link": 1, "within_yes": 0, "within_no": 0, "within_mixed": 0, f"n_{name}": 9, f"x_{name}": 1.0} | bits
    habitat = pd.DataFrame([row])  # noqa: F841
    said = duckdb.sql(f"select {', '.join(tables.columns('habitat', [name], region))} from habitat").df().iloc[0]
    expected = "conflicting" if hide and tier in ("within", "across_only", "mixed") else tier
    assert [t for t in tables.TIERS if said[f"habitat_{t}"] == name] == [expected]




@pytest.mark.parametrize("subtype, subname, title, expected", [
    ("strain|isolation_source", "A1|decaying leaves of oak in forest", "Mycena ITS", ({"litter"}, {"forest"})),
    ("specimen_voucher|isolation_source", "F1|on dead branch", "Mycena ITS", ({"dead wood"}, set())),
    ("strain|tissue_type", "A1|root", "Mycena ITS", ({"root"}, set())),
    ("isolation_source", "soil", "Mycena ITS", None),
    ("strain|clone|isolation_source", "A1|c1|soil", "Mycena ITS", None),
    ("strain|isolation_source", "A1|soil", "Uncultured fungus ITS", None)])
def test_where_a_specimen_was(subtype, subname, title, expected):
    assert specimens.source({"subtype": subtype, "subname": subname, "title": title, "organism": "Mycena"}) == expected


@pytest.mark.parametrize("biome, said", [
    # Three studies sampled forest and grassland side by side, and the sequence was in the forest: that speaks for the link.
    (("Temperate Conifer Forests", "Temperate Conifer Forests"), links.AGREES),
    # Their forests were in the tropics and their grasslands were not: the difference may be the climate, so they say nothing.
    (("Tropical & Subtropical Moist Broadleaf Forests", "Temperate Conifer Forests"), links.TOO_FEW)])
def test_samples_are_compared_inside_one_biome(tmp_path, biome, said):
    rows = [(f"S{n}", habitat, place) for n in range(5) for habitat, place in zip(("forest", "grassland"), biome) for _ in range(4)]
    s = pd.DataFrame([{"sid": i, "study_group": study, "study": study, "material": "soil", "habitat": habitat, "host_family": None, "biome": place, "region_group": None, "primers_found": None}
                      for i, (study, habitat, place) in enumerate(rows)])
    found = pd.DataFrame([(1, i) for i, r in enumerate(rows) if r[1] == "forest"], columns=["k", "sid"]).astype("int32")  # noqa: F841
    con = duckdb.connect()
    con.execute(f"copy found to '{tmp_path}/found.parquet' (format parquet)")
    c = links.Counts(con, tmp_path, s, "habitat")
    fit = links.Fit(c)
    assert fit.found.tolist() == [[5, 0]]
    assert links.within(c, fit, np.array([True]))[0, c.classes.index("forest")] == said
