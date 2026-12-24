"""Predict the genus and lifestyle of each sequence from the closest named records.

  python lifestyles.py reference REF ITS1 --unite DIR --vouchers DIR --leave-out FILE
  python lifestyles.py check REF ITS1 --fungaltraits FILE --funguild FILE           # how often the rule is right
  python lifestyles.py predict WORK REF ITS1 --fungaltraits FILE --funguild FILE    # the same for ITS2

--unite      unite2024ITS1.fasta and unite2024ITS1.classification, and the same for ITS2, from https://zenodo.org/records/13336328
--vouchers   voucher_sequences.parquet and type_sequences.parquet, as for the edition (../site/edition/build.py)
--leave-out  voucher records to leave out, one ID a line, as for the edition
--fungaltraits, --funguild   see README.md

`reference` writes REF/ITS1.fa and ITS1.tsv: up to three of the commonest sequences of each species, with how many records have them, and
REF/ITS1_check.fa and ITS1_check.tsv: vouchers and types that `check` asks about while their own species, or their whole genus, is hidden.
ITS1_specimens.fa, the vouchers and types alone, is for nonfungi.py.
`predict` writes WORK/ITS1/lifestyles.parquet for the sequences found by 5 or more studies. The rule is in traits.py. Needs vsearch.
"""
import argparse
import os
import random
import re
import subprocess
from collections import Counter, defaultdict

import duckdb
import pandas as pd

from classes import REGIONS
from links import LEAST
from traits import AGREE, Traits, broad, predict, vote

LEAST_BASES, MOST_BASES = 80, 600
CHECKED = {"voucher": 4000, "type": 6000}
SEARCH = "--id 0.8 --iddef 2 --query_cov 0.8 --target_cov 0.6 --maxaccepts 60 --maxrejects 200 --strand plus --userfields query+target+id --quiet"
# Where ITS1 and ITS2 lie in a full record, from the ends of the genes beside them.
SPOTS = {"ITS1": ("ssu_end", "start_58S"), "ITS2": ("end_58S", "lsu_start")}


def fasta(path):
    name, bases = None, []
    with open(path) as f:
        for line in f:
            if line[0] == ">":
                if name:
                    yield name, "".join(bases)
                name, bases = line[1:].split()[0], []
            else:
                bases.append(line.strip().upper())
    if name:
        yield name, "".join(bases)


def plain(s):
    return LEAST_BASES <= len(s) <= MOST_BASES and not re.search("[^ACGT]", s)


def binomial(name):
    return " ".join(name.replace("'", "").split()[:2])


def unite(folder, region):
    """(genus, species, sequence) of UNITE's fungi with a genus. Where the species has no name, its species hypothesis stands in."""
    names = {}
    with open(f"{folder}/unite2024{region}.classification") as f:
        for line in f:
            key, kingdom, _, _, _, _, genus, species, hypothesis = line.rstrip("\n").split("\t")[:9]
            if kingdom != "Fungi" or not genus or re.search("Incertae|unidentified|_gen_", genus):
                continue
            named = " " in species and "unidentified" not in species and not re.search(r"\bsp\.?$|\bsp\. ", species)
            names[key] = genus, species if named else f"{genus}|{hypothesis}"
    for key, sequence in fasta(f"{folder}/unite2024{region}.fasta"):
        if key in names and plain(sequence):
            yield *names[key], sequence


def specimens(folder, leave_out, region):
    """(what, genus, species, sequence, whether the species is named) of MycoMap's validated vouchers and of GenBank's types."""
    start, end = SPOTS[region]
    piece = f"sequence[{start} + 1:{end}], {region.lower()} = 'full' and ({end} - {start}) between {LEAST_BASES} and {MOST_BASES}"
    con = duckdb.connect()
    with open(leave_out) as f:
        bad = set(f.read().split())
    for key, genus, name, sequence, whole in con.execute(f"""select mm_id::varchar, genus, name, {piece} from read_parquet('{folder}/voucher_sequences.parquet')
            where pilot_core and validation = 'verified' and genus <> ''""").fetchall():
        if whole and key not in bad and plain(sequence):
            named = " " in name and "sp." not in name
            yield "voucher", genus, binomial(name) if named else f"{genus}|{name}", sequence, named
    for organism, sequence, whole in con.execute(f"select organism, {piece} from read_parquet('{folder}/type_sequences.parquet') where specimen_type_decision = 'Yes'").fetchall():
        organism = re.sub(r"[\[\]]", "", organism)
        if whole and " " in organism and plain(sequence):
            yield "type", organism.split()[0], binomial(organism), sequence, True


def reference(ref, region, unite_folder, vouchers, leave_out):
    os.makedirs(ref, exist_ok=True)
    species, named = defaultdict(Counter), defaultdict(list)
    for genus, name, sequence in unite(unite_folder, region):
        species[genus, name][sequence] += 1
    sure = list(specimens(vouchers, leave_out, region))
    for what, genus, name, sequence, has_name in sure:
        species[genus, name][sequence] += 1
        if has_name:
            named[what, name].append((genus, sequence))
    with open(f"{ref}/{region}.fa", "w") as fa, open(f"{ref}/{region}.tsv", "w") as names:
        n = 0
        for (genus, name), sequences in species.items():
            for sequence, records in sequences.most_common(3):
                fa.write(f">r{n}\n{sequence}\n")
                names.write(f"r{n}\t{genus}\t{name}\t{records}\n")
                n += 1
    # Sequences of specimens and types only, which are surely fungi. UNITE holds some plant DNA under fungal names (nonfungi.py).
    with open(f"{ref}/{region}_specimens.fa", "w") as f:
        f.writelines(f">s{n}\n{s}\n" for n, s in enumerate(dict.fromkeys(s for *_, s, _ in sure)))
    rng = random.Random(1)
    with open(f"{ref}/{region}_check.fa", "w") as fa, open(f"{ref}/{region}_check.tsv", "w") as names:
        for what, most in CHECKED.items():
            keys = [k for k in named if k[0] == what]
            for i, key in enumerate(rng.sample(keys, min(most, len(keys)))):
                genus, sequence = rng.choice(named[key])
                fa.write(f">{what}{i}\n{sequence}\n")
                names.write(f"{what}{i}\t{genus}\t{key[1]}\n")
    print(region, "species", len(species), "sequences", n)


def search(queries, ref, region, threads):
    """{query: [(identity, genus, species, records)]}"""
    out = f"{queries}.hits"
    subprocess.run(["vsearch", "--usearch_global", queries, "--db", f"{ref}/{region}.fa", *SEARCH.split(), "--threads", str(threads), "--userout", out], check=True)
    names, hits = {}, defaultdict(list)
    with open(f"{ref}/{region}.tsv") as f:
        for line in f:
            key, genus, species, records = line.rstrip("\n").split("\t")
            names[key] = genus, species, int(records)
    with open(out) as f:
        for line in f:
            query, target, identity = line.split("\t")
            hits[query].append((float(identity), *names[target]))
    os.remove(out)
    return hits


def check(ref, region, traits, threads):
    hits = search(f"{ref}/{region}_check.fa", ref, region, threads)
    with open(f"{ref}/{region}_check.tsv") as f:
        names = {key: name for key, *name in (line.rstrip("\n").split("\t") for line in f)}
    for hidden in ("species", "genus"):
        count = Counter()
        for query, found in hits.items():
            genus, species = names[query]
            truth = broad(traits.primary(genus))
            left = [h for h in found if h[2] != species and (hidden == "species" or h[1] != genus)]
            if not truth or not left:
                continue
            best, _, _, lifestyle, share = vote(left, traits)
            count["asked"] += 1
            if lifestyle and share >= AGREE:
                count["called"] += 1
                count["right"] += lifestyle == truth
        print(f"{region}, {hidden} hidden: {count['asked']} asked, {count['called']} given a lifestyle, {count['right'] / max(count['called'], 1):.1%} of them right")


def predict_all(work, ref, region, traits, threads):
    folder = f"{work}/{region}"
    con = duckdb.connect()
    queries = f"{folder}/queries.fa"
    keys = []
    with open(queries, "w") as f:
        for k, sequence in con.execute(f"select k, sequence from read_parquet('{folder}/sequences.parquet') where study_groups >= {LEAST} order by k").fetchall():
            keys.append(k)
            f.write(f">{k}\n{sequence}\n")
    hits = search(queries, ref, region, threads)
    os.remove(queries)
    said = pd.DataFrame([{"k": k, **predict(hits.get(str(k)), traits)} for k in keys])  # noqa: F841
    con.execute(f"copy said to '{folder}/lifestyles.parquet' (format parquet, compression zstd)")
    print(region, "sequences", len(said), "with a genus", int((said.genus != "").sum()), "with a lifestyle", int((said.lifestyle != "").sum()))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=("reference", "check", "predict"))
    p.add_argument("folders", nargs="+", metavar="FOLDER", help="REF, or WORK and REF")
    p.add_argument("region", choices=REGIONS)
    for name in ("unite", "vouchers", "leave-out", "fungaltraits", "funguild"):
        p.add_argument(f"--{name}")
    p.add_argument("--threads", type=int, default=os.cpu_count())
    a = p.parse_args()
    if len(a.folders) != (2 if a.step == "predict" else 1):
        p.error("wrong number of folders")
    needed = ("unite", "vouchers", "leave_out") if a.step == "reference" else ("fungaltraits", "funguild")
    if missing := [n for n in needed if not getattr(a, n)]:
        p.error(f"{a.step} needs --{missing[0].replace('_', '-')}")
    if a.step == "reference":
        return reference(a.folders[0], a.region, a.unite, a.vouchers, a.leave_out)
    traits = Traits(a.fungaltraits, a.funguild)
    if a.step == "check":
        check(a.folders[0], a.region, traits, a.threads)
    else:
        predict_all(*a.folders, a.region, traits, a.threads)


if __name__ == "__main__":
    main()
