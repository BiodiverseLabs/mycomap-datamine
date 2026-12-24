"""Bring every clue about a study's place together, say how far each can be trusted, and what to do next.

    python propose.py --gaps out/gaps.parquet --records out/records.parquet --raw raw --out out --private private \
        [--links out/judged.parquet --papers out/papers_seen.parquet --places out/paper_places.parquet] [--globalfungi out/globalfungi_samples.parquet] [--answers answers.csv] [--searched 2026-12-24]

One row per study that lacks a place for some of its samples. Nothing is written into the catalog.
"""
import argparse
from pathlib import Path

import pandas as pd

from whereabouts import Reader

# How often each kind of clue named the right country, on 500 random studies whose place is known (2026-12-24; see README)
TRUST = {"author": None, "archive record": None, "paper": 0.97, "GlobalFungi": 0.99, "study text": 0.98, "submitter's address": 0.985}
AGREE = 0.95  # share of a paper's evidence that must point to one country
SURE_ADDRESS = {"China"}  # the only country with enough studies to test: 272 of 276 were right


def text(v):
    return v if isinstance(v, str) and v.strip() else None


def spread(coordinates):
    """The one point a paper gives, or None when it gives several more than 5 km apart."""
    from tables import km
    pts = [tuple(map(float, x.split(", "))) for x in coordinates.split("; ")] if text(coordinates) else []
    return pts[0] if pts and all(km(pts[0], p) <= 5 for p in pts) else None


def from_globalfungi(samples, lacking):
    """{study: (country, point or None, doi)} where GlobalFungi places at least half of the samples without a place, all in one country."""
    out, s = {}, samples[samples.fills_country]
    for study, g in s.groupby("study"):
        if g.country.nunique() == 1 and len(g) >= 0.5 * lacking.get(study, 0):
            points = "; ".join(f"{a}, {b}" for a, b in sorted(set(zip(g.latitude, g.longitude))) if a == a)
            out[study] = (g.country.iloc[0], spread(points), g.doi.iloc[0])
    return out


def decide(study, record, papers, answer, reader, globalfungi=None):
    """dict(country, lat, lon, found_in, status, detail, doi) for one study, from the best clue to the weakest."""
    out = dict(country=None, lat=None, lon=None, found_in=None, status="open", detail=None, doi=None)
    if answer is not None:
        return {**out, "country": text(answer.country), "lat": answer.lat, "lon": answer.lon, "found_in": "author", "status": "found", "detail": "answer from the author"}
    given = text(record.get("place_field")) if record.get("reason") == "place given" else None
    for source, words in (("archive record", given), ("study text", f"{study.title or ''}. {study.abstract or ''}")):
        country, names = reader.record(words)
        if country:
            out.update(country=country, found_in=source, status="found", detail=names)
            break
    if globalfungi and out["country"] in (None, globalfungi[0]):
        country, point, doi = globalfungi
        others = {p.country for p in papers if text(p.country) and p.share >= AGREE} - {country}
        if others:
            return {**out, "status": "check", "found_in": "paper", "detail": f"GlobalFungi says {country}, paper says {'; '.join(sorted(others))}", "doi": doi}
        lat, lon = point or (None, None)
        return {**out, "country": country, "lat": lat, "lon": lon, "found_in": out["found_in"] or "GlobalFungi", "status": "found",
                "detail": out["detail"] or "GlobalFungi Release 6, from the paper", "doi": doi}
    votes = {}
    for p in papers:
        if text(p.country) and p.share >= AGREE:
            votes.setdefault(p.country, []).append(p)
    if len(votes) == 1:
        (country, ps), = votes.items()
        if out["country"] and out["country"] != country:
            return {**out, "status": "check", "detail": f"record says {out['country']}, paper says {country}", "doi": ps[0].doi}
        point = next((x for x in (spread(p.coordinates) for p in ps) if x), None)
        out.update(country=country, found_in=out["found_in"] or "paper", status="found", detail=out["detail"] or ps[0].words, doi=ps[0].doi)
        if point:
            out.update(lat=point[0], lon=point[1])
        return out
    if out["country"]:
        return out
    if votes or any(text(p.country) for p in papers):
        p = max((p for p in papers if text(p.country)), key=lambda p: p.share)
        return {**out, "status": "check", "found_in": "paper", "detail": f"paper names several places, most often {p.country}", "doi": p.doi}
    address = text(record.get("institution_country"))
    country = reader.names.canonical(address) if address else reader.record(text(record.get("institution")))[0]
    if country:
        out.update(country=country, found_in="submitter's address", status="likely" if country in SURE_ADDRESS and address else "hint", detail=text(record.get("institution")))
    return out


def next_step(row):
    if row.status == "found":
        return "none: country known" if row.lat is None or row.lat != row.lat else "none: point known"
    if row.status == "check":
        return "read the paper"
    if row.reason == "withheld":
        return "none: withheld by the submitter"
    if text(row.original_record) and not row.can_ask:
        return "open the original record"
    return "write to the author" if row.can_ask else "look for someone to ask"


def main():
    ap = argparse.ArgumentParser()
    for name in ("--gaps", "--records", "--raw", "--out", "--private"):
        ap.add_argument(name, required=True)
    for name in ("--links", "--papers", "--places", "--globalfungi", "--answers", "--searched"):
        ap.add_argument(name)
    a = ap.parse_args()
    reader = Reader(a.raw)
    g = pd.read_parquet(a.gaps)
    g = g[g.lack_place > 0].astype(object).where(lambda d: d.notna(), None)
    rec = pd.read_parquet(a.records).drop_duplicates("study").set_index("study").to_dict("index")
    private = Path(a.private)
    people = pd.read_csv(private / "submitters.csv") if (private / "submitters.csv").exists() else pd.DataFrame(columns=["study"])
    can_ask, by_study = set(people.study), {}
    if a.links:
        j = pd.read_parquet(a.links)
        j = j[j.relation == "made the data"]
        places = pd.read_parquet(a.places)
        for r in j[["study", "paper_id"]].merge(places, on="paper_id").itertuples():
            by_study.setdefault(r.study, []).append(r)
        if (private / "authors.csv").exists():
            wrote = set(pd.read_csv(private / "authors.csv").paper_id)
            can_ask |= set(j[j.paper_id.isin(wrote)].study)
    answers = {r.study: r for r in pd.read_csv(a.answers).itertuples()} if a.answers and Path(a.answers).exists() else {}
    gf = from_globalfungi(pd.read_parquet(a.globalfungi), g.set_index("study").lack_place) if a.globalfungi else {}
    rows = []
    for s in g.itertuples():
        record = rec.get(s.study, {})
        papers = by_study.get(s.study, [])
        rows.append(dict(study=s.study, bioproject=s.bioproject, title=s.title, samples=s.samples, samples_without_place=s.lack_place, catalog=s.catalog,
                         reason=record.get("reason"), papers=len(papers), can_ask=s.study in can_ask, original_record=text(record.get("original_record")),
                         **decide(s, record, papers, answers.get(s.study), reader, gf.get(s.study))))
    d = pd.DataFrame(rows)
    d["trust"] = d.found_in.map(TRUST).where(d.status.isin(["found", "likely"]))
    d["next_step"] = [next_step(r) for r in d.itertuples()]
    d["last_searched"] = a.searched
    d = d.sort_values("samples_without_place", ascending=False)
    d["samples"], d["samples_without_place"] = d.samples.astype(int), d.samples_without_place.astype(int)
    d.to_parquet(Path(a.out) / "recovery.parquet", index=False)
    d.to_csv(Path(a.out) / "recovery.csv", index=False)
    for c in (["status", "found_in"], ["next_step"]):
        print(d.groupby(c, dropna=False).agg(studies=("study", "size"), samples=("samples_without_place", "sum")).to_string(), "\n")


if __name__ == "__main__":
    main()
