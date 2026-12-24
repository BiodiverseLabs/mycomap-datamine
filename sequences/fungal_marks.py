"""Marks the 18S and 28S sequences that are fungal, by their nearest named references.

    python fungal_marks.py references --fasta 'fa/*.fa' --names names.tsv --windows windows-2026-12-23b.tsv --out references.tsv
    python fungal_marks.py test       --references references.tsv --out test.csv
    python fungal_marks.py mark       --references references.tsv --sequences 'sequences/*.parquet' --out marks/

ITS reads need none of this: their primers are made for fungi. The primers for 18S and 28S also copy animals, plants and protists.

Each sequence is compared with the same window of the named fungi, and apart from them with that of every other eukaryote. It is
"fungal" when the nearest fungus is at least MARGIN points of identity nearer than anything else, "not fungal" when it is the other
way round, and "unclear" when neither is, or when nothing named is at least LEAST per cent identical. A mark is a prediction. It never
changes a count: the site keeps every sequence and says which mark it has.

--fasta     references from ENA (https://www.ebi.ac.uk/ena/browser/api/fasta)
--names     accession, kind (F fungi, N other eukaryotes), species and lineage as tax IDs from the root, separated by semicolons. No header
--sequences the sequences/ files of site/edition/public.py. The mark files have the same names, and key, mark (1 fungal, 2 unclear, 3 not
            fungal), fungus and other: the two identities, 0 when nothing was close enough to compare. Only sequences cut at both ends are marked

Needs vsearch.
"""
import argparse
import collections
import csv
import glob
import itertools
import os
import random
import re
import subprocess
import sys
import zlib
from multiprocessing import Pool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import windows  # noqa: E402
from common import reverse_complement  # noqa: E402

MARGIN = 2
LEAST = 80
SUSPECT = 95
# Few references but gut fungi have the ends of this window, so its sequences are compared with the whole of the one around it too.
INSIDE = {"28S_AGF": "28S_D2"}
FUNGAL, UNCLEAR, NOT_FUNGAL = 1, 2, 3
SEARCH = ["--id", "0.6", "--iddef", "2", "--strand", "plus", "--qmask", "none", "--dbmask", "none", "--minseqlength", "30", "--quiet"]
NEAREST = ["--maxaccepts", "4", "--maxrejects", "48", "--top_hits_only", "--maxhits", "1", "--userfields", "query+id"]
csv.field_size_limit(10**9)


def cut(args):
    path, flanks = args
    found = []
    with open(path, errors="replace") as f:
        entries = f.read().split(">")[1:]
    for entry in entries:
        head, _, bases = entry.partition("\n")
        if "|" not in head:
            continue  # an error page in place of a sequence
        s = re.sub("[^ACGT]", "N", bases.replace("\n", "").upper().replace("U", "T"))
        p = windows.place(s, flanks)
        if p.status != "placed":
            continue
        s = reverse_complement(s) if p.reversed else s
        found += [(head.split("|")[1], w, s[a:b]) for w, a, b, left, right in windows.regions(s, p.cuts)
                  if left == right == "closed" and "N" not in s[a:b]]
    return found


def references(a):
    flanks = windows.load(a.windows)
    with open(a.names, newline="") as f:
        names = {r[0]: r[1:] for r in csv.reader(f, delimiter="\t")}
    with Pool() as pool:
        rows = [(accession, window, *names[accession], s) for found in pool.imap(cut, ((p, flanks) for p in sorted(glob.glob(a.fasta))))
                for accession, window, s in found if accession in names]
    wrong = misfiled(rows, a.out + ".work", a.threads)
    with open(a.out, "w") as f:
        f.writelines("\t".join(r) + "\n" for r in rows if r[0] not in wrong)
    with open(a.out + ".misfiled", "w") as f:
        f.writelines(f"{x}\t{names[x][1]}\t{names[x][0]}\n" for x in sorted(wrong))
    print(sum(r[0] not in wrong for r in rows), "reference windows;", len(wrong), "references left out as misfiled")


def misfiled(rows, work, threads):
    """Accessions filed under the wrong organism, such as a fungus read from a shrimp and filed as the shrimp.

    Those are as near as SUSPECT per cent to the other kind, and nearer to it than to every other genus of the group they are filed under."""
    wrong = set()
    side = lambda r: tuple(r[4].split(";")[:5])
    for region in sorted({r[1] for r in rows}):
        for kind in "FN":
            here = [r for r in rows if r[1] == region and r[2] == kind]
            write(f"{work}.q", [r[5] for r in here])
            near = nearest(f"{work}.q", [r[5] for r in rows if r[1] == region and r[2] != kind], work, threads)
            suspects = [(here[i], x) for i, x in near.items() if x >= SUSPECT]
            for group_ in {side(r) for r, _ in suspects}:
                asked, kin = [(r, x) for r, x in suspects if side(r) == group_], [r for r in here if side(r) == group_]
                write(f"{work}.q", [r[5] for r, _ in asked])
                write(f"{work}.db", [r[5] for r in kin])
                subprocess.run(["vsearch", "--usearch_global", f"{work}.q", "--db", f"{work}.db", "--userout", f"{work}.hits", "--threads", str(threads),
                                *SEARCH, "--maxaccepts", "300", "--maxrejects", "300", "--userfields", "query+target+id"], check=True)
                best = collections.Counter()
                with open(f"{work}.hits") as f:
                    for q, t, i in (line.split("\t") for line in f):
                        if kin[int(t)][3].split()[0] != asked[int(q)][0][3].split()[0]:
                            best[int(q)] = max(best[int(q)], float(i))
                wrong |= {r[0] for i, (r, x) in enumerate(asked) if best[i] < x}
    for x in glob.glob(glob.escape(work) + "*"):
        os.remove(x)
    return wrong


def load(path):
    """{region: [(kind, species, lineage, sequence)]}"""
    held = collections.defaultdict(list)
    with open(path) as f:
        for line in f:
            _, region, kind, species, lineage, s = line.rstrip("\n").split("\t")
            held[region].append((kind, species, lineage, s))
    for inner, outer in INSIDE.items():
        held[inner] += held[outer]
    return held


def write(path, sequences):
    with open(path, "w") as f:
        f.writelines(f">{i}\n{s}\n" for i, s in enumerate(sequences))


def nearest(query, held, work, threads):
    """{number of the query: identity of its nearest reference}, for the references in a list."""
    write(f"{work}.db", sorted(set(held)))
    subprocess.run(["vsearch", "--usearch_global", query, "--db", f"{work}.db", "--userout", f"{work}.hits", "--threads", str(threads), *SEARCH, *NEAREST], check=True)
    with open(f"{work}.hits") as f:
        return {int(q): float(i) for q, i in (line.split("\t") for line in f)}


def decide(fungus, other):
    if max(fungus, other) < LEAST:
        return UNCLEAR
    return FUNGAL if fungus - other >= MARGIN else NOT_FUNGAL if other - fungus >= MARGIN else UNCLEAR


def group(lineage, species, level):
    """What is hidden together in a test: a genus, or everything that shares all but the last four steps of its lineage (about an order)."""
    path = [x for x in lineage.split(";") if x]
    return species.split()[0] if level == "genus" else ";".join(path[:max(6, len(path) - 4)])


def test(a):
    """Hides a fifth of the genera at a time, and then of the wider groups, and marks what was hidden with the rest. Every genus counts once."""
    held, work = load(a.references), a.out + ".work"
    with open(a.out, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow("region hidden kind species fungus other mark".split())
        for region in a.regions or held:
            for level in ("genus", "wider group"):
                for fold in range(5):
                    away = lambda r: zlib.crc32(group(r[2], r[1], level).encode()) % 5 == fold
                    hidden, seen = [], set()
                    pool = [r for r in held[region] if away(r)]
                    random.Random(1).shuffle(pool)
                    for r in pool:
                        genus = r[1].split()[0]
                        if genus not in seen:
                            seen.add(genus)
                            hidden.append(r)
                    # The same bases under two names count for the rest too, as they would in use.
                    rest = [r for r in held[region] if not away(r)]
                    write(f"{work}.q", [r[3] for r in hidden])
                    f_, n_ = (nearest(f"{work}.q", [r[3] for r in rest if r[0] == k], f"{work}.{k}", a.threads) for k in "FN")
                    for i, r in enumerate(hidden):
                        x, y = f_.get(i, 0), n_.get(i, 0)
                        out.writerow((region, level, r[0], r[1], x, y, decide(x, y)))
    for x in glob.glob(glob.escape(work) + "*"):
        os.remove(x)


def mark(a):
    import duckdb
    os.makedirs(a.out, exist_ok=True)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "edition"))
    from regions import NUMBERS
    NAMES = {number: name for name, number in NUMBERS.items()}
    held = load(a.references)
    for path in sorted(glob.glob(a.sequences)):
        target = os.path.join(a.out, os.path.basename(path))
        if os.path.exists(target):
            continue
        con, work = duckdb.connect(), target + ".work"
        rows = con.execute("select key, region, sequence from read_parquet(?) where open_ends = 0 order by region, key", [path]).fetchall()
        with open(f"{work}.tsv", "w") as f:
            for number, some in itertools.groupby(rows, lambda r: r[1]):
                region, some = NAMES[number], list(some)
                if region not in held:
                    continue  # ITS
                write(f"{work}.q", [r[2] for r in some])
                x, y = (nearest(f"{work}.q", [r[3] for r in held[region] if r[0] == k], f"{work}.{k}", a.threads) for k in "FN")
                f.writelines(f"{key}\t{decide(x.get(i, 0), y.get(i, 0))}\t{x.get(i, 0)}\t{y.get(i, 0)}\n" for i, (key, *_) in enumerate(some))
        con.execute(f"""copy (select * from read_csv('{work}.tsv', auto_detect = false, header = false, delim = '\t', quote = '',
            columns = {{'key': 'bigint', 'mark': 'tinyint', 'fungus': 'float', 'other': 'float'}})) to '{target}.part' (format parquet, compression zstd)""")
        os.replace(f"{target}.part", target)
        for x in glob.glob(glob.escape(work) + "*"):
            os.remove(x)
        print(os.path.basename(path), len(rows), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("step", choices=("references", "test", "mark"))
    for x in ("fasta", "names", "windows", "references", "sequences"):
        p.add_argument(f"--{x}")
    p.add_argument("--out", required=True)
    p.add_argument("--regions", nargs="*")
    p.add_argument("--threads", type=int, default=os.cpu_count())
    a = p.parse_args()
    {"references": references, "test": test, "mark": mark}[a.step](a)
