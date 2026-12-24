"""Check the links against where specimens and cultures with the same sequence were collected, according to their GenBank records.

  python specimens.py fetch WORK OUT --unite DIR      # which records match, and their source fields from GenBank: about 5 minutes
  python specimens.py compare WORK OUT

OUT is what tables.py wrote, and --unite the folder that lifestyles.py uses. Clones and uncultured records are left out, so this is independent of
the environmental samples that the links were counted from. Agreement is compared with the same links dealt out to each other's sequences.
Air can't be checked, because specimens are almost never recorded from air: `without air` leaves it out.
"""
import argparse
import json
import random
import re
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

import duckdb

from classes import REGIONS
from lifestyles import fasta

SITE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
MOST = 12  # records for one sequence
TIERS = ("within", "across_only", "mixed", "conflicting")
# The first material that fits a record counts, so litter comes before leaf, and dead wood before bark.
MATERIAL = {
    "litter": r"\blitter|leaf debris|fallen lea|dead lea|decaying lea|needle litter|duff",
    "dead wood": r"dead (wood|branch|trunk|twig|stem|log)|rotten|rotting|decay\w* (wood|log|branch|trunk)|\blogs?\b|fallen (branch|trunk|log|tree)|\bstump|driftwood|\bsnag|deadwood|dead (hardwood|conifer)|\bwood\b",
    "flower, fruit or seed": r"\bflower|\bfruit|\bseeds?\b|\bgrain|kernel|\bberr|pollen|\bcone\b|acorn|\bnuts?\b|\bpods?\b",
    "root": r"\broot|mycorrhiza|rhizome", "soil": r"\bsoil|rhizospher|\bpeat|\bhumus", "stem or bark": r"\bbark|\bstem|\btwig|\bbranch|\bcanker|\bcane\b|\btrunk",
    "leaf": r"\bleaf|\bleaves|needle|foliar|phyllo|foliage", "air": r"\bair\b|airborne"}
HABITAT = {
    "farmland": r"\bfield\b|farm|agricultur|crop|orchard|vineyard|plantation", "forest": r"forest|woodland|\bwoods\b", "grassland": r"grassland|prairie|pasture|meadow|lawn",
    "wetland": r"wetland|\bbog\b|marsh|swamp|\bfen\b", "tundra or alpine": r"tundra|alpine|arctic", "desert": r"desert", "urban or garden": r"garden|\bpark\b|urban|yard"}
KEPT = {"specimen_voucher", "strain", "isolate", "culture_collection", "type_material", "bio_material"}


def source(record):
    """(materials, habitats) that a GenBank record names, or None when it is not a specimen or culture."""
    names, values = record["subtype"].split("|"), record["subname"].split("|")
    if re.search("uncultured|environmental|metagenome", f"{record['organism']} {record['title']}", re.I) or {"clone", "clone_lib", "environmental_sample"} & set(names) or not KEPT & set(names):
        return None
    said = dict(zip(names, values)) if len(names) == len(values) else {}
    place = said.get("isolation_source", "").lower()
    material = f"{place} {said.get('tissue_type', '')}".lower()
    return {next((m for m, words in MATERIAL.items() if re.search(words, material)), None)} - {None}, {h for h, words in HABITAT.items() if re.search(words, place)}


def links(con, out, region):
    """{k: [(kind, tier, class)]}"""
    said = defaultdict(list)
    columns = [(kind, tier) for kind in ("material", "habitat") for tier in TIERS]
    for k, *row in con.execute(f"select k, {', '.join(f'{kind}_{tier}' for kind, tier in columns)} from read_parquet('{out}/{region}_ecology.parquet') where may_not_be_a_fungus is null").fetchall():
        for (kind, tier), names in zip(columns, row):
            said[k] += [(kind, tier, c) for c in (names or "").split("; ") if c]
    return {k: v for k, v in said.items() if v}


def ask(accessions):
    body = urllib.parse.urlencode({"db": "nuccore", "id": ",".join(accessions), "retmode": "json", "version": "2.0"}).encode()
    for wait in (2, 5, 15, None):
        time.sleep(0.4)  # NCBI allows three requests a second
        try:
            with urllib.request.urlopen(SITE, body, timeout=90) as r:
                said = json.loads(r.read().decode(), strict=False)["result"]
            return [said[u] for u in said["uids"]]
        except (OSError, KeyError, ValueError):
            if wait is None:
                raise
            time.sleep(wait)


def fetch(work, out, unite):
    con, matched, rng = duckdb.connect(), [], random.Random(1)
    for region in REGIONS:
        wanted, records = links(con, out, region), defaultdict(list)
        keys = {s: k for k, s in con.execute(f"select k, sequence from read_parquet('{work}/{region}/sequences.parquet')").fetchall() if k in wanted}
        for name, sequence in fasta(f"{unite}/unite2024{region}.fasta"):
            if sequence in keys and not name.startswith("UDB"):  # UNITE's own records are not in GenBank
                records[keys[sequence]].append(name)
        matched += [(region, k, a) for k, names in records.items() for a in rng.sample(names, min(MOST, len(names)))]
    accessions, found = sorted({a for _, _, a in matched}), {}
    for i in range(0, len(accessions), 250):
        for r in ask(accessions[i:i + 250]):
            found[r.get("caption", "")] = {field: r.get(field, "") for field in ("organism", "title", "subtype", "subname")}
    with open(f"{work}/specimens.jsonl", "w") as f:
        for region, k, accession in matched:
            if accession.split(".")[0] in found:
                f.write(json.dumps({"region": region, "k": k, "accession": accession, **found[accession.split(".")[0]]}) + "\n")
    print("records matched", len(accessions), "found", len(found))


def compare(work, out):
    con, places = duckdb.connect(), defaultdict(lambda: {"material": set(), "habitat": set()})
    used = set()
    with open(f"{work}/specimens.jsonl") as f:
        for line in f:
            r = json.loads(line)
            if (said := source(r)) and any(said):
                used.add(r["accession"])
                places[r["region"], r["k"]]["material"] |= said[0]
                places[r["region"], r["k"]]["habitat"] |= said[1]
    print("specimen and culture records with a place", len(used))
    rows = [(kind, tier, c, places[region, k][kind]) for region in REGIONS for k, said in links(con, out, region).items() if (region, k) in places for kind, tier, c in said if places[region, k][kind]]
    rng = random.Random(2)

    def show(name, some):
        if some:
            dealt, chance = [c for _, _, c, _ in some], []
            for _ in range(200):
                rng.shuffle(dealt)
                chance.append(sum(c in r[3] for c, r in zip(dealt, some)) / len(some))
            print(f"  {name}: {len(some)} links, {sum(c in where for _, _, c, where in some) / len(some):.0%} agree, {sum(chance) / len(chance):.0%} by chance")

    for kind in ("material", "habitat"):
        print(kind)
        shown = [r for r in rows if r[0] == kind and r[1] != "conflicting"]
        show("shown on the site", shown)
        if kind == "material":
            show("without air", [r for r in shown if r[2] != "air"])
        show("conflicting", [r for r in rows if r[0] == kind and r[1] == "conflicting"])
        for c, n in Counter(r[2] for r in shown).most_common():
            if n > 9:
                agree = sum(c in r[3] for r in shown if r[2] == c) / n
                print(f"    {c}: {n} links, {agree:.0%} agree")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=("fetch", "compare"))
    p.add_argument("work")
    p.add_argument("out")
    p.add_argument("--unite")
    a = p.parse_args()
    if a.step == "fetch":
        if not a.unite:
            p.error("fetch needs --unite")
        fetch(a.work, a.out, a.unite)
    else:
        compare(a.work, a.out)


if __name__ == "__main__":
    main()
