"""Match submitters' host names to the NCBI taxonomy, through ENA's taxonomy service. Answers are cached."""
import json
import re
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from vocab import HOST_NAMES, MISSING

API = "https://www.ebi.ac.uk/ena/taxonomy/rest/"
TAIL = re.compile(r"\s+(?:roots?|leaf|leaves|soils?|rhizosphere|sticks?|sap|litter|wood|seedlings?|plants?|mesocosm|mesocsom|tissue|stems?|needles?|trees?|genotype.*|haplotype.*|clade.*|spp?\.?|spec\.|l\.?|linn\.?)$", re.I)


class Taxa:
    def __init__(self, path):
        self.path = Path(path)
        self.seen = json.loads(self.path.read_text()) if self.path.exists() else {}

    def _get(self, key):
        r = subprocess.run(["curl", "-sS", "--retry", "3", "-m", "60", "-w", "\n%{http_code}", API + urllib.parse.quote(key, safe="/")],
                           capture_output=True, text=True).stdout
        body, _, status = r.rpartition("\n")
        try:
            return key, json.loads(body)
        except ValueError:
            return key, None if status in ("400", "404", "200") else "failed"

    def fetch(self, keys):
        """Keys are 'tax-id/3694' or 'any-name/red maple'. Only new ones are asked for."""
        todo = [k for k in dict.fromkeys(keys) if k not in self.seen]
        for i in range(0, len(todo), 400):
            with ThreadPoolExecutor(8) as pool:
                self.seen.update((k, v) for k, v in pool.map(self._get, todo[i:i + 400]) if v != "failed")
            self.path.write_text(json.dumps(self.seen))

    def by_id(self, tax_id):
        return usable(self.seen.get(f"tax-id/{tax_id}"))

    def by_name(self, name):
        found = self.seen.get(f"any-name/{name}") or []
        good = [t for t in map(usable, found if isinstance(found, list) else [found]) if t]
        exact = [t for t in good if t["scientificName"].lower() == name.lower()]
        good = exact or good
        return good[0] if len(good) == 1 else None


def usable(t):
    """Only a named plant, animal, fungus or other eukaryote can be a host; 'soil metagenome' cannot."""
    if not t or t.get("metagenome") == "true" or not t.get("lineage", "").startswith("Eukaryota") or re.match(r"Fungi$|Microbiota$|Bacteria\b|.* environmental samples?$", t.get("scientificName", "")):
        return None
    return t


def candidates(text):
    """Names to try for one host value, best first."""
    if not text or MISSING.fullmatch(text):
        return []
    if ";" in text:                                                      # ENA joins repeated values: "Cultivar_t430;Sorghum bicolor"
        return list(dict.fromkeys(n for part in text.split(";") for n in candidates(part)))
    text = re.sub(r"[\"“”]|\(.*?\)|\[.*?\]", " ", text)
    text = re.sub(r"(?<=[A-Za-z])[._](?=[A-Za-z])", " ", text).replace("_", " ")
    text = re.sub(r"^(?:live|dead|young|mature|wild|cultivated|transgenic)\s+", "", re.sub(r"\s+", " ", text).strip(), flags=re.I)
    if text.lower() in HOST_NAMES:
        return [HOST_NAMES[text.lower()]]
    m = re.match(r"([A-Z][a-z]{3,}) [a-z-]{3,} [x×] (?:([A-Z][a-z]{3,}) )?[a-z-]{3,}", text)
    if m and m[2] in (None, m[1]):                                       # a hybrid within one genus is placed at the genus
        return [m[1]]
    if re.fullmatch(r"[A-Z][a-z]{2,} [x×] ?[a-z-]{3,}", text):               # a named hybrid: "Populus x canadensis"
        return [text.replace("×", "x "), text.split()[0]]
    if re.search(r"\b(?:and|or|x|mix|cross)\b|[/&+×,|]|\bsoil\b", text, re.I) and not re.search(r"fragaria x|citrus x", text, re.I):
        return []
    out = [text]
    short = re.sub(r"\s*(?:\bcv\b\.?|\bcultivar\b|\bvar\b\.? (?=[A-Z0-9])|').*$", "", text).strip()
    while TAIL.search(short):
        short = TAIL.sub("", short).strip()
    out.append(short)
    m = re.match(r"([A-Z][a-z]{2,} [a-z]{3,}(?:-[a-z]+)?)\b", short)
    if m:
        out.append(m[1])
    if short.lower() in HOST_NAMES:
        out.append(HOST_NAMES[short.lower()])
    m = re.fullmatch(r"([A-Z][a-z]{3,}) sp{1,2}\.?|([A-Z][a-z]{3,})", text)
    if m:
        out.append(m[1] or m[2])
    return [x for x in dict.fromkeys(out) if len(x) > 2]


GENERIC = {"plant", "plantae", "grass", "grasses", "native grasses", "prairie plants", "angiosperms", "animal", "human", "humans", "patient", "bee", "nematode", "mouse", "mice", "cat", "calf", "cow", "dog",
           "horse", "pig", "turfgrass", "rat", "rats", "sheep", "goat", "duck", "rabbit", "buffalo", "tea", "pea", "rye", "oat", "pear", "cherry", "plant sapiens", "plants", "tree", "trees", "piglet", "piglets", "flax", "coffee", "citrus", "db/db", "scn", "soy", "honeycrisp"}
NOT_HOSTS = {"bacteria", "prokaryotes", "fungi", "fungus", "microbes", "archaea"}   # "Bacteria" is also a genus of stick insect


class Titles:
    """Finds the one host a study title names, among names already resolved for this catalog."""
    def __init__(self, taxa, resolved):
        self.names = {t["scientificName"].lower(): t for t in resolved if re.fullmatch(r"[A-Z][a-z]{3,} [a-z-]{3,}|[A-Z][a-z]{4,}", t["scientificName"])}
        self.names.update({k: t for k, v in HOST_NAMES.items() if k not in GENERIC and (t := taxa.by_name(v))})
        self.names.update({t["commonName"].lower(): t for t in resolved if len(t.get("commonName") or "") > 6 and " " in t["commonName"]})
        self.rule = re.compile(r"\b(" + "|".join(re.escape(n) for n in sorted(self.names, key=len, reverse=True)) + r")(?:e?s)?\b", re.I)

    def host(self, title):
        title = re.sub(r"\bwild rice\b|\bcotton strips?\b|\bleaves and cotton\b", " ", title or "", flags=re.I)
        found = {self.names[n.lower()]["taxId"]: self.names[n.lower()] for n in self.rule.findall(title)}
        if len(found) > 1:                                              # "Pinus contorta (lodgepole pine)": keep the species, drop its own genus
            lines = [t["lineage"] for t in found.values()]
            found = {k: t for k, t in found.items() if not any(f"; {t['scientificName']};" in line for line in lines)}
        return next(iter(found.values())) if len(found) == 1 else None


GROUPS = [("human", "; Homo; "), ("mammal", "; Mammalia; "), ("bird", "; Aves; "), ("reptile or amphibian", "; Amphibia; "), ("reptile or amphibian", "; Lepidosauria; "),
          ("reptile or amphibian", "; Testudines"), ("reptile or amphibian", "; Crocodylia"), ("fish", "; Actinopterygii; "), ("fish", "; Chondrichthyes; "), ("insect", "; Insecta; "), ("tick, mite or spider", "; Arachnida; "),
          ("other arthropod", "; Arthropoda; "), ("nematode", "; Nematoda; "), ("coral or other cnidarian", "; Cnidaria; "), ("mollusc", "; Mollusca; "), ("sponge", "; Porifera; "), ("other animal", "; Metazoa; "),
          ("conifer", "; Pinopsida; "), ("grass or sedge", "; Poales; "), ("flowering plant", "; Magnoliopsida; "), ("fern or lycophyte", "; Polypodiopsida; "), ("fern or lycophyte", "; Lycopodiopsida; "),
          ("moss or liverwort", "; Bryophyta; "), ("moss or liverwort", "; Marchantiophyta; "), ("moss or liverwort", "; Bryopsida; "), ("other plant", "; Embryophyta; "), ("alga", "; Viridiplantae; "), ("alga", "; Rhodophyta; "), ("alga", "; Phaeophyceae; "),
          ("fungus", "; Fungi; ")]


def describe(t):
    """Columns for one taxon."""
    path = "; " + t["lineage"].strip().rstrip(";") + "; " + t["scientificName"] + "; "
    if t["scientificName"] in ("Viridiplantae", "Metazoa"):
        group = {"Viridiplantae": "other plant", "Metazoa": "other animal"}[t["scientificName"]]
    else:
        group = next((g for g, mark in GROUPS if mark in path), "other")
    names = [x.strip() for x in path.split(";") if x.strip()]
    family = next((x for x in reversed(names) if re.fullmatch(r"[A-Z][a-z]+(?:aceae|idae)", x)), None)
    species = t["scientificName"].split() if t.get("rank") in ("species", "subspecies", "varietas", "forma", "strain", "cultivar", "no rank", "forma specialis") else []
    species = " ".join(species[:3] if len(species) > 2 and species[1] == "x" else species[:2]) if len(species) > 1 and species[1][0].islower() and species[1] != "sp." else None
    kingdom = "plant" if group in ("conifer", "grass or sedge", "flowering plant", "fern or lycophyte", "moss or liverwort", "other plant", "alga") else group if group in ("human", "fungus", "other") else "animal"
    return dict(host=t["scientificName"], host_taxid=int(t["taxId"]), host_rank=t.get("rank"), host_species=species, host_family=family, host_group=group, host_kingdom=kingdom,
                host_common_name=t.get("commonName"))
