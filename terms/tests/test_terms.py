import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import place
from classify import controlled, habitat, material, one_material, role, role_in_name, tidy, when
from clean import study_terms
from hosts import candidates, describe
from vocab import HABITAT_RULES, HABITATS, MATERIAL_RULES, MATERIALS


@pytest.mark.parametrize("text, term", [
    ("leaf litter", "litter"), ("roots and rhizospheric soil from crop", "root and soil"), ("non-rhizosphere soil", "soil"), ("Decomposing leaf", "litter"),
    ("piglet feces", "gut or feces"), ("Whole fly", "whole animal"), ("T1KBGR4_Roots_ITS_S147", "root"), ("bat guano", "gut or feces"), ("poultry litter", "manure or compost"),
    ("soil health of root-knot nematode fields", None), ("Tree_or_neighboring_soil", None), ("Soil and Surface Litter", None), ("Montane cloud forest", None),
    ("fruit fly", None), ("mushroom", "fungus"), ("Citrus nursery potting mix", "soil"), ("grape berry surface", "fruit"), ("surface seawater", "water"),
])
def test_material(text, term):
    assert material(tidy(text))[0] == term


@pytest.mark.parametrize("text, term", [
    ("temperate deciduous forest", "forest"), ("Baskins Creek high burn", None), ("Yosemite National Park, California", None), ("Small River Biome", "freshwater"),
    ("soil from corn field in a greenhouse", "greenhouse or laboratory"), ("dryland wheat", None), ("salt marsh", "wetland"), ("forested wetland", "wetland"),
    ("Hays Agricultural Research Center", None), ("Industrial hemp", None), ("tallgrass prairie", "grassland"), ("Common garden", "urban or garden"), ("Hemlock grove", "forest"),
])
def test_habitat(text, term):
    assert habitat(tidy(text))[0] == term


@pytest.mark.parametrize("text, term", [
    ("13114.BLANK7.7G.ITS", "negative"), ("NTC2_ITS", "negative"), ("negative PCR control", "negative"), ("ZymoBIOMICS Microbial Community Standard I", "mock"),
    ("12201.mock.community.d2", "mock"), ("Control plot", None), ("Mock-inoculated leaves", None), ("negative P control (fertilizer without phosphate)", None), ("control", None),
])
def test_role(text, term):
    assert role(tidy(text)) == term


@pytest.mark.parametrize("name, term", [
    ("TTPositivecontrol2", "mock"), ("TTNegativeControl1", "negative"), ("MKCBLANK07.2_ITS", "negative"), ("Extractblanktip1.redo", "negative"), ("10_8NTC", "negative"),
    ("NTCP5", None), ("BeanSeedVariability_PlantC", None), ("Misc_pret_ITS_17_neg3", None), ("Blanket_flower_2", None), ("Mock_inoculated_3", None), ("Control_4", None),
])
def test_role_in_joined_names(name, term):
    assert role_in_name(name) == term


def test_a_bare_mock_in_a_title_may_be_a_treatment():
    assert role("Microbiome of Arabidopsis mutants: Mock", title=True) is None
    assert role("plant mock community", title=True) == "mock"


def test_codes_are_read_only_when_no_words_stand_beside_them():
    names = {"ENVO:00001998": "soil", "ENVO:00000446": "terrestrial biome"}
    assert tidy("ENVO_00001998", names) == "soil"
    assert tidy("leaf [ENVO:00001998]", names) == "leaf"
    assert tidy("not applicable") == tidy("MISSING") == ""


def test_several_parts():
    assert one_material(["root", "leaf"])[0] == "plant, part unstated"
    assert one_material(["soil", "leaf"])[0] is None


def test_dates_keep_only_what_was_given():
    assert when("2021-07") == ("2021-07", "2021-07", "month")
    assert when("2021") == ("2021", "2021", "year")
    assert when("2013-12-09/2014-01-02") == ("2013-12-09", "2014-01-02", "range")
    assert when("5/29/12 0:00") == ("2012-05-29", "2012-05-29", "day")
    assert when("01/02/2015") == ("2015", "2015", "year")
    assert when("missing") == when("0212-05-01") == (None, None, None)


def test_controlled_conditions():
    assert controlled("forest soil mesocosm") and not controlled("forest soil")


def test_host_names():
    assert candidates("Acer.rubrum")[0] == "Acer rubrum"
    assert "Buxus sempervirens" in candidates("Buxus sempervirens 'Vardar Valley'")
    assert "Sorghum bicolor" in candidates("Cultivar_t430;Sorghum bicolor;Cultivar t430")
    assert candidates("Populus trichocarpa x deltoides") == ["Populus"]
    assert candidates("Avena fatua and Plantago erecta") == candidates("Not applicable") == []


def test_describe():
    maple = describe({"taxId": "45314", "scientificName": "Acer rubrum", "commonName": "red maple", "rank": "species",
                      "lineage": "Eukaryota; Viridiplantae; Embryophyta; Magnoliopsida; Sapindaceae; Acer; "})
    assert (maple["host_group"], maple["host_family"], maple["host_species"], maple["host_kingdom"]) == ("flowering plant", "Sapindaceae", "Acer rubrum", "plant")


def test_every_rule_leads_to_a_listed_term():
    assert {t for t, _ in MATERIAL_RULES} <= MATERIALS.keys() and {t for t, _ in HABITAT_RULES} <= HABITATS.keys()


def test_no_ecoregion_where_coordinates_are_in_doubt(monkeypatch):
    monkeypatch.setattr(place, "ecoregions", lambda zipped, lats, lons: [("Some forests", "Some biome")] * len(lats))
    rows = pd.DataFrame({"sample": ["a", "b", "c"], "lat_archive": [44.1, 45.2, None], "lon_archive": [-90.1, -91.2, None],
                         "location_flag": [None, "coordinates at sea", None], "state": ["Wisconsin"] * 3,
                         "country": ["USA"] * 3, "habitat": ["forest"] * 3})
    res = place.add_places(rows, None)
    assert list(res.location_quality) == ["submitter's coordinates", "coordinates in doubt", "state only"]
    assert res.ecoregion.notna().tolist() == [True, False, False]
    assert res.biome.notna().tolist() == [True, False, False]


def test_misreadings_found_in_the_final_catalog():
    text = tidy("samples with numbers 180 and below are from the field, others are from microcosms. The second number is the site number")
    assert habitat(text)[0] is None and not controlled(text)
    assert habitat(tidy("Dynamics of the Soil Microbiome in Ginseng Gardens"))[0] == "farmland"
    assert habitat(tidy("common garden"))[0] == "urban or garden"
    assert habitat(tidy("fungal garden"))[0] is None and habitat(tidy("garden worker ants"))[0] is None
    assert material(tidy("fungal garden"))[0] == "nest or hive"
    assert material(tidy("eastern deciduous forests with variable understory vegetation"))[0] is None
    assert role(tidy("ultrapure_water")) == "negative"


def test_codes_in_sample_names():
    for name in ("AM-TE-Ti2-20160817-Surfwat-A_ITS_S005B", "ChampSBL-20200828Surfwat-C", "ChampSBL-20211110WatPhotz-B", "0010-201707311000-filter-0.7-C"):
        assert material(tidy(name))[0] == "water", name
    assert material(tidy("GRDI-ECO_SM-IK-SN010-20190809-sed-A_ITS_S0138E5"))[0] == "sediment"
    for name in ("BAT-1C-3-20171101", "GRDI-ECO_DUNG-DS1107-20171010-B_ITS_S015B7F", "1 fish in sample", "Crop Row", "high vs low water flow paths"):
        assert material(tidy(name))[0] is None, name
    assert material(tidy("bat swab"))[0] and habitat(tidy("Crop Row"))[0] == "farmland"


def test_title_naming_soil_and_aquatic_gives_no_material():
    con = duckdb.connect()
    con.execute("create table studies as select * from (values ('A', 'Microbial biodiversity in soil and aquatic ecosystems.', 'Soil health'), ('B', 'Fungi in prairie soil', null)) t(study, title, abstract)")
    terms = study_terms(con)
    assert ("A", "material") not in terms and terms["B", "material"][0] == "soil"


@pytest.mark.parametrize("text, term", [
    ("soil12", "soil"), ("15soil", "soil"), ("Luvisol", "soil"), ("macroaggregate with NPK3", "soil"), ("mushroom casing soil", "soil"), ("medium-temperature Daqu", "food, drink or feed"),
    ("fermented grains", "food, drink or feed"), ("pit mud", "food, drink or feed"), ("PM2.5", "air"), ("the rhiosphere sample #2", "rhizosphere soil"), ("root soil", "rhizosphere soil"),
    ("no rhizosphere", "soil"), ("maize residues", "litter"), ("human pharyngeal swab", "airway"), ("apple fruit skin washeate", "fruit"), ("Ultramafic rain forest", None), ("archeological silk", None),
])
def test_material_worldwide(text, term):
    assert material(tidy(text))[0] == term


@pytest.mark.parametrize("text, term", [
    ("alpine meadow soil", "grassland"), ("arctic desert", "tundra or alpine"), ("karst soil", None), ("tea garden", "farmland"), ("Wuhan city", None), ("city", "urban or garden"), ("cerrado", "woodland or savanna"),
    ("beech age class mature timber", "forest"), ("saltmarsh", "wetland"), ("vegetables harbour plant species-specific seed microbes", None), ("mixed forest, river valley", "forest"), ("dryland", None),
])
def test_habitat_worldwide(text, term):
    assert habitat(tidy(text))[0] == term


def test_worldwide_hosts_and_controls():
    assert candidates("Chrysanthemum x morifolium") == ["Chrysanthemum x morifolium", "Chrysanthemum"]
    assert candidates("15not applicable") == [] and candidates("not apllicable") == [] and candidates("Wheat") == ["Triticum aestivum"]
    assert role(tidy("nuclease free water")) == "negative" and role(tidy("control negative")) == "negative"


@pytest.mark.parametrize("text, found", [
    ("pool 1 with 95 samples and one negative control", None), ("Rice rhizosphere soil (Blank control)", None), ("PD mock endo", None), ("Forest organic soil （Blank control）", None),
    ("Negative Control (Leaf discs with physiological saline 0.9% NaCl)", None), ("Fermentation 2, bottom sample, 0 h, Negative control", None), ("Positive Control Day 9 replicate 1", None), ("Field experimental control replicate7", None),
    ("Soil DNA extraction negative control", "negative"), ("negative field control", "negative"), ("field sampling control", "negative"), ("1001731_field_control_ITS", "negative"), ("metabarcode of soil fungi: negative control", "negative"), ("soil negative control", "negative"), ("field blank", "negative"), ("Negative control", "negative"), ("extraction blank soil kit", "negative"),
])
def test_treatment_controls_are_samples(text, found):
    assert role(tidy(text)) == found


def test_coasts_and_codes_are_not_places_or_food():
    for text in ("Texas gulf coast", "Broccoli fields along California's Central Coast", "salt marshes on the east coast of the United States"):
        assert habitat(tidy(text))[0] != "marine or coastal"
    assert habitat(tidy("rocky coast"))[0] == "marine or coastal"
    assert material(tidy("FecesDNA.S1.Diet1.1"))[0] is None
    assert material(tidy("Farm location MarC1.1"))[0] is None
