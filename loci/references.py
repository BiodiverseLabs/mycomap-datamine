"""Download named reference sequences for each locus from ENA, for open_reads.py to compare reads with.

    python references.py loci.fa

Up to 3 sequences of a genus and 1,500 of a locus, for fungi and, where primers also catch them, for other organisms.
Names come from the submitters, so a few are wrong; open_reads.py looks at the majority of a run's reads.
"""
import csv
import io
import random
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

FUNGI, OTHER = "tax_tree(4751)", "tax_tree(2759) AND NOT tax_tree(4751)"
SEARCH = "https://www.ebi.ac.uk/ena/portal/api/search"
FASTA = "https://www.ebi.ac.uk/ena/browser/api/fasta/"
# (locus, fungi or other): taxon, words that must all be in the title (one list per search), shortest, longest
WANTED = {
    ("SSU", "fungi"): (FUNGI, ["18S"], 1200, 2600), ("SSU", "other"): (OTHER, ["18S"], 1200, 2600),
    ("LSU", "fungi"): (FUNGI, ["28S", "large subunit ribosomal"], 600, 4500), ("LSU", "other"): (OTHER, ["28S", "26S"], 600, 4500),
    ("16S", "other"): ("tax_tree(2)", ["16S"], 1300, 1600),
    ("ITS", "fungi"): (FUNGI, ["internal transcribed spacer 2"], 350, 750), ("ITS", "other"): (OTHER, ["internal transcribed spacer 2"], 300, 800),
    ("IGS", "fungi"): (FUNGI, ["intergenic spacer"], 300, 5000),
    ("mtSSU", "fungi"): (FUNGI, ["small subunit ribosomal RNA mitochondrial", "12S mitochondrial"], 300, 3000),
    ("mtLSU", "fungi"): (FUNGI, ["large subunit ribosomal RNA mitochondrial"], 200, 4000),
    ("COX1", "fungi"): (FUNGI, ["cytochrome oxidase subunit I"], 300, 4000), ("COX1", "other"): (OTHER, ["cytochrome oxidase subunit I"], 500, 1700),
    ("CYTB", "fungi"): (FUNGI, ["cytb", "cytochrome cob"], 250, 5000), ("CYTB", "other"): (OTHER, ["cytb"], 400, 1400),
    ("ATP6", "fungi"): (FUNGI, ["ATP6", "ATP synthase subunit 6"], 250, 2500),
    ("TEF1", "fungi"): (FUNGI, ["elongation factor 1 alpha", "tef1"], 300, 3000), ("TEF1", "other"): (OTHER, ["elongation factor 1 alpha"], 300, 3000),
    ("RPB1", "fungi"): (FUNGI, ["RPB1", "RNA polymerase II largest subunit"], 300, 4000), ("RPB2", "fungi"): (FUNGI, ["RPB2"], 300, 4000),
    ("Beta-tubulin", "fungi"): (FUNGI, ["beta tubulin"], 250, 3000), ("Beta-tubulin", "other"): (OTHER, ["beta tubulin"], 250, 3000),
    ("Calmodulin", "fungi"): (FUNGI, ["calmodulin"], 250, 2500), ("Actin", "fungi"): (FUNGI, ["actin gene"], 200, 2500),
    ("GAPDH", "fungi"): (FUNGI, ["glyceraldehyde 3 phosphate dehydrogenase"], 200, 2500),
    ("Chitin synthase", "fungi"): (FUNGI, ["chitin synthase"], 200, 3000), ("Histone H3", "fungi"): (FUNGI, ["histone H3", "histone 3"], 200, 2000),
    ("MCM7", "fungi"): (FUNGI, ["MCM7"], 300, 3000), ("TSR1", "fungi"): (FUNGI, ["TSR1"], 300, 3000),
    ("Mating type", "fungi"): (FUNGI, ["mating type"], 300, 4000), ("CYP51 / ERG11", "fungi"): (FUNGI, ["cyp51", "ERG11"], 300, 4000),
    ("SDH", "fungi"): (FUNGI, ["succinate dehydrogenase"], 300, 4000), ("FKS", "fungi"): (FUNGI, ["FKS1"], 300, 2600),
    ("Trichothecene genes", "fungi"): (FUNGI, ["trichothecene", "TRI5", "Tri12"], 300, 4000),
    ("Laccase, cellulase, peroxidase", "fungi"): (FUNGI, ["laccase", "cellobiohydrolase", "manganese peroxidase"], 200, 4000),
}


def curl(*args, check=True):
    return subprocess.run(["curl", "-sSf", "--http1.1", "--retry", "5", "--retry-all-errors", "-m", "170", *args], capture_output=True, text=True, errors="replace", check=check).stdout


def fetch(item):
    (locus, kind), (taxon, titles, low, high) = item
    rows = []
    for t in titles:  # ENA matches one word per wildcard
        words = " AND ".join(f'description="*{w}*"' for w in t.split())
        rows += csv.DictReader(io.StringIO(curl(SEARCH, "-d", "result=sequence", "-d", "format=tsv", "-d", "limit=40000", "-d",
            "fields=accession,scientific_name", "--data-urlencode", f"query={taxon} AND {words} AND base_count>={low} AND base_count<={high}")),
            delimiter="\t", quoting=csv.QUOTE_NONE)
    random.Random(1).shuffle(rows)
    genus, keep = {}, []
    for r in rows:
        g = (r["scientific_name"] or "").split(" ")[0]
        genus[g] = genus.get(g, 0) + 1
        if genus[g] <= 3 and len(keep) < 1500:
            keep.append(r["accession"])
    out = {}
    for i in range(0, len(keep), 100):  # ENA cuts some answers short; what came is enough, and a retry may repeat it
        for b in curl(FASTA + ",".join(keep[i:i + 100]), check=False).split("\n>"):
            head, _, seq = b.lstrip(">").partition("\n")
            seq = re.sub("[^ACGTN]", "N", seq.replace("\n", "").upper())
            if head.startswith("ENA|") and len(seq) >= 150:
                name = head.split("|")[1]
                out[name] = f">{name};tax=d:{locus.replace(' ', '_').replace(',', '')},p:{kind};\n{seq}\n"
    print(f"{locus} ({kind}): {len(out)}", flush=True)
    return list(out.values())


if __name__ == "__main__":
    with ThreadPoolExecutor(3) as pool:
        found = list(pool.map(fetch, WANTED.items()))
    with open(sys.argv[1], "w") as f:
        f.writelines(x for part in found for x in part)
