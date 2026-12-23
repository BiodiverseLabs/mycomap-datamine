"""Open real reads from chosen runs and call the marker from conserved rDNA motifs.

    python screen.py runs.csv calls.csv --fastq-dump PATH [--jobs 8]

runs.csv needs a `run` column. The first reads of each run are read straight from NCBI's
public bucket (anonymous, no restore), without downloading the file. Finished runs are
kept in calls.csv, so an interrupted screen resumes where it stopped.
"""
import argparse
import csv
import re
import subprocess
import tempfile
from functools import partial
from multiprocessing import Pool
from pathlib import Path

URL = "https://sra-pub-run-odp.s3.amazonaws.com/sra/{0}/{0}"
COMP = str.maketrans("ACGT", "TGCA")


def both(*motifs):
    """The motifs and their reverse complements, as plain strings: far faster than a regex here."""
    return sorted({m for x in motifs for m in (x, x.translate(COMP)[::-1])})


def has(motifs, read):
    return any(m in read for m in motifs)


# 5.8S and LSU motifs in the spelling carried by most fungi; plants and animals differ.
FUNGAL = both("AACAACGGATC", "GCACATTGCG", "GACCTCAAATCAGG", "GACCTCGGATCAGG")
SSU_END = both("AAGTCGTAACAAGG", "GGAAGTAAAAGTCG", "AGGTGAACCTGC", "GGATCATTA")
S58_START = both("AACAACGGATC", "CTCTCGGCAACGG", "GAACGCAGC", "GAACGCAAG")
S58_END = both("CGAATCTTTG", "GCACATTGCG", "GCACATTGTG")
LSU_START = both("GACCTCAAATCAGG", "GACCTCGGATCAGG", "GACCTCAGATCAGG", "GCATATCAATAAG", "TGACCTCA", "TGACCTCG")
ANY_ITS = both("GGATCATTA", "GAACGCAGC", "GAACGCAAG", "CGAATCTTTG", "CTCTCGGCAACGG", "AGGTGAACCTGC")
BACT = both("GCCGCGGTAA", "GGATTAGATACC", "CCTACGGG", "AAACTCAAA", "GGAGGCAGCAG", "TGTAGCGGTG")
V4_START = re.compile("^.{0,30}TAC[GA][TGA]AG[GA][GT][GT]")
FIELDS = ["run", "status", "spots", "fungal", "any_its", "bacterial", "its1", "its2", "median_len", "call", "region"]


def call_reads(spots):
    """spots: list of lists of read strings (mates together)."""
    n = len(spots)
    joined = ["N".join(s) for s in spots]

    def share(motifs):
        return sum(has(motifs, s) for s in joined) / n

    fungal, any_its = share(FUNGAL), share(ANY_ITS)
    bact = sum(bool(has(BACT, s) or any(V4_START.search(r) for r in sp)) for s, sp in zip(joined, spots)) / n
    its1 = sum(has(SSU_END, s) and has(S58_START, s) for s in joined) / n
    its2 = sum(has(S58_END, s) and has(LSU_START, s) for s in joined) / n
    if fungal >= .2:
        call = "fungal ITS"
    elif fungal >= .03:
        call = "some fungal ITS"
    elif any_its >= .3 and bact < .3:
        call = "ITS, not clearly fungal"
    elif bact >= .2:
        call = "16S-like"
    else:
        call = "unclear"
    region = ""
    if "ITS" in call:
        region = "ITS1-5.8S-ITS2" if min(its1, its2) >= .1 else "ITS1" if its1 >= .1 and its1 > its2 else "ITS2" if its2 >= .1 else ""
    lens = sorted(sum(map(len, s)) for s in spots)
    return dict(spots=n, fungal=round(fungal, 3), any_its=round(any_its, 3), bacterial=round(bact, 3),
                its1=round(its1, 3), its2=round(its2, 3), median_len=lens[n // 2], call=call, region=region)


def dump(tool, source, max_spots, timeout):
    """Reads of the first spots, mates together. `source` is a file or a URL."""
    out = subprocess.run([tool, "-X", str(max_spots), "--split-spot", "--skip-technical", "--fasta", "0", "-Z", str(source)],
                         capture_output=True, text=True, errors="replace", timeout=timeout).stdout
    spots, name = {}, None
    for line in out.splitlines():
        if line.startswith(">"):
            name = line.split()[0]
        elif name:
            spots.setdefault(name, []).append(line.strip().upper())
    return list(spots.values())


def screen(run, tool, workdir, max_spots):
    """Read the run in place, which fetches about 1 MB; download it only if that fails."""
    if not re.fullmatch(r"[SED]RR\d+", run):
        return dict(run=run, status="bad accession")
    try:
        spots = dump(tool, URL.format(run), max_spots, 60)
    except subprocess.TimeoutExpired:
        spots = []
    if not spots:
        f = Path(workdir) / f"{run}.sra"
        try:
            got = subprocess.run(["curl", "-sSf", "--retry", "3", "--max-time", "180", "-o", f, URL.format(run)], capture_output=True)
            if got.returncode:
                return dict(run=run, status="not downloadable")
            spots = dump(tool, f, max_spots, 120)
        except subprocess.TimeoutExpired:
            return dict(run=run, status="timeout")
        finally:
            f.unlink(missing_ok=True)
    if len(spots) < 40:
        return dict(run=run, status="too few reads", spots=len(spots))
    return dict(run=run, status="ok", **call_reads(spots))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("runs", type=Path)
    p.add_argument("calls", type=Path)
    p.add_argument("--fastq-dump", default="fastq-dump")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--spots", type=int, default=300)
    a = p.parse_args()
    todo = [r["run"] for r in csv.DictReader(a.runs.open())]
    done = {r["run"] for r in csv.DictReader(a.calls.open())} if a.calls.exists() else set()
    with a.calls.open("a", newline="") as fh, tempfile.TemporaryDirectory() as tmp, Pool(a.jobs) as pool:
        w = csv.DictWriter(fh, FIELDS, lineterminator="\n")
        if not done:
            w.writeheader()
        look = partial(screen, tool=a.fastq_dump, workdir=tmp, max_spots=a.spots)
        for row in pool.imap_unordered(look, [x for x in todo if x not in done]):
            w.writerow(row)
            fh.flush()


if __name__ == "__main__":
    main()
