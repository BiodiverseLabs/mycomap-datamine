"""Read the place and dates out of the papers that made each study's data, and the address of the author to write to.

    python read_papers.py --judged out/judged.parquet --papers out/papers_seen.parquet --raw raw --cache cache --out out --private private

Uses the links that papers/match.py found. Only papers that made the data are read, never those that reused it.
"""
import argparse
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parent.parent / "papers"))
import fulltext  # noqa: E402
from extract import MISLEADING_DATE, SAMPLED, dates_in, sentences  # noqa: E402
from web import Web  # noqa: E402
from whereabouts import Reader  # noqa: E402

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_reader = None


def authors(root):
    """[(name, email)] of the authors a paper says to write to."""
    out, notes = [], {}
    meta = next((n for n in root.iter() if fulltext.local(n) == "article-meta"), None)
    if meta is None:
        return out
    for n in meta.iter():
        if fulltext.local(n) in ("corresp", "fn", "aff") and n.get("id"):
            notes[n.get("id")] = EMAIL.findall("".join(n.itertext()))
    for c in (n for n in meta.iter() if fulltext.local(n) == "contrib"):
        find = lambda k: next((x.text for x in c.iter() if fulltext.local(x) == k), None) or ""
        name = f"{find('given-names')} {find('surname')}".strip()
        mails = EMAIL.findall(" ".join(x.text or "" for x in c.iter() if fulltext.local(x) == "email"))
        for x in c.iter():
            if fulltext.local(x) == "xref":
                mails += notes.get(x.get("rid"), []) if x.get("ref-type") == "corresp" and len(notes.get(x.get("rid"), [])) == 1 else []
        out += [(name, m.lower()) for m in dict.fromkeys(mails)]
    if not out:
        out = [(None, m.lower()) for v in notes.values() for m in v]
    return list(dict.fromkeys(out))


def one(job):
    global _reader
    raw, cache, pmcid, abstract, title = job
    _reader = _reader or Reader(raw)
    web, people, dates = Web(cache), [], []
    paragraphs, full = [("Title", title or ""), ("Abstract", abstract or "")], False
    if isinstance(pmcid, str):
        keys = [k for k, _ in fulltext.files(web, pmcid) if re.search(r"/PMC\d+\.\d+\.xml$", k)]
        body = web.get(fulltext.BUCKET + keys[0], None, "pmc-xml") if keys else None
        if body:
            people, full = authors(ET.fromstring(body)), True
            paragraphs = [("Title", title or ""), *fulltext.article(body)["paragraphs"]]
    for section, text in paragraphs:
        if section != "Abstract":
            for s in sentences(text):
                if SAMPLED.search(s) and not MISLEADING_DATE.search(s) and len(s) < 1200:
                    dates += [(d, s[:400]) for d in dates_in(s)]
    return _reader.paper(paragraphs), dates, people, full


def main():
    ap = argparse.ArgumentParser()
    for name in ("--judged", "--papers", "--raw", "--out", "--private"):
        ap.add_argument(name, required=True)
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    j = pd.read_parquet(a.judged)
    j = j[j.relation == "made the data"]
    p = pd.read_parquet(a.papers).drop_duplicates("paper_id").set_index("paper_id")
    ids = [i for i in j.paper_id.unique() if i in p.index]
    text = lambda v: v if isinstance(v, str) else None
    jobs = [(a.raw, a.cache, text(p.pmcid[i]), text(p.abstract[i]) if "abstract" in p else None, text(p.paper_title[i])) for i in ids]
    rows, people = [], []
    with ProcessPoolExecutor(a.jobs) as pool:
        for i, (place, dates, who, full) in zip(ids, pool.map(one, jobs, chunksize=8)):
            c = place or (None, None, None, None, None, [])
            rows.append(dict(paper_id=i, doi=p.doi[i], full_text_read=full, country=c[0], share=c[1], weight=c[2], words=c[3], sentence=c[4],
                             coordinates="; ".join(f"{x}, {y}" for x, y in dict.fromkeys(s[:2] for s in c[5])) or None,
                             dates="; ".join(sorted({d for d, _ in dates})) or None))
            people += [dict(paper_id=i, name=n, email=m, source="corresponding author") for n, m in who]
    Path(a.private).mkdir(parents=True, exist_ok=True)
    d = pd.DataFrame(rows)
    d.to_parquet(Path(a.out) / "paper_places.parquet", index=False)
    pd.DataFrame(people, columns=["paper_id", "name", "email", "source"]).to_csv(Path(a.private) / "authors.csv", index=False)
    print(len(d), "papers;", int(d.full_text_read.sum()), "read in full;", int(d.country.notna().sum()), "name a country;",
          int(d.coordinates.notna().sum()), "give coordinates;", len({x["paper_id"] for x in people}), "with an address to write to")


if __name__ == "__main__":
    main()
