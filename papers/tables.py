"""Join everything into the tables other parts of DataMine read, with the archive's own value beside each found one.

    python tables.py --runs runs.parquet --studies studies.parquet --work out --out release --searched 2026-12-22 [--gf-papers papers.csv]
"""
import argparse
import html
import json
import math
import re
from pathlib import Path

import pandas as pd

from extract import PRIMERS, primers_in
from places import STATES

GF_CREDIT = "GlobalFungi Release 6 (Vetrovsky et al. 2020, doi:10.1038/s41597-020-0567-7), from the original study"
SAME_KM = 5


def paper_key(paper_id, doi, pmid):
    """DOI, else PubMed number, else the index's own number. A missing value arrives as None or NaN."""
    if isinstance(doi, str) and doi:
        return doi
    if isinstance(pmid, str) and pmid:
        return "pmid:" + pmid
    source, number = paper_id.split(":", 1)
    return ("openalex:" if source == "OA" else f"europepmc:{source}:") + number


def km(a, b):
    (p1, l1), (p2, l2) = ((math.radians(x), math.radians(y)) for x, y in (a, b))
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(min(1, h)))


def same_date(found, archive):
    """Do two dates agree as far as both go? A range agrees with any year inside it."""
    if "/" in found:
        first, last = found.split("/")
        return first <= archive[:4] <= last
    # the catalog writes a bare year or month as its first day, so a first day may only mean that
    archive = re.sub(r"(-01)?-01$", "", archive)
    n = min(len(found), len(archive))
    return found[:n] == archive[:n]


def compare(field, found, archive):
    """(agrees, note) for one value against the archive's values for the same sample or study."""
    if not archive:
        return "archive empty", None
    if field == "coordinates":
        gap, near = min((km(found, a), a) for a in archive)
        if gap <= SAME_KM:
            return "same", f"{gap:.1f} km apart"
        flipped = any(km((s * a[0], t * a[1]), found) <= SAME_KM for a in archive for s, t in ((1, -1), (-1, 1), (-1, -1)))
        return "differs", f"{gap:.0f} km apart" + (", same numbers with a different sign" if flipped else "")
    if field == "collection_date":
        return ("same" if any(same_date(found, a) for a in archive) else "differs"), None
    return ("same" if set(found.split("; ")) & archive else "differs"), None


def show(field, archive):
    vals = sorted(archive)
    text = [f"{a[0]}, {a[1]}" for a in vals] if field == "coordinates" else vals
    return "; ".join(text[:5]) + (f"; and {len(text) - 5} more" if len(text) > 5 else "") if text else None


def archive_values(runs):
    """{field: ({biosample: values}, {study: values})} straight from the archive record."""
    out = {}
    place = runs.dropna(subset=["lat", "lon"])
    pairs = place.assign(v=list(zip(place.lat.round(5), place.lon.round(5))))
    dates = runs.dropna(subset=["collection_date"])
    dates = dates.assign(v=dates.collection_date.astype(str).str[:10])
    states = runs.dropna(subset=["state"]).assign(v=lambda d: d.state)
    text = runs[["study", "biosample"]].assign(t=runs[["protocol", "target_gene", "experiment_title", "library_name"]].fillna("").agg(" ".join, axis=1))
    text = text[text.t.str.contains(r"primer|ITS\s?\d*[-_]?[FR34579]|fun\b|[ACGT]{14}", case=False)]
    seen = {t: set(primers_in("primer " + t)) for t in text.t.unique()}
    primer = text.assign(v=text.t.map(lambda t: sorted(seen[t]))).explode("v").dropna(subset=["v"])
    way = primer.v.map(lambda n: PRIMERS[n][0])
    for field, d in (("coordinates", pairs), ("collection_date", dates), ("site", states),
                     ("forward_primer", primer[way == "F"]), ("reverse_primer", primer[way == "R"])):
        out[field] = (d.groupby("biosample").v.agg(set).to_dict(), d.groupby("study").v.agg(set).to_dict())
    return out


def region(names):
    """ITS region a set of primers would copy, when they point to just one."""
    f = {PRIMERS[n][2] for n in names if PRIMERS[n][0] == "F"}
    r = {PRIMERS[n][2] for n in names if PRIMERS[n][0] == "R"}
    if len(f) != 1 or len(r) != 1:
        return None
    return {(0, 1): "ITS1", (1, 2): "ITS2", (0, 2): "ITS1-5.8S-ITS2"}.get((f.pop(), r.pop()))


def main():
    ap = argparse.ArgumentParser()
    for name in ("--runs", "--studies", "--work", "--out", "--searched"):
        ap.add_argument(name, required=True)
    ap.add_argument("--gf-papers")
    a = ap.parse_args()
    work, out = Path(a.work), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    runs = pd.read_parquet(a.runs)
    runs = runs[runs.study.notna()]
    studies = pd.read_parquet(a.studies).dropna(subset=["study"]).set_index("study")
    ready = set(runs[(runs.status == "ready") & (runs.region_group == "USA, Canada, Mexico")].study)

    # papers and links
    judged = pd.read_parquet(work / "judged.parquet")
    seen = pd.read_parquet(work / "papers_seen.parquet").set_index("paper_id")
    links = judged[(judged.relation != "unclear") | (judged.found_by != "similar words")].copy()
    info = seen.loc[links.paper_id.unique()].copy()
    info["paper_key"] = [paper_key(*x) for x in zip(info.index, info.doi, info.pmid)]
    links["paper_key"] = links.paper_id.map(info.paper_key)
    links["evidence"] = links.sentence.where(links.sentence != "", links.reason)
    read = set(judged[judged.is_mention_checked].paper_id)
    papers = info.assign(full_text_read=info.index.isin(read), library_id=None)[
        ["paper_key", "doi", "pmid", "pmcid", "paper_title", "authors", "journal", "published", "full_text_read", "library_id"]].rename(columns={"paper_title": "title"})
    links = links[["study", "paper_key", "relation", "confidence", "found_by", "reason", "evidence", "similarity", "projects_named"]]
    if a.gf_papers:
        g = pd.read_csv(a.gf_papers, dtype=str).dropna(subset=["doi", "archive_studies"])
        g["doi"] = g.doi.str.lower().str.strip()
        extra, known = [], set(zip(links[links.relation == "made the data"].study, links[links.relation == "made the data"].paper_key))
        for r in g.itertuples():
            for s in re.findall(r"[SED]RP\d+", r.archive_studies):
                if s not in studies.index:
                    continue
                if (s, r.doi) in known:
                    links.loc[(links.study == s) & (links.paper_key == r.doi), "found_by"] += "; GlobalFungi"
                    continue
                by_name = float(r.gf_samples_matched_archive or 0) > 0 if isinstance(r.gf_samples_matched_archive, str) else False
                links = links[~((links.study == s) & (links.paper_key == r.doi))]
                extra.append(dict(study=s, paper_key=r.doi, relation="made the data", confidence="high" if by_name else "medium", found_by="GlobalFungi",
                                  reason="sample names match GlobalFungi's record of this paper" if by_name else "linked by hand in the GlobalFungi comparison",
                                  evidence=r.note if isinstance(r.note, str) else None))
                if r.doi not in set(papers.paper_key):
                    papers = pd.concat([papers, pd.DataFrame([dict(paper_key=r.doi, doi=r.doi, title=r.title, published=r.year, full_text_read=False)])])
        links = pd.concat([links, pd.DataFrame(extra)], ignore_index=True)
    papers = papers.drop_duplicates("paper_key")
    papers["title"] = papers.title.map(lambda t: re.sub(r"<[^>]+>", "", html.unescape(t)) if isinstance(t, str) else t)

    # values
    v = pd.read_parquet(work / "found_values.parquet")
    by_pmcid = info.dropna(subset=["pmcid"]).drop_duplicates("pmcid").set_index("pmcid").paper_key
    v["paper_key"] = v.pmcid.map(by_pmcid)
    v["source"] = v["where"].map({"text": "paper text", "table": "table in the paper", "supplement": "supplementary file"})
    v["credit"] = None
    gf = work / "globalfungi_values.parquet"
    if gf.exists():
        g = pd.read_parquet(gf).rename(columns={"doi": "paper_key"}).assign(source="GlobalFungi Release 6", credit=GF_CREDIT)
        v = pd.concat([v, g], ignore_index=True)
    v = v.astype(object).where(v.notna(), None)
    # a date later than the release cannot be when these samples were taken
    out_year = v.study.map(pd.to_datetime(studies.first_released).dt.year)
    years = pd.to_numeric(v.normalized.where(v.field == "collection_date").astype(object).str[:4])
    late = years.gt(out_year)
    v = v[~late]
    archive = archive_values(runs)
    rows = []
    for r in v.itertuples():
        known = archive.get(r.field)
        one = ({} if known is None else (known[0].get(r.biosample) if r.level == "sample" else known[1].get(r.study))) or set()
        found = (r.lat, r.lon) if r.field == "coordinates" else r.normalized if isinstance(r.normalized, str) else None
        agrees, note = ("not in archive form", None) if known is None or found is None else compare(r.field, found, one)
        if r.field == "site" and found is None:
            states = {STATES[x] for x in STATES if r.value and re.search(rf"\b{re.escape(x)}\b", r.value)}
            agrees, note = compare("site", "; ".join(states), one) if states else ("archive empty" if not one else "not compared", None)
        if agrees == "differs" and r.level != "sample":
            agrees = "not in archive"  # a paper may describe more places and dates than this study holds
        rows.append((show(r.field, one), agrees, note))
    v[["archive_value", "agrees", "note"]] = pd.DataFrame(rows, index=v.index, columns=["archive_value", "agrees", "note"])
    values = v[["study", "level", "biosample", "label", "field", "value", "normalized", "lat", "lon", "archive_value", "agrees", "note",
                "paper_key", "source", "section", "quote", "method", "credit"]].drop_duplicates()

    # one row per study
    made = links[links.relation == "made the data"]
    order = {"high": 0, "medium": 1, "low": 2}
    best = made.assign(o=made.confidence.map(order)).sort_values(["o", "similarity"], ascending=[True, False]).drop_duplicates("study").set_index("study")
    n = made.groupby("study").size()
    probable = links[links.relation == "probably made the data"].drop_duplicates("study").set_index("study").paper_key
    maybe = set(links[links.relation == "unclear"].study)
    primers = values[values.field.isin(["forward_primer", "reverse_primer"])].groupby("study").normalized.agg(lambda x: sorted(set(x)))
    opened = runs.dropna(subset=["read_region"]).groupby("study").read_region.agg(lambda x: sorted(set(x)))
    s = pd.DataFrame(index=studies.index)
    s["title"] = studies.title
    s["ready"] = s.index.isin(ready)
    s["match_status"] = ["matched" if i in best.index else "probable" if i in probable.index else "possible" if i in maybe else "unmatched" for i in s.index]
    s["confidence"], s["best_paper"], s["papers"] = best.confidence, best.paper_key.combine_first(probable), n
    s["papers"] = s.papers.fillna(0).astype(int)
    s["last_searched"] = a.searched
    s["primers_found"] = primers.map("; ".join)
    s["region_from_primers"] = primers.map(region)
    s["region_from_reads"] = opened.map("; ".join)
    # primers around the whole ITS fit reads from either end of it
    s["primers_fit_reads"] = [None if not isinstance(p, str) or not isinstance(r, str) else p in r.split("; ") or p == "ITS1-5.8S-ITS2" for p, r in zip(s.region_from_primers, s.region_from_reads)]
    for field in ("coordinates", "collection_date"):
        empty = ~s.index.isin(archive[field][1])
        got = values[values.field == field]
        s[f"archive_lacks_{field}"] = empty
        s[f"{field}_found"] = [("each sample" if i in x else "study or site" if i in y else None) for x, y in
                               [(set(got[got.level == "sample"].study), set(got.study))] for i in s.index]

    papers["library_id"] = papers.library_id.astype("string")
    for name, d in (("papers", papers), ("study_papers", links), ("recovered_values", values), ("study_status", s.reset_index())):
        d.to_parquet(out / f"{name}.parquet", index=False)
        if name != "recovered_values":
            d.to_csv(out / f"{name}.csv", index=False)
    diff = values[(values.agrees == "differs") & (values.level == "sample") & values.field.isin(["coordinates", "collection_date"])]
    diff.to_csv(out / "disagreements.csv", index=False)
    r = s[s.ready]
    summary = dict(
        ready_studies=len(r), match_status=r.match_status.value_counts().to_dict(), confidence=r.confidence.value_counts().to_dict(),
        primers_found=int(r.primers_found.notna().sum()), primers_fit_reads=r.primers_fit_reads.value_counts().to_dict(),
        **{f"lacking_{f}": dict(studies=int(r[f"archive_lacks_{f}"].sum()), filled=r[r[f"archive_lacks_{f}"]][f"{f}_found"].value_counts().to_dict()) for f in ("coordinates", "collection_date")},
        all_studies=len(s), all_match_status=s.match_status.value_counts().to_dict(), papers=len(papers),
        values=values.groupby(["field", "level", "agrees"]).size().rename("n").reset_index().values.tolist())
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    print(json.dumps(summary, indent=1, default=str))


if __name__ == "__main__":
    main()
