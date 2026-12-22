"""Look for papers for studies that are new to the catalog, and again for studies still without one.

    python update.py --catalog state --tables state/papers --work work/papers --date 2026-12-29

CATALOG holds runs.parquet and studies.parquet. TABLES holds the tables tables.py makes, and is updated in place.
Studies with a paper are left alone.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
# Sentences copied from papers are the publishers' text, so they are not kept in the published tables.
QUOTED = ["quote", "evidence"]
LONG = 80  # a value longer than this is a sentence
NAMES = ("papers", "study_papers", "recovered_values", "study_status")


def choose(studies, ready, status, today, again_days, limit):
    """Studies never searched, those with ready runs first; then the ones without a paper, longest ago first."""
    done = set(status.study)
    new = [s for s in studies if s not in done]
    new.sort(key=lambda s: (s not in ready, s))
    old = status[status.match_status.isin(["unmatched", "possible"]) & status.study.isin(set(studies))
                 & (pd.to_datetime(status.last_searched) <= pd.Timestamp(today) - pd.Timedelta(days=again_days))]
    old = old.assign(r=~old.study.isin(ready)).sort_values(["last_searched", "r", "study"])
    return new[:limit], list(old.study)[:max(limit - len(new), 0)]


def public(name, table):
    """The table without copied text: some places are found as a whole sentence, which its normalized form replaces."""
    table = table.drop(columns=QUOTED, errors="ignore")
    if name == "recovered_values":
        table = table.assign(value=table.value.where(table.value.str.len().fillna(0) <= LONG, table.normalized))
    return table


def merge(old, new, searched):
    """The old tables with the searched studies' rows brought up to date. `searched` had no paper before."""
    out = {}
    papers = pd.concat([old["papers"], new["papers"]], ignore_index=True)
    out["papers"] = papers.drop_duplicates("paper_key", ignore_index=True)
    out["study_status"] = pd.concat([old["study_status"][~old["study_status"].study.isin(searched)], new["study_status"]], ignore_index=True)
    for name in ("study_papers", "recovered_values"):
        t = old[name]
        # values credited to another source do not come from this search, so they stay
        stay = ~t.study.isin(searched) | (t.credit.notna() if "credit" in t else False)
        out[name] = pd.concat([t[stay], new[name]], ignore_index=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    for name in ("--catalog", "--tables", "--work", "--date"):
        ap.add_argument(name, required=True)
    ap.add_argument("--limit", type=int, default=400, help="most studies to search in one update")
    ap.add_argument("--again-days", type=int, default=90)
    a = ap.parse_args()
    catalog, tables, work = Path(a.catalog), Path(a.tables), Path(a.work)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    old = {n: public(n, pd.read_parquet(tables / f"{n}.parquet")) for n in NAMES}
    runs = pd.read_parquet(catalog / "runs.parquet")
    studies = pd.read_parquet(catalog / "studies.parquet").dropna(subset=["study"])
    new, again = choose(list(studies.study), set(runs[runs.status == "ready"].study), old["study_status"], a.date, a.again_days, a.limit)
    searched = set(new + again)
    summary = {"date": a.date, "new_studies_searched": len(new), "searched_again": len(again), "papers_found_for": 0}
    if searched:
        studies[studies.study.isin(searched)].to_parquet(work / "studies.parquet")
        runs[runs.study.isin(searched)].to_parquet(work / "runs.parquet")

        def step(script, *args):
            subprocess.run([sys.executable, HERE / script, *map(str, args)], check=True)
        cache, out = work / "cache", work / "out"
        step("search.py", "--studies", work / "studies.parquet", "--out", work / "candidates.parquet", "--cache", cache, "--runs", work / "runs.parquet")
        step("match.py", "--studies", work / "studies.parquet", "--runs", work / "runs.parquet", "--candidates", work / "candidates.parquet", "--cache", cache, "--out", out)
        step("extract.py", "--runs", work / "runs.parquet", "--judged", out / "judged.parquet", "--papers", out / "papers_seen.parquet",
             "--cache", cache, "--out", out)
        step("tables.py", "--runs", work / "runs.parquet", "--studies", work / "studies.parquet", "--work", out, "--out", work / "release",
             "--searched", a.date)
        fresh = {n: public(n, pd.read_parquet(work / "release" / f"{n}.parquet")) for n in NAMES}
        for n, t in merge(old, fresh, searched).items():
            t.to_parquet(tables / f"{n}.parquet", index=False)
            if n != "recovered_values":
                t.to_csv(tables / f"{n}.csv", index=False)
        summary["papers_found_for"] = int(fresh["study_status"].match_status.isin(["matched", "probable"]).sum())
    left = len(set(studies.study) - set(old["study_status"].study) - searched)
    summary["never_searched"] = left
    (tables / "papers_update.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
