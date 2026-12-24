"""Look for the places of studies that are new to the catalog without one, and again for studies still without one.

    python update.py --catalog state --tables state/recovery --work work --raw state/raw --date 2026-12-29

TABLES holds recovery.parquet and is updated in place. Studies whose place is found are left alone. Names and addresses are
only looked up in WORK, never written to TABLES, so they cannot be published by mistake.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
PAPERS = HERE.parent / "papers"


def choose(missing, known, today, again_days, limit):
    """Studies never searched, most samples first; then those still open, longest ago first."""
    size = missing.set_index("study").lack_place
    new = sorted(set(size.index) - set(known.study), key=lambda s: (-size[s], s))
    old = known[known.study.isin(size.index) & (known.status != "found")
                & (pd.to_datetime(known.last_searched) <= pd.Timestamp(today) - pd.Timedelta(days=again_days))]
    old = old.sort_values(["last_searched", "samples_without_place"], ascending=[True, False])
    return new[:limit], list(old.study)[:max(limit - len(new), 0)]


def merge(known, fresh, missing):
    """The old table with the searched studies brought up to date. Studies that gained a place in the archive drop out."""
    kept = known[~known.study.isin(fresh.study) & known.study.isin(missing.study)]
    return pd.concat([kept, fresh], ignore_index=True).sort_values(["samples_without_place", "study"], ascending=[False, True], ignore_index=True)


def main():
    ap = argparse.ArgumentParser()
    for name in ("--catalog", "--tables", "--work", "--raw", "--date"):
        ap.add_argument(name, required=True)
    ap.add_argument("--answers", default=str(HERE / "answers.csv"))
    ap.add_argument("--limit", type=int, default=150, help="most studies to search in one update")
    ap.add_argument("--again-days", type=int, default=90)
    a = ap.parse_args()
    catalog, tables, work = Path(a.catalog), Path(a.tables), Path(a.work)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    def step(script, *args):
        subprocess.run([sys.executable, script, *map(str, args)], check=True)
    step(HERE / "gaps.py", "--catalog", catalog, "--out", work / "gaps.parquet")
    gaps = pd.read_parquet(work / "gaps.parquet")
    missing = gaps[gaps.lack_place > 0]
    known = pd.read_parquet(tables / "recovery.parquet")
    new, again = choose(missing, known, a.date, a.again_days, a.limit)
    answered = set(pd.read_csv(a.answers).study) & set(missing.study) if Path(a.answers).exists() else set()
    answered -= set(known[known.found_in == "author"].study)
    chosen = set(new + again) | answered
    fresh = known.iloc[:0]
    if chosen:
        studies = pd.read_parquet(catalog / "studies.parquet")
        studies[studies.study.isin(chosen)].to_parquet(work / "studies.parquet")
        runs = pd.read_parquet(catalog / "runs.parquet")
        runs = runs[runs.study.isin(chosen) & (runs.status == "ready")]
        runs.to_parquet(work / "runs.parquet")
        runs[runs.country.isna() & runs.lat.isna()].to_parquet(work / "runs_without_place.parquet")
        missing[missing.study.isin(chosen)].to_parquet(work / "chosen.parquet")
        cache, out, private = work / "cache", work / "out", work / "private"
        step(HERE / "records.py", "--runs", work / "runs_without_place.parquet", "--out", out, "--private", private, "--cache", cache)
        step(PAPERS / "search.py", "--studies", work / "studies.parquet", "--runs", work / "runs.parquet", "--out", work / "candidates.parquet", "--cache", cache)
        step(PAPERS / "match.py", "--studies", work / "studies.parquet", "--runs", work / "runs.parquet", "--candidates", work / "candidates.parquet",
             "--cache", cache, "--out", out)
        step(HERE / "read_papers.py", "--judged", out / "judged.parquet", "--papers", out / "papers_seen.parquet", "--raw", a.raw, "--cache", cache,
             "--out", out, "--private", private)
        step(HERE / "propose.py", "--gaps", work / "chosen.parquet", "--records", out / "records.parquet", "--links", out / "judged.parquet",
             "--papers", out / "papers_seen.parquet", "--places", out / "paper_places.parquet", "--raw", a.raw, "--out", out, "--private", private,
             "--answers", a.answers, "--searched", a.date)
        fresh = pd.read_parquet(out / "recovery.parquet")
    done = merge(known, fresh, missing)
    done.to_parquet(tables / "recovery.parquet", index=False)
    done.to_csv(tables / "recovery.csv", index=False)
    summary = dict(date=a.date, new_studies_searched=len(new), searched_again=len(again), places_found_for=int((fresh.status == "found").sum()),
                   studies_without_place=len(done), found_so_far=int((done.status == "found").sum()), never_searched=len(set(missing.study) - set(done.study)))
    (tables / "recovery_update.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
