"""Read GlobalFungi's sample table as one more credited source of coordinates, dates, places and primers.

    python globalfungi.py --samples GlobalFungi_6_sample_metadata.txt.gz --links samples.csv.gz --runs runs.parquet --out out

--links says which archive runs each GlobalFungi sample is (made in the overlap work, mostly by sample name).
"""
import argparse
import re
from pathlib import Path

import pandas as pd

from extract import MONTHS, PRIMERS, primers_in

RELEASE = "GlobalFungi Release 6"


def when(r):
    year = r.year_of_sampling_from
    if not isinstance(year, str) or not re.fullmatch(r"\d{4}", year):
        return None
    if isinstance(r.year_of_sampling_to, str) and r.year_of_sampling_to != year:
        return f"{year}/{r.year_of_sampling_to}"
    month = [i for i, m in enumerate(MONTHS, 1) if str(r.month_of_sampling).strip().lower()[:3] == m[:3].lower()]
    if len(month) != 1 or not re.fullmatch(r"[A-Za-z]+", str(r.month_of_sampling).strip()):
        return year
    day = str(r.day_of_sampling)
    return f"{year}-{month[0]:02d}" + (f"-{int(day):02d}" if re.fullmatch(r"\d{1,2}", day) and 1 <= int(day) <= 31 else "")


def main():
    ap = argparse.ArgumentParser()
    for name in ("--samples", "--links", "--runs", "--out"):
        ap.add_argument(name, required=True)
    a = ap.parse_args()
    links = pd.read_csv(a.links, dtype=str)
    links = links[links.archive_studies.notna()]
    g = pd.read_csv(a.samples, sep="\t", dtype=str, low_memory=False).merge(links, left_on="sample_ID", right_on="gf_sample", suffixes=("", "_link"))
    runs = pd.read_parquet(a.runs, columns=["run", "study", "biosample"]).dropna().set_index("run")
    studies = set(runs.study)
    rows, primer_cache = [], {}
    for r in g.itertuples():
        found = re.findall(r"[SED]RR\d+", r.archive_runs) if isinstance(r.archive_runs, str) else []
        targets = {(runs.study[x], runs.biosample[x], "sample") for x in found if x in runs.index}
        targets = targets or {(s, None, "site in paper") for s in re.findall(r"[SED]RP\d+", r.archive_studies) if s in studies}
        if not targets:
            continue
        values = []
        try:
            lat, lon = float(r.latitude), float(r.longitude)
            if lat == lat and lon == lon:
                values.append(dict(field="coordinates", value=f"{r.latitude}, {r.longitude}", lat=lat, lon=lon))
        except ValueError:
            pass
        date = when(r)
        if date:
            values.append(dict(field="collection_date", value=date, normalized=date))
        if isinstance(r.location, str):
            values.append(dict(field="site", value=r.location))
        text = f"primers {r.PCR_primers} {r.PCR_primers_sequence}"
        if text not in primer_cache:
            primer_cache[text] = primers_in(text.replace("/", " / "))
        for name, (_, _, seq) in primer_cache[text].items():
            values.append(dict(field="forward_primer" if PRIMERS[name][0] == "F" else "reverse_primer", value=seq or name, normalized=name))
        doi = r.paper_doi.lower().strip() if isinstance(r.paper_doi, str) else None
        for study, biosample, level in targets:
            base = dict(study=study, biosample=biosample, level=level, label=r.paper_sample_name, where=RELEASE, section=r.sample_ID, doi=doi)
            rows += [dict(base, **v) for v in values]
    d = pd.DataFrame(rows).drop_duplicates()
    d.to_parquet(Path(a.out) / "globalfungi_values.parquet", index=False)
    print(d.groupby(["level", "field"]).agg(rows=("study", "size"), studies=("study", "nunique")))


if __name__ == "__main__":
    main()
