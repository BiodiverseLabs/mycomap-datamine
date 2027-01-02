"""What counts as one material, habitat or host, and which records are left out."""
import numpy as np

REGIONS = ("ITS1", "ITS2")
KINDS = ("material", "habitat", "host")

# Terms from ../terms joined into the classes the labels use. Materials that are not here (water, animals, food...) are not counted.
MATERIALS = {
    "soil": "soil", "rhizosphere soil": "soil", "root and soil": "soil", "root": "root", "leaf": "leaf", "stem or bark": "stem or bark",
    "flower": "flower, fruit or seed", "fruit": "flower, fruit or seed", "seed": "flower, fruit or seed", "pollen": "flower, fruit or seed",
    "litter": "litter", "dead wood": "dead wood", "wood": "dead wood", "air": "air"}
# Counted for habitat only, because they are no single material.
OTHER_MATERIALS = ("plant, part unstated", "dust or surface", "moss or lichen")
INDOORS = ("indoor", "greenhouse or laboratory")
NO_HABITAT = ("greenhouse or laboratory", "cave", "mine or industrial")
HOST_MATERIALS = ("root", "leaf", "stem or bark", "flower, fruit or seed")
LEAST_HOST_STUDIES = 8  # host families sampled by fewer studies are counted together as "other hosts"

# The archive gives these studies the wrong sample type (their titles and papers say so).
WRONG_TYPE = ("SRP622593", "SRP532943", "SRP612157", "SRP379617", "SRP345299", "SRP385575", "SRP356455",
              "SRP168348",  # filed as flowers and fruit, is the gut of butterflies
              "SRP429211",  # filed as soil and wood, is mushrooms and other specimens
              "SRP714764",  # filed as wood, is lichens
              "SRP219480",  # filed as litter, is decaying wood
              "SRP267160",  # filed as wood, is whole termites
              "DRP004367",  # filed as air, is the spores of a rust
              "SRP483651",  # filed as air, is cultures exposed to gases
              "SRP444626",  # filed as root, is ginger beer
              "SRP309185", "SRP512457",  # filed as fruit, are fermented coffee
              "SRP720003")  # filed as fruit, is waste eaten by fly larvae
# Filed as freshwater for the name of a place, the Wind River forest.
WRONG_HABITAT = ("SRP305354",)
# NEON names a plot's habitat after its plant cover. At these arctic and alpine sites the open plots are all tundra, not only those with sedges or dwarf shrubs.
TUNDRA_SITES = ("NEON-BARR", "NEON-HEAL", "NEON-NIWO", "NEON-TOOL")
# Not studies of fungi (their own DNA is of corals, insects, a plant or a bacterium), and left out of the editions made after 2026-12-24.
NOT_FUNGAL = ("ERP187184", "SRP699260", "SRP166770", "SRP172980", "SRP175110", "SRP325660", "SRP762744")
# Air studies filed as outdoor that were indoors, and the one study of dust or surfaces that was outdoors.
INDOOR_AIR = ("SRP144641", "SRP049464", "SRP693398", "SRP337130", "SRP706884", "ERP157029", "SRP335292", "SRP396880", "SRP339465", "SRP149187")
OUTDOOR_DUST = ("SRP356047",)

# Tested on studies they had not been found in, links to these did not agree at least twice as often as they went the opposite way, so none of them is shown.
# Asking for support inside single studies was not enough: flower, fruit or seed and ITS2's grassland still failed with it. None stands for both regions.
HIDDEN = {("material", None): ("dead wood", "flower, fruit or seed"), ("habitat", None): ("desert", "shrubland", "wetland"),
          ("habitat", "ITS1"): ("tundra or alpine",), ("habitat", "ITS2"): ("grassland",)}


def hidden(kind, region):
    return HIDDEN.get((kind, None), ()) + HIDDEN.get((kind, region), ())


def lab(study_group):
    """Study groups that come from one lab, with one protocol. Each NEON site is its own study group, but one lab reads the samples of them all.
    So they are compared with each other, as if they had a primer of their own, and are never on both sides of a test."""
    return "NEON" if study_group.startswith("NEON-") else study_group


def primers(found):
    """The primer group of a study, from the primers its paper names. Primers favour different fungi, so like is compared with like."""
    if not found or found != found:
        return "unknown"
    found = found.replace(" ", "")
    for name, group in (("5.8S-Fun", "58SFun"), ("ITS7", "ITS7"), ("86F", "86F"), ("ITS9", "ITS9"), ("KYO", "KYO"), ("ITS3", "ITS3"), ("58A2R", "58A2R"), ("BITS", "BITS")):
        if name in found:
            return group
    if "ITS1F" in found:
        return "ITS1F-ITS2" if "ITS2" in found else "ITS1F-ITS4"
    return "other"


def continents(column):
    """South America, Oceania and Antarctica each apart from the rest, which is North America, and so are the samples from people in all other places, from a pandas column of region groups: a fungus of one continent only must not look tied to what was sampled there."""
    apart = {"South America": "south", "Oceania": "oceania", "Antarctica": "antarctica", "Human studies elsewhere": "elsewhere"}
    return column.map(apart).fillna("north").to_numpy(dtype=object)


def biomes(column):
    """Biomes joined into seven groups, from a pandas column."""
    column = column.fillna("")
    groups = {"tropical grass": "Tropical.*Grasslands", "temperate broadleaf": "Broadleaf & Mixed", "conifer": "Conifer|Boreal", "grass": "Grasslands", "dry": "Medit|Desert", "tropical": "Tropical"}
    return np.select([column.str.contains(words) for words in groups.values()], list(groups), "other")
