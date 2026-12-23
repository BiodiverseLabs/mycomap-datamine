"""Open real reads from chosen runs and call the marker from conserved rDNA motifs.

    python screen.py runs.csv calls.csv --fastq-dump PATH [--jobs 8]

runs.csv needs a `run` column. The first reads of each run are read straight from NCBI's
public bucket (anonymous, no restore), without downloading the file. Finished runs are
kept in calls.csv, so an interrupted screen resumes where it stopped.

The motifs sit in the conserved ends of ITS. Some submitters trim those ends off, which leaves
nothing for the motifs to find. Runs the motifs call unclear are therefore also compared with
the spacers themselves, ITS1 and ITS2 without 5.8S or the neighbouring genes, of the named fungi in
seed/its_references.fa.gz (NCBI's ITS sequences from type material, BioProject 177353). For those runs `fungal` is the share of spots that match.
"""
import argparse
import csv
import gzip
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


K, STEP = 30, 8
SPACERS = {}  # {30-base piece: "ITS1" or "ITS2"}, filled by main and inherited by the workers


def spacer_pieces(fasta):
    """30-base pieces of ITS1 and ITS2 from a FASTA text of forward ITS sequences."""
    def after(seq, motifs, start=0):
        ends = [i + len(m) for m in motifs if (i := seq.find(m, start)) >= 0]
        return min(ends) if ends else None

    def before(seq, motifs, start=0):
        starts = [i for m in motifs if (i := seq.find(m, start)) >= 0]
        return min(starts) if starts else None

    pieces, both_sides = {}, set()
    for record in fasta.split(">")[1:]:
        seq = "".join(record.split("\n")[1:]).upper()
        s58 = before(seq, ("AACAACGGATC", "CTCTCGGCAACGG", "GAACGCAGC", "GAACGCAAG"))
        end58 = after(seq, ("GCACATTGCG", "GCACATTGTG"), s58 or 0)
        if s58 is None or end58 is None:
            continue
        first = after(seq[:s58], ("GGATCATTA",)) or after(seq[:s58], ("GGATCATT",))
        lsu = before(seq, ("GACCTCAAATCAGG", "GACCTCGGATCAGG", "GACCTCAGATCAGG", "GCATATCAATAAG", "TGACCTCA", "TGACCTCG"), end58)
        # Without the 18S end the first 30 bases may be 18S; 5.8S runs on for about 30 bases past the motif,
        # and without the 28S start the sequence may run on into 28S.
        spans = [("ITS1", first if first is not None else 60, s58 - 25), ("ITS2", end58 + 35, lsu if lsu else end58 + 135)]
        for name, a, b in spans:
            for i in range(a, min(b, len(seq)) - K + 1, STEP):
                piece = seq[i:i + K]
                if set(piece) <= set("ACGT") and len({piece[j:j + 3] for j in range(K - 2)}) >= 10:
                    if pieces.setdefault(piece, name) != name:
                        both_sides.add(piece)
    return {k: v for k, v in pieces.items() if k not in both_sides}


def spacer_share(spots):
    """(share of spots that hold a piece of a known fungal spacer, the spacer most of them hold)"""
    found = []
    for spot in spots:
        for read in spot:
            hit = next((SPACERS[x[i:i + K]] for x in (read, read.translate(COMP)[::-1])
                        for i in range(len(x) - K + 1) if x[i:i + K] in SPACERS), None)
            if hit:
                found.append(hit)
                break
    return len(found) / len(spots), max(set(found), key=found.count) if found else ""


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
    if call == "unclear" and SPACERS:
        share_its, spacer = spacer_share(spots)
        if share_its >= .1:
            fungal, region = share_its, spacer
            call = "fungal ITS" if share_its >= .2 else "some fungal ITS"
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
    p.add_argument("--its-reference", type=Path, default=Path(__file__).parents[1] / "seed" / "its_references.fa.gz",
                   help="gzipped FASTA of fungal ITS sequences")
    a = p.parse_args()
    SPACERS.update(spacer_pieces(gzip.open(a.its_reference, "rt").read()))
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
