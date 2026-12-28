"""What a sequence is called, given its closest references."""
import gzip
import json
import sys
from pathlib import Path

import duckdb

sys.path[:0] = [str(Path(__file__).parent.parent)]
import names  # noqa: E402
import references  # noqa: E402


def match(name, identity, kingdom="Fungi", phylum="Basidiomycota", family="F", named=True, bases="A", record="r", mark="", **more):
    return dict(more, mark=mark, name=name, identity=identity, kingdom=kingdom, phylum=phylum, family=family, genus=name.split()[0], named=named, bases=bases, record=record, source="UNITE")


def plant(name, identity, **more):
    return match(name, identity, kingdom="Viridiplantae", phylum="Streptophyta", **more)


def specimens(name, identity, *which, **more):
    """A sequence that these validated specimens share."""
    return match(name, identity, mark="specimen", specimens=list(which), records=len(which), **more) | {"source": names.SOURCES["M"]}


def called(*matches):
    name, level, group, why = names.name(sorted(matches, key=lambda m: -m["identity"]))
    return name if level == "species" else f"({name})", why


def test_validated_specimens_vote_first():
    alba, rosea = "Amanita alba", "Amanita rosea"
    assert called(specimens(alba, 100, 1, 2), specimens(rosea, 99.9, 3, 4, 5, 6))[0] == alba, "all exact ones agree"
    assert called(specimens(alba, 99.6, 1, 2, 3), specimens(rosea, 99.7, 4))[0] == alba, "three of four"
    assert called(specimens(alba, 99.6, 1, 2), specimens(rosea, 99.7, 4))[0] == "(Amanita)", "two of three"
    assert called(specimens(alba, 99.6, 1, 2), specimens(alba, 99.7, 1, 2), specimens(rosea, 99.7, 4))[0] == "(Amanita)", "a specimen votes once"
    assert called(specimens(alba, 99.6, 1, 2), *[match(rosea, 100)] * 9)[0] == alba, "whatever GenBank and UNITE say"
    # The second vote, unless a specimen or a type of another species is closer.
    assert called(specimens(alba, 99.3, 1, 2))[0] == alba and called(specimens(alba, 99.1, 1, 2))[0] == "(Amanita)"
    assert called(specimens(alba, 99.3, 1, 2), match(rosea, 99.4, mark="type"))[0] == "(Amanita)"
    assert called(specimens(alba, 99.3, 1, 2), match(rosea, 99.4))[0] == alba


def test_one_validated_specimen_goes_before_the_databases():
    alba, rosea = "Amanita alba", "Amanita rosea"
    assert called(specimens(alba, 99.5, 1), *[match(rosea, 100)] * 9) == (alba, "the only validated MycoMap specimen at 99.5% or more is this species")
    assert called(specimens(alba, 99.4, 1), *[match(rosea, 100)] * 9)[0] == rosea, "too far"
    assert called(specimens(alba, 99.5, 1), specimens(rosea, 99.5, 2), *[match(rosea, 100)] * 9)[0] == "(Amanita)", "the databases don't settle it"
    assert called(match("Amanita", 99.9, named=False, mark=names.UNSURE), match("Russula alba", 99.6))[0] == "Russula alba", "one that isn't validated decides nothing"
    only = names.name([match("Amanita", 99.9, named=False, mark=names.UNSURE)])
    assert only[:3] == ("", "", "fungus")
    # A specimen named to genus keeps the databases to that genus.
    genus = specimens("Amanita", 99.6, 1, 2, named=False)
    assert called(genus, match(alba, 99.8))[0] == alba and called(genus, match("Russula alba", 99.8))[0] == "(Amanita)"


def test_one_exact_specimen_does_not_outvote_several_near_ones():
    alba, rosea = "Amanita alba", "Amanita rosea"
    assert called(specimens(alba, 100, 1), specimens(rosea, 99.8, 2, 3, 4))[0] == rosea
    assert called(specimens(alba, 100, 1), specimens(rosea, 99.8, 2))[0] == "(Amanita)"


def test_plants_and_animals_neither_pass_over_a_specimen_nor_are_listed_beside_it():
    lone, plant_ = specimens("Exidia crenata", 100, 1), plant("Rosa alba", 100) | {"source": "GenBank"}
    assert names.fungus([lone, plant_])[0] == "Exidia crenata" and names.as_close("Exidia crenata", [lone, plant_]) == []


def test_the_settings_of_the_rule(monkeypatch):
    lone, other = specimens("Amanita alba", 100, 1), match("Amanita rosea", 100)
    assert called(lone, other)[0] == "Amanita alba"
    monkeypatch.setattr(names, "LEAST", {names.FIRST: 2, names.SPECIES: 2})
    assert called(lone, other)[0] == "(Amanita)" and called(lone, match("Amanita alba", 100))[0] == "Amanita alba"
    monkeypatch.setattr(names, "MYCOMAP_FIRST", False)
    assert called(lone, other)[0] == "(Amanita)"


def test_species_that_its_cannot_tell_apart_are_listed():
    alba = specimens("Amanita alba", 99.8, 1)
    others = [match(f"Amanita {n}", i) for n, i in (("rosea", 99.8), ("flava", 100), ("nigra", 99.7), ("viridis", 100))]
    assert names.as_close("Amanita alba", [alba, *others]) == ["Amanita flava", "Amanita viridis", "Amanita rosea"]
    assert names.as_close("Amanita alba", [alba, others[2]]) == []
    mould = [match("Plectosphaerella cucumerina", 100)]
    assert names.as_close("Plectosphaerella cucumerina", mould + [specimens("Exidia crenata", 100, 1)]) == [], "one that was passed over"
    found = [dict(m, records=1, differences=0, compared=200) for m in (others[1], others[3], alba)]
    row = names.table({("ITS2", "ACGT"): found, ("ITS2", "AC"): []}).to_dict("records")
    assert row[0]["name"] == "Amanita alba" and row[0]["alike"] == '["Amanita flava", "Amanita viridis"]' and row[1]["alike"] == "[]"


def test_a_lone_specimen_that_holds_another_fungus_is_passed_over():
    exidia, mould, other = specimens("Exidia crenata", 100, 1), match("Plectosphaerella cucumerina", 100), match("Plectosphaerella citrulli", 100)
    assert called(exidia, mould)[0] == "Plectosphaerella cucumerina" and called(exidia, *[mould] * 12, other)[0] == "Plectosphaerella cucumerina"
    assert called(exidia, *[mould] * 10, *[other] * 10)[0] == "(Plectosphaerella)"
    assert called(exidia)[0] == "Exidia crenata" and called(exidia, match("Exidia alba", 99.6), mould)[0] == "Exidia crenata", "nothing speaks against it"
    assert called(specimens("Exidia crenata", 100, 1, 2), mould)[0] == "Exidia crenata", "two specimens"


def test_specimens_of_a_genus_only_count_when_a_lone_one_is_looked_for():
    ramaria = specimens("Ramaria violacea", 100, 1, 2)
    clavaria = [specimens("Clavaria fennica", 100, 3), match("Ramaria fennica", 99.6, source="UNITE")]
    assert names.as_close("Ramaria violacea", [ramaria, *clavaria]) == []
    assert names.as_close("Ramaria violacea", [ramaria, *clavaria, specimens("Clavaria", 100, 4, named=False)]) == ["Clavaria fennica"]


def test_a_lone_specimen_below_the_first_limit_can_stop_a_name_but_not_give_one():
    lone, same_, other = specimens("Russula alba", 99.3, 1), match("Russula alba", 99.3), match("Russula flava", 99.3, records=10)
    assert names.fungus([lone]) is None
    assert names.fungus([lone, same_])[0] == "Russula alba"
    assert names.fungus([other])[0] == "Russula flava"
    assert names.fungus([lone, other])[0] == ""
    assert names.fungus([lone, dict(other, identity=99.6)])[0] == "Russula flava", "closer than the specimen"


def test_the_databases_need_seven_in_ten():
    alba, rosea = "Amanita alba", "Amanita rosea"
    assert called(*[match(alba, 99.6)] * 7, *[match(rosea, 100)] * 3)[0] == alba and called(*[match(alba, 99.6)] * 6, *[match(rosea, 100)] * 3)[0] == "(Amanita)"
    assert called(match(alba, 100), match(rosea, 99.3))[0] == alba, "the closer ones are asked first"
    assert called(match(alba, 99.3))[0] == alba and called(match(alba, 99.1))[0] == "(Amanita)"
    assert called(match(alba, 100, whole=False))[0] == "(Amanita)", "part of the region is not enough"


def test_ways_to_write_one_code():
    assert len({names.same(x) for x in ("Russula sp. 'IN 12'", "Russula sp. 'IN12'", "Russula \u201cIN-12\u201d", "Russula sp. 'IN-12'", "Russula IN12")}) == 1
    assert [names.is_species(x) for x in ("Russula sp. 'IN12'", "Russula alba", "Russula sp.", "Russula", "Russula cf. alba", "Russula sect. Alba", "Russula subsect. Alba", "Russula subg. Alba")] == [True, True] + [False] * 6


def test_a_plant_name_that_rests_on_one_sequence_is_marked():
    one, two = names.name([plant("Rosa alba", 100), plant("Rosa alba", 100)]), names.name([plant("Rosa alba", 100), plant("Rosa alba", 99.5, bases="C")])
    assert one[:3] == two[:3] == ("Rosa alba", "species", "plant")
    assert names.marks(one[3]) == {"one_sequence": True} and names.marks(two[3]) == names.marks(None) == {}
    assert names.marks(names.name([match("Mus alba", 100, kingdom="Metazoa", records=2)])[3]) == {}, "an animal"


def test_a_name_from_one_ordinary_genbank_record_is_marked():
    ordinary = lambda name, i, **more: match(name, i, **more) | {"source": names.SOURCES["N"]}
    says = lambda *m: names.marks(names.name(list(m))[3])
    unite = lambda i, **more: match("Russula alba", i, **more) | {"source": names.SOURCES["U"]}
    both = {"one_sequence": True, "one_record": True}
    assert says(ordinary("Russula alba", 100)) == says(ordinary("Russula alba", 99.3)) == says(ordinary("Mus alba", 100, kingdom="Metazoa")) == both
    assert says(ordinary("Rosa alba", 100, kingdom="Viridiplantae")) == both
    assert says(unite(100)) == says(ordinary("Russula alba", 100, mark="type")) == {"one_sequence": True}, "one record, but not an ordinary one"
    assert says(ordinary("Russula alba", 100), unite(99.6)) == says(unite(100, records=2)) == says(specimens("Russula alba", 100, 1)) == {}


def test_ordinary_genbank_records_vote_but_do_not_overrule_the_genus_of_specimens():
    ordinary = lambda name, i, **more: match(name, i, **more) | {"source": names.SOURCES["N"]}
    genus = specimens("Russula", 100, 3, named=False)
    assert names.name([genus, ordinary("Russula alba", 100, records=8), ordinary("Mucor albus", 100)])[0] == "Russula alba", "one misnamed record stops nothing"
    assert names.name([genus, ordinary("Mucor albus", 100)])[:2] == ("Russula", "genus")


def test_plants_and_animals_get_their_species_by_the_vote_of_the_records():
    alba, rosea = "Rosa alba", "Rosa rosea"
    assert names.name([plant(alba, 100), plant(rosea, 99.3)])[:2] == (alba, "species"), "the closer ones are asked first"
    assert names.name([*[plant(alba, 100)] * 7, *[plant(rosea, 100)] * 3])[:2] == (alba, "species")
    assert names.name([*[plant(alba, 100)] * 6, *[plant(rosea, 100)] * 3])[:3] == ("Rosa", "genus", "plant")
    of_genbank = [plant(n, 100) | {"source": names.SOURCES["P"]} for n in (alba, alba, alba, rosea)]
    assert names.as_close(alba, of_genbank, every=True) == [rosea] and names.as_close(alba, of_genbank) == []
    assert names.name([plant(alba, 99.3)])[0] == alba and names.name([plant(alba, 99.1)])[:2] == ("Rosa", "genus")


def test_a_species_can_be_named_where_the_closest_records_disagree_on_the_group():
    algae = [dict(plant("Bathycoccus prasinos", 99.4), phylum="Chlorophyta")] * 7
    assert names.name([*algae, match("Cladococcus viminalis", 99.4, kingdom="")])[:3] == ("Bathycoccus prasinos", "species", "unclear")
    assert names.name([plant("Rosa alba", 100), match("Mucor albus", 99.6), match("Mucor albus", 100)])[1] != "species"


def test_specimens_that_are_close_enough_give_the_genus():
    assert names.name([match("Mucor sp.", 100, named=False), specimens("Russula", 99.6, 1, 2, named=False)])[:2] == ("Russula", "genus")


def test_further_matches_give_higher_levels():
    assert names.name([match("Amanita alba", 98.5)])[:2] == ("Amanita", "genus")
    assert names.name([match("Amanita alba", 95)])[:2] == ("F", "family")
    assert names.name([match("Amanita alba", 85)])[:3] == ("", "", "fungus")
    assert names.name([])[:3] == ("", "", "unclear")


def test_one_odd_record_in_many_does_not_undo_a_genus():
    moulds = [match(f"Cladosporium {x}", 100) for x in "abcdefghijklmnopqrs"]
    assert names.name([*moulds, plant("Theobroma cacao", 100, family="Malvaceae")])[:3] == ("Cladosporium", "genus", "fungus")
    assert names.name([moulds[0], plant("Theobroma cacao", 100, family="Malvaceae")])[:3] == ("", "", "unclear")


def test_groups():
    assert [names.group_of(dict(kingdom=k, phylum=p)) for k, p in (("Fungi", "Ascomycota"), ("Metazoa", "Nematoda"), ("Metazoa", "Chordata"), ("Viridiplantae", "Chlorophyta"),
        ("Viridiplantae", "Streptophyta"), ("", "Rhodophyta"), ("", "Oomycota"))] == ["fungus", "nematode", "other animal", "alga", "plant", "alga", "other"]


def soil(name, identity, **more):
    return dict(plant(name, identity, **more), source="GenBank environmental")


def test_an_environmental_record_gives_no_name_and_no_group():
    # DM63FD3E50D7ED: GenBank called its closest record a killifish from soil. The next one is the type of a fungus.
    fish = dict(soil("Cyprinodontiformes environmental sample", 99.3, named=False), kingdom="Metazoa", phylum="Chordata")
    assert names.name([fish, match("Cercophora trotae", 97.4)])[:3] == ("F", "family", "fungus")
    # DMD6545BF3F877: called a plant of the Lamiales, and 99.6% like a green alga.
    alga = dict(plant("Chlorococcum vacuolatum", 99.6), phylum="Chlorophyta")
    assert names.name([soil("Lamiales environmental sample", 100, named=False), alga])[2] == "alga"
    assert names.name([soil("uncultured Trebouxia", 100, named=False)])[:3] == ("", "", "unclear"), "nothing else is close"
    # Far closer than anything named: the group stands only if both say the same.
    assert names.name([soil("Orchidaceae environmental sample", 99, named=False), match("Mucor alba", 82)])[2] == "unclear"
    assert names.name([soil("Orchidaceae environmental sample", 99, named=False), plant("Rosa alba", 82)])[2] == "plant"


def test_records_with_a_doubtful_organism_are_left_out():
    killifish = "Cyprinodontiformes environmental sample isolate soil 4526 5.8S ribosomal RNA gene, partial sequence"
    assert not references.usable("MF486547.1", killifish) and references.usable("KP486547.1", killifish) and references.usable("MF486547.1", "Rosa alba voucher 1")
    assert not references.usable("MK424001.1", "UNVERIFIED_ORG: Huperzia serrata strain HL30-4-2")


def test_only_real_species_names_count_as_species():
    named = {x: references.species_of(x, {"species": x}) for x in ("Rosa alba", "Rosa sp. ABC-1", "Rosa cf. alba", "Rosa x hybrida", "uncultured plant", "Rosa", "Rosa alba var. nana")}
    assert {k for k, v in named.items() if v} == {"Rosa alba", "Rosa alba var. nana"} and named["Rosa alba var. nana"] == "Rosa alba"


def test_older_names_are_replaced_before_the_vote(tmp_path):
    near = tmp_path / "near"
    near.write_text("#!/bin/sh\ncase $1 in *U.ITS2.seg|*M.ITS2.seg) for n in 0 1 2; do printf 'a\\t%s\\t0\\t200\\tACGT\\n' $n; done;; esac\n")
    near.chmod(0o755)
    with gzip.open(tmp_path / "u.tsv.gz", "wt") as f:
        f.write("x\tFungi\tBasidiomycota\tC\tO\tOld family\tPhellinus\tx\n")
    for source in "MGTUPE":
        (tmp_path / f"{source}.ITS2.names.tsv").write_text("")
    duckdb.execute(f"copy (select 0 number, '' accession, '' mark, '' name, false named, '' genus, '' family, '' phylum, '' kingdom limit 0) to '{tmp_path}/P.ITS2.names.parquet' (format parquet)")
    (tmp_path / "U.ITS2.names.tsv").write_text("0\tPhellinus gilvus\tPhellinus\t1\tA\n1\tFuscoporia gilva\tFuscoporia\t1\tB\n2\tPhellinus rosea\tPhellinus\t1\tC\n")
    (tmp_path / "M.ITS2.names.tsv").write_text("0\tClavulina sp. 'IN04'\tClavulina\t1\tMM1\n1\tClavulina sp. 'IN-04'\tClavulina\t1\tMM2\n")

    def named():
        return {m["record"]: (m["name"], m["genus"], m["family"]) for m in names.References(tmp_path, near).matches({"a": "ACGT"}, "ITS2")["a"]}
    assert named()["A"] == ("Phellinus gilvus", "Phellinus", "Old family")
    (tmp_path / "taxonomy.json").write_text(json.dumps({"taxonomy_of": "2026-12-28", "genera": {"Fuscoporia": {"family": "Hymenochaetaceae", "phylum": "Basidiomycota"}},
        "names": [["phellinus Gilvus", "Fuscoporia gilva"], ["Clavulina sp. 'IN04'", "Clavulina decolorans"], ["Phellinus rosea", "Rosea alba var. rosea"]]}))
    assert named()["A"] == ("Fuscoporia gilva", "Fuscoporia", "Hymenochaetaceae")
    assert named()["C"] == ("Rosea alba var. rosea", "Rosea", "Old family"), "as MycoMap.org writes it"
    assert (named()["MM1"][0], named()["MM2"][0]) == ("Clavulina decolorans", "Clavulina sp. 'IN-04'"), "a specimen's name too, but only one that is on the list as written"
    assert names.References(tmp_path, near).taxonomy_of == "2026-12-28"
