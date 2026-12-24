"""Read the lifestyles that FungalTraits and FUNGuild give each genus. Neither database is copied into this repository (README.md)."""
import csv
import re
from collections import Counter

# FungalTraits' primary lifestyles joined into broad ones. The first that fits counts.
BROAD = (("lichenized", "lichenized"), ("ectomyc", "ectomycorrhizal"), ("arbuscular", "arbuscular mycorrhizal"), ("saprotroph", "saprotroph"), ("sooty", "epiphyte"),
         ("epiphyte", "epiphyte"), ("plant_path", "plant pathogen"), ("lichen_par", "parasite of fungi or lichens"), ("mycopara", "parasite of fungi or lichens"),
         ("foliar_endo", "endophyte"), ("root_endo", "endophyte"), ("animal", "animal-associated"), ("arthropod", "animal-associated"))
GUILDS = (("lichenized", "lichenized"), ("ectomyc", "ectomycorrhizal"), ("arbuscular", "arbuscular mycorrhizal"), ("sapro", "saprotroph"), ("rotter", "saprotroph"),
          ("epiphyte", "epiphyte"), ("plant pathogen", "plant pathogen"), ("fungal parasite", "parasite of fungi or lichens"), ("lichen parasite", "parasite of fungi or lichens"),
          ("mycopara", "parasite of fungi or lichens"), ("endophyte", "endophyte"), ("animal", "animal-associated"), ("insect", "animal-associated"), ("arthropod", "animal-associated"))
GENUS = "13"  # FUNGuild's number for the rank of genus

SAME = 2.0        # hits this close to the best one vote, in points of identity
VOTES = 20        # at most, for one species: one much-sequenced species can't decide alone, and a few misnamed records can't block
AGREE = 0.85      # share of the votes
LEAST_IDENTITY = 90
# These were often wrong when the genus was not in the reference, so they need a named genus and a near-exact match.
UNSURE, UNSURE_IDENTITY = ("endophyte", "epiphyte", "parasite of fungi or lichens"), 98.5


def broad(primary):
    return next((said for word, said in BROAD if word in primary), "other") if primary else ""


class Traits:
    def __init__(self, fungaltraits, funguild):
        self.fungaltraits, self.funguild = {}, {}
        with open(fungaltraits, encoding="utf-8", errors="replace") as f:
            for r in csv.DictReader(f):
                if r["GENUS"] not in self.fungaltraits or (r["primary_lifestyle"] and not self.primary(r["GENUS"])):
                    self.fungaltraits[r["GENUS"]] = r
        with open(funguild, encoding="utf-8", errors="replace") as f:
            for r in csv.DictReader(f):
                if r["taxonomicLevel"] == GENUS:
                    self.funguild.setdefault(r["taxon"], r["guild"])

    def primary(self, genus):
        return self.fungaltraits.get(genus, {}).get("primary_lifestyle", "")

    def secondary(self, genus):
        return self.fungaltraits.get(genus, {}).get("Secondary_lifestyle", "")

    def guilds(self, genus):
        """FUNGuild's guilds of a genus in the broad terms, joined by +."""
        words = (w.strip().lower() for w in re.split("[-,]", self.funguild.get(genus, "").replace("|", "")))
        return "+".join(sorted({next((said for word, said in GUILDS if word in w), "other") for w in words if w and w != "null"}))


def vote(hits, traits):
    """The genus and broad lifestyle that the closest records agree on. hits: (identity, genus, species, records), one for each reference sequence.
    Gives the best identity, the leading genus with its share of the votes, and the leading lifestyle with its share."""
    best, records = max(h[0] for h in hits), Counter()
    for identity, genus, species, n in hits:
        if identity >= best - SAME:
            records[genus, species] += n
    genera, lifestyles = Counter(), Counter()
    for (genus, _), n in records.items():
        genera[genus] += min(n, VOTES)
        lifestyles[broad(traits.primary(genus))] += min(n, VOTES)
    total = sum(genera.values())
    (genus, g), (lifestyle, n) = genera.most_common(1)[0], lifestyles.most_common(1)[0]
    return best, genus, g / total, lifestyle, n / total


def predict(hits, traits):
    """What is said of a sequence: its best identity, and a genus and lifestyle where the closest records agree."""
    said = {"match_identity": 0.0, "genus": "", "lifestyle": "", "genus_uncertain": "", "fungaltraits_primary": "", "fungaltraits_secondary": "", "funguild": ""}
    if not hits:
        return said
    said["match_identity"], genus, genus_share, lifestyle, lifestyle_share = vote(hits, traits)
    if said["match_identity"] < LEAST_IDENTITY:
        return said
    if genus_share >= AGREE:
        said |= {"genus": genus, "fungaltraits_primary": traits.primary(genus), "fungaltraits_secondary": traits.secondary(genus), "funguild": traits.guilds(genus)}
    if lifestyle_share >= AGREE and not (lifestyle in UNSURE and not (said["match_identity"] >= UNSURE_IDENTITY and said["genus"])):
        said["lifestyle"] = lifestyle
        said["genus_uncertain"] = "yes" if lifestyle and not said["genus"] else ""
    return said
