"""Give each sequence a tentative name and a likely group, from its closest references, and keep the matches that the name rests on.

  python names.py SEQUENCES REFERENCES NEAR OUT      # SEQUENCES: a parquet file with region and sequence. NEAR: the program search/src/bin/near.rs

A name can change when the references do. The DM number depends only on the bases and never changes.

REFERENCES holds, for ITS1 and ITS2, X.REGION.seg and its names, where X is
    M  MycoMap's specimens   G  specimens named only to genus   T  GenBank's fungal types   U  UNITE   (X.REGION.names.tsv: number, name, genus, records, one record)
    P  plants, animals, algae and other non-fungi from GenBank (P.REGION.names.parquet, from references.py)
    E  GenBank's environmental records of these, such as "uncultured Chlorophyta" (E.REGION.names.parquet, from references.py)
and u.tsv.gz, UNITE's ranks for each fungal genus.

The level of a name depends on the closest match by adjusted identity:
    species  99.2% or more, and every reference that close names the same species. Plants need two different reference sequences that agree
    genus    98% or more, and at least 90% of the closest references are of that genus
    family   90% or more, and at least 90% of the closest references are of that family
Otherwise only the likely group is given, from a match of 80% or more, or nothing.
An environmental record never gives a name or a group, because nobody saw its organism: some of GenBank's soil "animals" are fungi. Where one is much closer
than every other reference and says another group than they do, the group is unclear.

These limits were tested by naming references from the others, with each one's own sequence left out. For ITS2, the species was right for 291 of 301 fungi, 1,354 of
1,449 animals and 281 of 316 plants. With one agreeing sequence enough, plants would have been right for only 627 of 857.
"""
import argparse
import csv
import gzip
import json
import os
import subprocess
from collections import Counter, defaultdict

import duckdb

SPECIES, GENUS, FAMILY, GROUP = 99.2, 98, 90, 80
MUCH = 5                        # percent closer that an environmental record has to be to cast doubt on a group
AGREE = 0.9                     # some GenBank records of plants hold the DNA of a mold on them, so one odd record must not undo a genus
SHOWN = 5                       # matches kept for each source
LINES = 8                       # lines of matches in a report
# Percent by adjusted identity, percent by plain count, and matches kept for each source: all that count for a species, the closest few, and far ones.
SEARCHES = ((100 - SPECIES, 4, 100), (5, 8, SHOWN), (100 - GROUP, 25, SHOWN))
SOURCES = {"M": "MycoMap specimen", "G": "MycoMap specimen", "T": "GenBank type", "U": "UNITE", "P": "GenBank", "E": "GenBank environmental"}
GROUPS = {"Fungi": "fungus", "Viridiplantae": "plant", "Nematoda": "nematode", "Metazoa": "other animal", "Rhodophyta": "alga", "Chlorophyta": "alga"}


class References:
    def __init__(self, folder, near):
        self.folder, self.near, ranks = folder, near, defaultdict(Counter)
        with gzip.open(f"{folder}/u.tsv.gz", "rt") as f:
            for _, kingdom, phylum, class_, order, family, genus, _ in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                ranks[genus][family, order, class_, phylum, kingdom] += 1
        self.ranks = {g: c.most_common(1)[0][0] for g, c in ranks.items()}
        self.names = {}

    def of(self, source, region):
        """{number: [(name, is it a species, genus, family, phylum, kingdom, record, mark)]}"""
        if (source, region) not in self.names:
            out = defaultdict(list)
            if source in "PE":
                for row in duckdb.execute(f"""select number, name, named, genus, family, phylum, kingdom, accession, mark from '{self.folder}/{source}.{region}.names.parquet'
                        order by number, mark = 'type' desc, mark = 'voucher' desc, accession""").fetchall():
                    out[row[0]].append(row[1:])
            else:
                mark = {"T": "type", "U": ""}.get(source, "specimen")
                with open(f"{self.folder}/{source}.{region}.names.tsv") as f:
                    for number, name, genus, _, record in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                        family, _, _, phylum, _ = self.ranks.get(genus, ("",) * 5)
                        out[int(number)].append((name, source != "G", genus, family, phylum, "Fungi", record, mark))
            self.names[source, region] = out
        return self.names[source, region]

    def matches(self, sequences, region):
        """{key: [match]}, closest first. sequences: {key: bases}"""
        found = defaultdict(list)
        for percent, look, top in SEARCHES[:2]:
            self.search(found, sequences, region, percent, look, top)
        # Looking far is slow, so only where nothing is near, or nothing that can give a group.
        far = {k: s for k, s in sequences.items() if not any(counts(m) for m in found.get(k, ()))}
        self.search(found, far, region, *SEARCHES[2])
        order, out = list(SOURCES.values()), {}
        for key, matches in found.items():
            unique = {}
            for m in matches:                                                # a type that UNITE holds too stays a type
                unique.setdefault((m["record"], m["name"]), m)
            out[key] = sorted(unique.values(), key=lambda m: (-m["identity"], order.index(m["source"]), m["mark"] == "", m["record"]))
        return out

    def search(self, found, sequences, region, percent, look, top):
        text = "".join(f"{k}\t{s}\n" for k, s in sequences.items())
        for source in SOURCES if sequences else ():
            if source == "E" and not os.path.exists(f"{self.folder}/E.{region}.seg"):      # references made before 2026-12-28 have none
                continue
            names = self.of(source, region)
            done = subprocess.run([self.near, f"{self.folder}/{source}.{region}.seg", f"{percent:.1f}", str(look), str(top)], input=text, capture_output=True, text=True, check=True)
            for line in done.stdout.splitlines():
                key, number, edits, scored, bases = line.split("\t")
                for name, named, genus, family, phylum, kingdom, record, mark in names.get(int(number), ()):
                    found[key].append(dict(identity=100 * (1 - int(edits) / int(scored)), differences=int(edits), compared=int(scored), source=SOURCES[source], mark=mark,
                        record=record, name=name, named=bool(named), genus=known(genus), family=known(family), phylum=known(phylum), kingdom=known(kingdom), bases=bases))


def known(rank):
    return "" if not rank or "ncertae" in rank or "unidentified" in rank.lower() else rank


def group_of(match):
    if match["kingdom"] == "Fungi":
        return "fungus"
    return GROUPS.get(match["phylum"]) or GROUPS.get(match["kingdom"]) or "other"


def counts(match):
    """Whether a match can give a name or a group."""
    return match["source"] != SOURCES["E"]


def one(values):
    values = set(values)
    return values.pop() if len(values) == 1 and "" not in values else ""


def most(values):
    """What at least nine in ten of the records say. Records that say nothing are left out."""
    count = Counter(v for v in values if v)
    value, n = count.most_common(1)[0] if count else ("", 0)
    return value if n and n >= AGREE * sum(count.values()) else ""


def name(matches):
    """(name, level, group, why) from the matches of one sequence."""
    if not matches:
        return "", "", "unclear", f"no reference {GROUP}% or more alike"
    seen, environmental = [m for m in matches if counts(m)], [m for m in matches if not counts(m)]
    if not seen:
        return "", "", "unclear", "only environmental records are close"
    best = seen[0]["identity"]
    closest = [m for m in seen if m["identity"] >= best - 1e-9]
    group = most(group_of(m) for m in closest) or "unclear"
    if environmental and environmental[0]["identity"] > best + MUCH and any(group_of(m) != group for m in environmental if m["identity"] >= environmental[0]["identity"] - 1e-9):
        group = "unclear"
    near = [m for m in seen if m["identity"] >= SPECIES - 1e-9 and m["named"]]
    why = ""
    if near:
        species = one(m["name"] for m in near)
        if species and (group != "plant" or len({m["bases"] for m in near}) > 1):
            return species, "species", group, f"every named reference at {SPECIES}% or more agrees"
        why = "only one reference sequence is this close, too few for a plant species" if species else \
            f"{len({m['name'] for m in near})} species are this close"
    genus, family = most(m["genus"] for m in closest), most(m["family"] for m in closest)
    if best >= GENUS - 1e-9 and genus:
        return genus, "genus", group, why or f"the closest reference is {best:.1f}% alike"
    if best >= FAMILY - 1e-9 and family:
        return family, "family", group, why or f"the closest reference is {best:.1f}% alike"
    return "", "", group, why or f"the closest reference is {best:.1f}% alike"


def summary(matches):
    """Records of the same name that are equally close become one line, with one record and how many there are."""
    out = {}
    for m in matches:
        key = m["name"], round(m["identity"], 3), m["source"], m["mark"]
        if key in out:
            out[key]["records"] += 1
        else:
            out[key] = dict(m, records=1)
    return sorted(out.values(), key=lambda m: (-round(m["identity"], 3), -m["records"], m["name"]))


def table(called):
    """The file that report.py reads. called: {(region, sequence): matches}"""
    import pandas as pd  # the site's server names sequences without it
    out = []
    for (region, sequence), matches in called.items():
        lines = summary(matches)
        shown = [{k: m[k] for k in ("name", "record", "records", "identity", "differences", "compared", "source", "mark")} for m in lines[:LINES]]
        out.append((region, sequence, *name(matches), json.dumps(shown), len(lines)))
    return pd.DataFrame(out, columns="region sequence name level group_ why matches close".split())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("sequences", "references", "near", "out"):
        p.add_argument(x)
    a = p.parse_args()
    references, called = References(a.references, a.near), {}
    for region in ("ITS1", "ITS2"):
        sequences = [s for s, in duckdb.execute(f"select distinct sequence from '{a.sequences}' where region = '{region}' order by 1").fetchall()]
        found = references.matches({str(i): s for i, s in enumerate(sequences)}, region)
        called.update({(region, s): found.get(str(i), []) for i, s in enumerate(sequences)})
        print(f"{region}: {len(sequences)} sequences, {len(found)} with a reference", flush=True)
    con = duckdb.connect()
    con.register("t", table(called))
    con.execute(f"copy (select * from t) to '{a.out}' (format parquet)")


if __name__ == "__main__":
    main()
