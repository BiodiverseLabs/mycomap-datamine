"""List what is missing for each study: place, coordinates, date, what was sampled and habitat.

    python gaps.py --catalog world [more ...] --out out/gaps.parquet [--terms sample_terms.parquet ...]

A catalog is a folder with runs, studies and sample_units. Only ready runs count, and samples are real ones (sample_unit), repeats left out.
"""
import argparse
from pathlib import Path

import pandas as pd

FIELDS = ("place", "coordinates", "date", "material", "habitat")


def gaps(runs, units, terms=None):
    """One row per study: its samples, and how many of them lack each field."""
    r = runs[runs.status == "ready"].merge(units[["run", "sample_unit", "repeat_of"]], on="run", how="left")
    r = r[r.repeat_of.isna()]
    r["sample_unit"] = r.sample_unit.fillna(r.biosample).fillna(r.run)
    r["place"] = r.country.notna() | r.lat.notna()
    r["coordinates"], r["date"] = r.lat.notna(), r.collection_date.notna()
    r["material"] = r["habitat"] = True
    if terms is not None:
        t = terms.drop_duplicates("sample").set_index("sample")
        key = r.biosample.fillna(r.run)
        r["material"], r["habitat"] = key.map(t.material).notna(), key.map(t.habitat).notna()
    s = r.groupby(["study", "sample_unit"])[list(FIELDS)].max()
    out = (~s).groupby("study").sum().add_prefix("lack_")
    out.insert(0, "samples", s.groupby("study").size())
    people = r.host.fillna("").str.contains("homo sapiens|human", case=False) | r.organism.fillna("").str.contains("human|homo sapiens", case=False)
    out["from_people"] = people.groupby(r.study).mean() > 0.5
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--catalog", nargs="+", required=True)
    ap.add_argument("--terms", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    terms = pd.concat([pd.read_parquet(t, columns=["sample", "material", "habitat"]) for t in a.terms]) if a.terms else None
    rows = []
    for c in map(Path, a.catalog):
        runs = pd.read_parquet(c / "runs.parquet", columns=["run", "study", "biosample", "status", "country", "lat", "collection_date", "host", "organism"])
        g = gaps(runs, pd.read_parquet(c / "sample_units.parquet"), terms)
        studies = pd.read_parquet(c / "studies.parquet", columns=["study", "bioproject", "title", "abstract", "first_released"]).dropna(subset=["study"])
        rows.append(g.reset_index().merge(studies.drop_duplicates("study"), on="study", how="left").assign(catalog=c.name))
    d = pd.concat(rows, ignore_index=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    d.to_parquet(a.out, index=False)
    print(d.groupby("catalog")[["samples", *(f"lack_{f}" for f in FIELDS)]].sum())
    print("studies with no place for any sample:", int((d.lack_place == d.samples).sum()), "; for some:", int(((d.lack_place > 0) & (d.lack_place < d.samples)).sum()))


if __name__ == "__main__":
    main()
