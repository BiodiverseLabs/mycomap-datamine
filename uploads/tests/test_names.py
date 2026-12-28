"""What a sequence is called, given its closest references."""
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent.parent)]
import names  # noqa: E402
import references  # noqa: E402


def match(name, identity, kingdom="Fungi", phylum="Basidiomycota", family="F", named=True, bases="A", record="r"):
    return dict(name=name, identity=identity, kingdom=kingdom, phylum=phylum, family=family, genus=name.split()[0], named=named, bases=bases, record=record, source="UNITE")


def plant(name, identity, **more):
    return match(name, identity, kingdom="Viridiplantae", phylum="Streptophyta", **more)


def test_a_species_needs_every_close_reference_to_agree():
    assert names.name([match("Amanita alba", 100), match("Amanita alba", 99.3)])[:3] == ("Amanita alba", "species", "fungus")
    # The second one is less close, but close enough to be the species too.
    assert names.name([match("Amanita alba", 100), match("Amanita rosea", 99.3)])[:2] == ("Amanita", "genus")
    assert names.name([match("Amanita alba", 100), match("Amanita rosea", 99.1)])[:2] == ("Amanita alba", "species")


def test_a_plant_species_needs_two_reference_sequences():
    assert names.name([plant("Rosa alba", 100), plant("Rosa alba", 100)])[:3] == ("Rosa", "genus", "plant")
    assert names.name([plant("Rosa alba", 100), plant("Rosa alba", 99.5, bases="C")])[:2] == ("Rosa alba", "species")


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
