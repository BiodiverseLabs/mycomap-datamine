"""Give each sequence a tentative name and a likely group, from its closest references, and keep the matches that the name rests on.

  python names.py SEQUENCES REFERENCES NEAR OUT      # SEQUENCES: a parquet file with region and sequence. NEAR: the program search/src/bin/near.rs

A name can change when the references do. The DM number depends only on the bases and never changes.

REFERENCES holds, for ITS1 and ITS2, X.REGION.seg and its names, where X is
    M  MycoMap's validated specimens (M.REGION.names.parquet, from voucher_references.py)
    G  MycoMap's other specimens, named only to genus   T  GenBank's fungal types   U  UNITE   (X.REGION.names.tsv: number, name, genus, records, one record)
    N  ordinary GenBank records of fungi, from ordinary.py, in files like those of T and U. Older references have none
    P  plants, animals, algae and other non-fungi from GenBank (P.REGION.names.parquet, from references.py)
    E  GenBank's environmental records of these, such as "uncultured Chlorophyta" (E.REGION.names.parquet, from references.py)
u.tsv.gz, UNITE's ranks for each fungal genus, and taxonomy.json when there is one: MycoMap.org's list of older names and those it uses instead
({"taxonomy_of": when, "names": [[older, current]], "genera": {genus: {"family", "phylum", ...}}}). The names of all references, MycoMap's specimens too, are replaced
before anything else looks at them, so that records of one species under two names count together. A name is looked up as it is written, apart from capitals.

A fungus gets its species as MycoMap's Validation names a specimen (RULE). Each step is only for what the one before leaves without a name:
    1. MycoMap's validated specimens vote, one vote for each specimen: two or more match exactly and all of those agree, or 70% of those
       99.5% alike or more. One specimen is enough when it is the only one there
    2. they vote again, at least two and 70% of those 99.2% alike or more, unless a specimen or a type of another species is closer than the one that wins
    3. every validated specimen with a species name that is 99.5% alike or more is of one species. When they are of several, only their genus or family is given
    4. where no validated specimen with a species name is that close: 70% of the records with a species name in GenBank and UNITE that are 99.5% alike or more, in the
       genus of the specimens when there are any. One record is enough when it is the only one
    5. the same at 99.2%, unless a validated specimen that close is of another species. A single specimen there can stop a name but not give one
A genus with a single specimen at 99.5% or more is passed over when GenBank and UNITE have species that close and none of them is of that genus. Some validated specimens
hold the DNA of a mold on them, and such a specimen would give its name to every read of that mold.
MycoMap comes first because many records in GenBank and UNITE have a wrong name. A specimen that isn't validated decides nothing; it is only listed.
Only references that the whole sequence is close to count for this, not those with a long piece missing.
Anything else gets its species by steps 4 and 5. A species that one record of GenBank or UNITE alone gave is marked (one_sequence), and so is a plant's when all its
records have one sequence, because plants often share their ITS. Where that one record is an ordinary one of GenBank, one_record says so too: some have a wrong name.

Without a species, the closest match by adjusted identity gives
    genus    98% or more, and at least 90% of the closest references are of that genus
    family   90% or more, and at least 90% of the closest references are of that family
Otherwise only the likely group is given, from a match of 80% or more, or nothing.
An environmental record never gives a name or a group, because nobody saw its organism: some of GenBank's soil "animals" are fungi. Where one is much closer
than every other reference and says another group than they do, the group is unclear.

The rule for fungi was tried on 6,000 specimens and 6,000 GenBank types, each with its own records left out: 5,308 specimens got their own name, 189 another and 503 none.
Of the types, 3,250 got their own, 926 another, many of them synonyms or species that ITS can't tell apart, and 1,824 none.
Eight thousand GenBank records of other groups were tried the same way, 1,000 of each region for each group. Their own name, another, none:
    plants 861, 140 and 999, and of those that rest on one sequence 316 and 91; nematodes 1,617, 65 and 318; other animals 1,443, 89 and 468; algae 1,394, 100 and 506.
With 90% of the records needed, 437 fewer of the fungal types had a name, 185 their own and 252 another. Nearly all of these share their ITS with the other species.
"""
import argparse
import csv
import gzip
import json
import os
import re
import subprocess
from collections import Counter, defaultdict

import duckdb

FIRST, SPECIES, GENUS, FAMILY, GROUP = 99.5, 99.2, 98, 90, 80
# Settings of the rule for fungi. Specimens that have to agree at each limit, which part of those that vote, and whether MycoMap goes before GenBank and UNITE.
LEAST, SHARE, MYCOMAP_FIRST = {FIRST: 1, SPECIES: 2}, 0.7, True
MUCH = 5                        # percent closer that an environmental record has to be to cast doubt on a group
DATABASES_SHARE = 0.7           # of the named records in GenBank and UNITE that have to be of one species
AGREE = 0.9                     # some GenBank records of plants hold the DNA of a mold on them, so one odd record must not undo a genus
RULE = f"MycoMap specimens {FIRST}% then {SPECIES}%, then others {DATABASES_SHARE:.0%}, 2026-12-28"      # says in a report which rule named it. Change the date with the rule
UNSURE = "not validated"
RECORDS = "named references"      # in the reason for a name that specimens did not give
ONE = ", all with one sequence"  # of a plant
ORDINARY = ", an ordinary GenBank record"  # not a type, and not checked by UNITE
PART = 5000                     # sequences named at a time
SHOWN = 5                       # matches kept for each source
LINES = 8                       # lines of matches in a report
# Percent by adjusted identity, percent by plain count, and matches kept for each source: all that count for a species, the closest few, and far ones.
SEARCHES = ((100 - SPECIES, 4, 1000), (5, 8, SHOWN), (100 - GROUP, 25, SHOWN))
SOURCES = {"M": "MycoMap specimen", "G": "MycoMap specimen", "T": "GenBank type", "U": "UNITE", "P": "GenBank", "N": "GenBank", "E": "GenBank environmental"}
DATABASES = SOURCES["T"], SOURCES["U"]          # of fungi. GenBank's plants and animals neither pass over a specimen nor are listed beside a fungus
GROUPS = {"Fungi": "fungus", "Viridiplantae": "plant", "Nematoda": "nematode", "Metazoa": "other animal", "Rhodophyta": "alga", "Chlorophyta": "alga"}


PROVISIONAL = re.compile(r"\b(sp|cf|aff|nr|indet|gr|grp|complex|clade|nov|unidentified|uncultured|(sub)?(sect|section|ser|series|gen|genus)|subg|stirps)\b", re.I)
QUOTES = "'\"\u201c\u201d\u2018\u2019"


def is_species(name):
    """Whether a name is a species: two words, or a code in quotes such as Russula sp. 'IN12'."""
    if re.search(f"[{QUOTES}]", name):
        return bool(re.match(r"[A-Z][a-z-]+ ", name))
    return bool(re.match(r"[A-Z][a-z-]+ [a-z][a-z-]+", name)) and not PROVISIONAL.search(name)


def same(name):
    """One spelling for the ways a code is written: Russula sp. 'IN 12', Russula “IN-12”, Russula IN12. As normalizeSpeciesName of MycoMap's Validation."""
    quoted, sp = re.search(f"[{QUOTES}]", name), re.search(r"\bsp[.-]\s*", name, re.I)
    if sp and not quoted and (m := re.match(r"([A-Z][a-z]+)\s+sp[.-]\s*.", name)):
        return f"{m[1]} sp."
    if not quoted and not sp and not re.search("[0-9]", name):
        return name
    m = re.fullmatch(rf"([A-Z][a-z]+)\s+(?:sp[.-]\s*)?[{QUOTES}]*(?:sp-\s*)?([^{QUOTES}]+?)[{QUOTES}]*", name)
    return f"{m[1]} sp. '{re.sub(r'-(?=[0-9]+$)', '', re.sub(r'[ ]+', '-', m[2].strip()))}'" if m else name


def taxonomy(path):
    """(when, {older name in small letters: the one MycoMap.org uses}, {genus: ranks}) of its list, or nothing where there is no list."""
    if not os.path.exists(path):
        return None, {}, {}
    with open(path, encoding="utf-8") as f:
        said = json.load(f)
    return said["taxonomy_of"], {old.lower(): new for old, new in said["names"]}, said["genera"]


class References:
    def __init__(self, folder, near):
        self.folder, self.near, ranks = folder, near, defaultdict(Counter)
        with gzip.open(f"{folder}/u.tsv.gz", "rt") as f:
            for _, kingdom, phylum, class_, order, family, genus, _ in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                ranks[genus][family, order, class_, phylum, kingdom] += 1
        self.ranks = {g: c.most_common(1)[0][0] for g, c in ranks.items()}
        self.names = {}
        self.taxonomy_of, self.current, self.genera = taxonomy(f"{folder}/taxonomy.json")

    def of(self, source, region):
        """{number: [(name, is it a species, genus, family, phylum, kingdom, record, mark, records, specimens that vote)]}"""
        if (source, region) not in self.names:
            out = defaultdict(list)
            if source in "PE":
                for row in duckdb.execute(f"""select number, name, named, genus, family, phylum, kingdom, accession, mark from '{self.folder}/{source}.{region}.names.parquet'
                        order by number, mark = 'type' desc, mark = 'voucher' desc, accession""").fetchall():
                    out[row[0]].append((*row[1:], 1, ()))
            elif source == "M" and os.path.exists(f"{self.folder}/M.{region}.names.parquet"):
                for row in duckdb.execute(f"""select number, name, any_value(named), any_value(genus), any_value(family), any_value(phylum), any_value(kingdom),
                        arg_min(record, substr(record, 3)::bigint), 'specimen', sum(records)::int, list(distinct specimen order by specimen)
                        from '{self.folder}/M.{region}.names.parquet' group by number, name order by number, name""").fetchall():
                    out[row[0]].append(row[1:])
            else:
                mark = {"T": "type", "U": "", "N": "", "G": UNSURE}.get(source, "specimen")
                with open(f"{self.folder}/{source}.{region}.names.tsv") as f:
                    for number, name, genus, records, record in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                        family, _, _, phylum, _ = self.ranks.get(genus, ("",) * 5)
                        out[int(number)].append((name, source != "G", genus, family, phylum, "Fungi", record, mark, int(records), ()))
            self.names[source, region] = out
        return self.names[source, region]

    def today(self, name, genus, family, phylum):
        """The name MycoMap.org uses for this one, with its genus, family and phylum."""
        name = self.current[name.lower()]
        new = name.split()[0]
        if new != genus:
            of_unite, ranks = self.ranks.get(new, ("",) * 5), self.genera.get(new, {})
            family, phylum = ranks.get("family") or of_unite[0] or family, ranks.get("phylum") or of_unite[3] or phylum
        return name, new, family, phylum

    def matches(self, sequences, region):
        """{key: [match]}, closest first. sequences: {key: bases}"""
        found = defaultdict(list)
        for i, (percent, look, top) in enumerate(SEARCHES[:2]):
            self.search(found, sequences, region, percent, look, top, whole=i == 0)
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

    def search(self, found, sequences, region, percent, look, top, whole=False):
        text = "".join(f"{k}\t{s}\n" for k, s in sequences.items())
        for source in SOURCES if sequences else ():
            if source in "EN" and not os.path.exists(f"{self.folder}/{source}.{region}.seg"):      # references made before 2026-12-28 have none
                continue
            names = self.of(source, region)
            done = subprocess.run([self.near, f"{self.folder}/{source}.{region}.seg", f"{percent:.1f}", str(look), str(top)], input=text, capture_output=True, text=True, check=True)
            for line in done.stdout.splitlines():
                key, number, edits, scored, bases = line.split("\t")
                for name, named, genus, family, phylum, kingdom, record, mark, records, specimens in names.get(int(number), ()):
                    name = name.rstrip(" ,")
                    if name.lower() in self.current:
                        name, genus, family, phylum = self.today(name, genus, family, phylum)
                    found[key].append(dict(identity=100 * (1 - int(edits) / int(scored)), differences=int(edits), compared=int(scored), source=SOURCES[source], mark=mark,
                        record=record, name=name, named=bool(named) and "/" not in name and (source != "M" or is_species(name)), genus=known(genus), family=known(family), phylum=known(phylum), kingdom=known(kingdom), bases=bases,
                        records=records, specimens=specimens, whole=whole))


def known(rank):
    return "" if not rank or "ncertae" in rank or "unidentified" in rank.lower() else rank


def group_of(match):
    if match["kingdom"] == "Fungi":
        return "fungus"
    return GROUPS.get(match["phylum"]) or GROUPS.get(match["kingdom"]) or "other"


def counts(match):
    """Whether a match can give a name. An environmental record can't, and neither can a specimen that isn't validated."""
    return match["source"] != SOURCES["E"] and match["mark"] != UNSURE


def most(values):
    """What at least nine in ten of the records say. Records that say nothing are left out."""
    count = Counter(v for v in values if v)
    value, n = count.most_common(1)[0] if count else ("", 0)
    return value if n and n >= AGREE * sum(count.values()) else ""


def often(names_, share, least=1):
    """(name as most write it, how many, of how many) of the name that `share` of the list have, or None. Ways to write one name count together."""
    count, written = Counter(), defaultdict(Counter)
    for n, k in names_:
        count[same(n)] += k
        written[same(n)][n] += k
    if not count:
        return None
    top, k = count.most_common(1)[0]
    of = sum(count.values())
    return (min(written[top], key=lambda n: (-written[top][n], n)), k, of) if k >= least and k >= share * of - 1e-9 else None


def votes(voters, limit):
    """The vote of the validated specimens at `limit` or more: (name, how many, of how many), or None."""
    best, least = {}, LEAST[limit]
    for m in voters:
        for specimen in m["specimens"] if m["percent"] >= limit else ():
            key = specimen, same(m["name"])
            best[key] = max((m["percent"], m["name"]), best.get(key, (0, "")))
    if limit == FIRST and (won := often([(n, 1) for i, n in best.values() if i >= 100], 1, 2)):   # one exact specimen doesn't outvote several near ones
        return won
    return often([(n, 1) for _, n in best.values()], SHARE, least)


def without_odd_ones(near):
    """The matches without a lone specimen whose genus none of the other references this close has: it probably holds the DNA of another fungus, such as a mold on it."""
    first = [m for m in near if m["percent"] >= FIRST]
    others, specimens = {m["genus"] for m in first if m["named"] and m["source"] in DATABASES}, defaultdict(set)
    for m in first:
        specimens[m["genus"]] |= set(m.get("specimens", ()))
    odd = {genus for genus, those in specimens.items() if others and genus not in others and len(those) == 1}
    return [m for m in near if not (m.get("specimens") and m["genus"] in odd)]


def fungus(matches):
    """What the steps above say of a fungus: (species, why), or ("", why) when they leave it open on purpose, or None when nothing is close."""
    near = without_odd_ones([dict(m, percent=p) for m in matches if m.get("whole", True) and (p := round(m["identity"], 2)) >= SPECIES])
    voters = [m for m in near if m.get("specimens")]
    for limit in (FIRST, SPECIES):
        won = votes(voters, limit)
        if won and is_species(won[0]):
            own = max(m["percent"] for m in voters if same(m["name"]) == same(won[0]))
            closer = (m for m in near if m["percent"] > own and m["named"] and same(m["name"]) != same(won[0]))
            if limit == FIRST or not any(m.get("specimens") or m["mark"] == "type" or not MYCOMAP_FIRST for m in closer):
                return won[0], f"the only validated MycoMap specimen at {limit}% or more is this species" if won[1:] == (1, 1) else \
                    f"{won[1]} of {won[2]} validated MycoMap specimens that vote at {limit}% or more agree"
        if won and limit == FIRST:
            break                                       # they agree on a genus
    there = [m for m in voters if m["percent"] >= FIRST]
    if MYCOMAP_FIRST and (theirs := {same(m["name"]) for m in there if m["named"]}):
        if len(theirs) > 1:
            return "", f"validated MycoMap specimens of {len(theirs)} species are this close"
        if len({specimen for m in there if m["named"] for specimen in m["specimens"]}) >= LEAST[FIRST]:
            return next(m["name"] for m in there if m["named"]), f"every validated MycoMap specimen with a species name at {FIRST}% or more agrees"
    genus = most([m["genus"] for m in there for _ in m["specimens"]])
    for limit in (FIRST, SPECIES):
        named = [m for m in near if m["named"] and m["percent"] >= limit and not (MYCOMAP_FIRST and m.get("specimens"))]
        if MYCOMAP_FIRST and there and any(m["genus"] != genus for m in named if m["source"] in DATABASES):
            return "", "GenBank and UNITE name another genus than MycoMap's validated specimens"
        if won := often([(m["name"], m.get("records", 1)) for m in named], DATABASES_SHARE):
            if most(group_of(m) for m in named if same(m["name"]) == same(won[0])) == "fungus":
                if MYCOMAP_FIRST and there and won[0].split()[0] != genus:
                    return "", "GenBank and UNITE name another genus than MycoMap's validated specimens"
                if MYCOMAP_FIRST and any(m["named"] and m["percent"] >= limit and same(m["name"]) != same(won[0]) for m in voters):
                    return "", "GenBank and UNITE name another species than the closest validated MycoMap specimen"
                return won[0], f"{won[1]} of {won[2]} {RECORDS} at {limit}% or more agree" + (ORDINARY if on_one_record(won, named) else "")
    return None


def on_one_record(won, named):
    """Whether the only named record this close is an ordinary one of GenBank: nobody but its submitter has looked at its name."""
    return won[1:] == (1, 1) and all(m["source"] == SOURCES["N"] and m["mark"] != "type" for m in named)


def other_organism(matches, group):
    """The species of a plant, animal or alga, or of something that may be one: (species, why, whether it rests on one sequence), or None."""
    near = [dict(m, percent=p) for m in matches if m["named"] and m.get("whole", True) and (p := round(m["identity"], 2)) >= SPECIES]
    for limit in (FIRST, SPECIES):
        named = [m for m in near if m["percent"] >= limit]
        if won := often([(m["name"], m.get("records", 1)) for m in named], DATABASES_SHARE):
            those = [m for m in named if same(m["name"]) == same(won[0])]
            kind = most(group_of(m) for m in those)
            if kind == "fungus" or group not in (kind, "unclear"):
                return None
            return won[0], f"{won[1]} of {won[2]} {RECORDS} at {limit}% or more agree" + (ORDINARY if on_one_record(won, named) else ""), len({m["bases"] for m in those}) == 1
    return None


MARKS = {"one_sequence": re.compile(rf"^1 of 1 {RECORDS}|{ONE}$"), "one_record": re.compile(ORDINARY)}


def marks(why):
    """What a report says beside a species that rests on little: {"one_sequence": True} where one record of GenBank or UNITE alone gave it, or where all the records of
    a plant have one sequence, and {"one_record": True} too where that one record is an ordinary one of GenBank."""
    return {mark: True for mark, says in MARKS.items() if says.search(why or "")}


def as_close(name, matches, every=False):
    """The other species that ITS can't tell this one from: those with a reference as close as its own closest, or closer. The closest first.
    Specimens, types and UNITE count, and `every` source where the records gave the name."""
    those = [m for m in matches if (m.get("specimens") or m["named"] and (every or m["source"] in DATABASES)) and counts(m) and m.get("whole", True)]
    near = without_odd_ones([dict(m, percent=p) for m in those if (p := round(m["identity"], 2)) >= SPECIES])
    near = [m for m in near if m["named"]]          # specimens named to genus only do count above, where a lone one is passed over
    own = max((m["percent"] for m in near if same(m["name"]) == same(name)), default=None)
    if own is None:
        return []
    others = {}
    for m in sorted(near, key=lambda m: (-m["percent"], m["name"])):
        if m["percent"] >= own and same(m["name"]) != same(name):
            others.setdefault(same(m["name"]), m["name"])
    return list(others.values())


def name(matches):
    """(name, level, group, why) from the matches of one sequence. A plant's name that rests on one sequence says so at the end of why (ONE)."""
    if not matches:
        return "", "", "unclear", f"no reference {GROUP}% or more alike"
    seen, environmental = [m for m in matches if counts(m)], [m for m in matches if m["source"] == SOURCES["E"]]
    if not seen:
        return ("", "", "unclear", "only environmental records are close") if environmental else ("", "", "fungus", "only MycoMap specimens that are not validated are close")
    best = seen[0]["identity"]
    closest = [m for m in seen if round(m["identity"], 2) >= round(best, 2)]
    group = most(group_of(m) for m in closest) or "unclear"
    if environmental and environmental[0]["identity"] > best + MUCH and any(group_of(m) != group for m in environmental if m["identity"] >= environmental[0]["identity"] - 1e-9):
        group = "unclear"
    why = ""
    if group in ("fungus", "unclear"):
        found = fungus(seen)
        if found and found[0]:
            return found[0], "species", "fungus", found[1]
        why = found[1] if found else ""
        # Where validated specimens are this close, they alone say the genus or family.
        if there := [m for m in without_odd_ones([dict(m, percent=round(m["identity"], 2)) for m in seen]) if m.get("specimens") and m["percent"] >= FIRST]:
            closest, group = there, most(group_of(m) for m in there) or group
    if not why and group != "fungus" and (found := other_organism(seen, group)):
        return found[0], "species", group, found[1] + (ONE if found[2] and group == "plant" else "")
    elif len(species := {same(m["name"]) for m in seen if m["named"] and round(m["identity"], 2) >= SPECIES}) > 1:
        why = f"{len(species)} species are this close"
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
            out[key]["records"] += m.get("records", 1)
        else:
            out[key] = dict(m, records=m.get("records", 1))
    return sorted(out.values(), key=lambda m: (-round(m["identity"], 3), -m["records"], m["name"]))


def table(called):
    """The file that report.py reads. called: {(region, sequence): matches}"""
    import pandas as pd  # the site's server names sequences without it
    out = []
    for (region, sequence), matches in called.items():
        lines = summary(matches)
        shown = [{k: m[k] for k in ("name", "record", "records", "identity", "differences", "compared", "source", "mark")} for m in lines[:LINES]]
        called_ = name(matches)
        alike = as_close(called_[0], matches, every=RECORDS in called_[3]) if called_[1] == "species" else []
        out.append((region, sequence, *called_, json.dumps(shown), len(lines), json.dumps(alike)))
    return pd.DataFrame(out, columns="region sequence name level group_ why matches close alike".split())


def look_up(references, sequences, region):
    """Names many sequences, a part at a time: the matches of one take far more memory than its name. The result is that of `table`."""
    import pandas as pd
    parts, found = [], 0
    for a in range(0, len(sequences), PART):
        part = sequences[a:a + PART]
        matches = references.matches({str(i): s for i, s in enumerate(part)}, region)
        parts.append(table({(region, s): matches.get(str(i), []) for i, s in enumerate(part)}))
        found += len(matches)
    print(f"{region}: {len(sequences)} sequences, {found} with a reference", flush=True)
    return pd.concat(parts) if parts else table({})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("sequences", "references", "near", "out"):
        p.add_argument(x)
    a = p.parse_args()
    import pandas as pd
    references, con = References(a.references, a.near), duckdb.connect()
    con.register("t", pd.concat([look_up(references, [s for s, in con.execute(f"select distinct sequence from '{a.sequences}' where region = '{region}' order by 1").fetchall()], region)
                                 for region in ("ITS1", "ITS2")]))
    con.execute(f"copy (select * from t) to '{a.out}' (format parquet)")


if __name__ == "__main__":
    main()
