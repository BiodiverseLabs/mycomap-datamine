"""Look for the papers behind each study. Writes one row per study, paper and way it was found.

    python search.py --studies studies.parquet --out candidates.parquet --cache cache
"""
import argparse
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from web import Web

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
WORD = re.compile(r"[a-z][a-z-]{3,}")
STOP = set("""with from that this were their have been into using used under between among study data raw sequence sequences
reads sequencing amplicon metagenome microbiome fungal fungi bacterial community communities analysis project targeted locus
loci environmental sample samples soil microbial across during after effect effects response responses which these different
based other both more most than also through""".split())


def chunks(xs, n):
    for i in range(0, len(xs), n):
        yield xs[i : i + n]


def bioproject_links(web, accessions):
    """Publications the submitters listed on the BioProject page."""
    ids = [re.sub(r"\D", "", a) for a in sorted(accessions) if a.startswith("PRJNA")]
    # PRJDB and PRJEB projects have other internal numbers, so they need a search first
    for a in sorted(a for a in accessions if not a.startswith("PRJNA")):
        found = web.get(NCBI + "esearch.fcgi", {"db": "bioproject", "term": f"{a}[Project Accession]"}, "bioproject")
        hit = ET.fromstring(found).findall(".//IdList/Id")
        if len(hit) == 1:
            ids.append(hit[0].text)

    def one(part):
        return web.get(NCBI + "efetch.fcgi", {"db": "bioproject", "id": ",".join(part)}, "bioproject")

    out = []
    with ThreadPoolExecutor(3) as pool:
        for body in pool.map(one, chunks(ids, 50)):
            for doc in ET.fromstring(body).iter("DocumentSummary"):
                node = doc.find(".//ProjectID/ArchiveID")
                if node is None:
                    continue
                for pub in doc.iter("Publication"):
                    out.append(dict(
                        bioproject=node.get("accession"), ref=(pub.get("id") or "").strip(),
                        ref_type=(pub.findtext("DbType") or "").strip(), ref_title=pub.findtext("StructuredCitation/Title")))
    return out


def ena_links(web, studies):
    """PubMed links and submission numbers from the study record."""
    links, submissions = [], {}
    def one(part):
        return web.get("https://www.ebi.ac.uk/ena/browser/api/xml/" + ",".join(part), None, "ena")
    with ThreadPoolExecutor(4) as pool:
        for body in pool.map(one, chunks(sorted(studies), 50)):
            for s in ET.fromstring(body).iter("STUDY"):
                acc = s.get("accession")
                for x in s.iter("XREF_LINK"):
                    db, value = (x.findtext("DB") or "").lower(), (x.findtext("ID") or "").strip()
                    if db == "pubmed":
                        links.append(dict(study=acc, ref=value, ref_type="pubmed", ref_title=None))
                    elif db == "ena-submission":
                        submissions[acc] = value
    return links, submissions


def epmc(web, query, size=25):
    body = web.get(EPMC, {"query": query, "format": "json", "resultType": "core", "pageSize": size}, "epmc")
    got = json.loads(body)
    return got["hitCount"], [paper(p) for p in got["resultList"]["result"]]


def paper(p):
    full = {u.get("documentStyle") for u in p.get("fullTextUrlList", {}).get("fullTextUrl", [])}
    return dict(
        paper_id=f"{p['source']}:{p['id']}", pmid=p.get("pmid"), pmcid=p.get("pmcid"),
        doi=(p.get("doi") or "").lower() or None, paper_title=re.sub(r"<[^>]+>", "", p.get("title") or ""),
        authors=p.get("authorString"), journal=p.get("journalInfo", {}).get("journal", {}).get("title"),
        published=p.get("firstPublicationDate"), source=p["source"], open_access=p.get("isOpenAccess") == "Y",
        in_epmc=p.get("inEPMC") == "Y", pub_types="; ".join(p.get("pubTypeList", {}).get("pubType", [])),
        abstract=re.sub(r"<[^>]+>", " ", p.get("abstractText") or ""),
        affiliations=" | ".join(sorted({
            a["affiliation"] for w in p.get("authorList", {}).get("author", [])
            for a in w.get("authorAffiliationDetailsList", {}).get("authorAffiliation", []) if a.get("affiliation")}))[:4000],
        has_html=bool(full))


def openalex(web, params, size=15):
    """OpenAlex also covers subscription journals, and can search the text of many papers it cannot show."""
    body = web.get("https://api.openalex.org/works", {
        **params, "per-page": size,
        "select": "id,doi,ids,display_name,publication_date,type,primary_location,authorships,abstract_inverted_index,open_access"}, "openalex")
    got = json.loads(body)
    out = []
    for w in got["results"]:
        ids, place = w.get("ids") or {}, (w.get("primary_location") or {}).get("source") or {}
        order = sorted((i, word) for word, at in (w.get("abstract_inverted_index") or {}).items() for i in at)
        pmcid = re.search(r"\d+$", ids.get("pmcid") or "")
        doi = re.sub(r"^https?://doi.org/", "", (w.get("doi") or "").lower()) or None
        out.append(dict(
            paper_id="OA:" + w["id"].rsplit("/", 1)[-1], pmid=(ids.get("pmid") or "").rsplit("/", 1)[-1] or None,
            pmcid="PMC" + pmcid.group(0) if pmcid else None, doi=doi, paper_title=re.sub(r"<[^>]+>", "", w.get("display_name") or ""),
            authors=", ".join(a["author"]["display_name"] or "" for a in (w.get("authorships") or [])[:30]),
            journal=place.get("display_name"), published=w.get("publication_date"), source="OpenAlex",
            open_access=(w.get("open_access") or {}).get("is_oa"), pub_types=w.get("type"),
            abstract=" ".join(word for _, word in order)))
    return got["meta"]["count"], out


BOILERPLATE = re.compile(
    r"raw (?:sequence|sequencing) reads|targeted loci(?: environmental)?|targeted locus(?: \(loci\))?|random survey|metagenome$|^\s*\w+ metagenome\b"
    r"|amplicon (?:data|sequences|sequencing)|\b(?:16S|18S|ITS[12]?)(?: rRNA)?\b", re.I)


def words(text):
    seen = []
    for w in WORD.findall((text or "").lower()):
        if w not in STOP and w not in seen:
            seen.append(w)
    return seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--studies", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default="cache")
    a = ap.parse_args()
    web = Web(a.cache)
    st = pd.read_parquet(a.studies, columns=["study", "bioproject", "title", "abstract", "first_released"])
    st = st[st.study.notna()].astype(object).where(lambda d: d.notna(), None)
    project_study = st.dropna(subset=["bioproject"]).groupby("bioproject").study.apply(list).to_dict()

    background = ThreadPoolExecutor(1)
    projects = background.submit(bioproject_links, web, set(project_study))
    links, submissions = ena_links(web, set(st.study))
    print(len(submissions), "submission numbers", flush=True)

    def resolve(x):
        ref = x["ref"]
        doi = re.search(r"10\.\d{4,}/\S+", ref)
        if doi:
            hits = epmc(web, f'DOI:"{doi.group(0)}"')[1]
        elif re.fullmatch(r"PMC\d+", ref):
            hits = epmc(web, f"PMCID:{ref}")[1]
        elif re.fullmatch(r"\d{5,9}", ref):
            hits = epmc(web, f"EXT_ID:{ref} AND SRC:MED")[1]
        elif x["ref_title"]:
            hits = epmc(web, 'TITLE:"%s"' % x["ref_title"].replace('"', " ").strip(" ."))[1]
        else:
            hits = []
        hits = hits[:1] or [dict(paper_id=None, doi=doi.group(0).lower() if doi else None, paper_title=x["ref_title"])]
        return [dict(study=x["study"], found_by=x["found_by"], ref=ref, hits=1, **h) for h in hits]

    def by_accession(s):
        numbers = [x for x in (s.bioproject, s.study, submissions.get(s.study)) if isinstance(x, str)]
        n, hits = epmc(web, " OR ".join(f'"{x}"' for x in numbers), 50)
        return [dict(study=s.study, found_by="paper names the study's number", ref=" ".join(numbers), hits=n, **h) for h in hits]

    def by_title(s):
        out = []
        title = re.sub(r'["\\]', " ", s.title or "").strip(" .")
        year = pd.Timestamp(s.first_released).year
        if len(title.split()) >= 5:
            n, hits = epmc(web, f'TITLE:"{title}"', 5)
            out += [dict(study=s.study, found_by="same title", ref=title, hits=n, **h) for h in hits]
        if not out:
            key = words(title)[:12]
            extra = [w for w in words(s.abstract) if w not in key][: max(4, 14 - len(key))]
            if len(key) + len(extra) >= 5:
                q = "TITLE_ABS:(%s) AND FIRST_PDATE:[%d-01-01 TO %d-12-31]" % (" OR ".join(key + extra), year - 4, year + 8)
                n, hits = epmc(web, q, 10)
                out += [dict(study=s.study, found_by="similar words", ref=None, hits=n, **h) for h in hits]
        return out

    def openalex_by_accession(s):
        numbers = [x for x in (s.bioproject, s.study) if isinstance(x, str)]
        n, hits = openalex(web, {"filter": "fulltext.search:" + " OR ".join(numbers)}, 25)
        return [dict(study=s.study, found_by="paper names the study's number (OpenAlex)", ref=" ".join(numbers), hits=n, **h) for h in hits]

    def openalex_by_topic(s):
        out, year = [], pd.Timestamp(s.first_released).year
        dates = f"from_publication_date:{year - 4}-01-01,to_publication_date:{year + 8}-12-31"
        clean = lambda t: re.sub(r"[^\w\s-]+", " ", t)
        title = clean(BOILERPLATE.sub(" ", s.title or "")).split()
        if len(title) >= 3:
            n, hits = openalex(web, {"search": " ".join(title[:30]), "filter": dates})
            out += [dict(study=s.study, found_by="similar words", ref=None, hits=n, **h) for h in hits]
        key = words(BOILERPLATE.sub(" ", s.title or ""))[:5]
        # the words that set this study apart from the others say most about its paper
        key += sorted((w for w in words(s.abstract) if w not in key and common[w] > 1), key=common.get)[: 10 - len(key)]
        if len(key) >= 4:
            try:
                n, hits = openalex(web, {"filter": f"title_and_abstract.search:({' OR '.join(key)}) AND (fungi OR fungal OR microbial OR microbiome OR mycorrhizal),{dates}"})
            except RuntimeError as e:
                failed.append((s.study, str(e)[:200]))
                return out
            out += [dict(study=s.study, found_by="similar words", ref=None, hits=n, **h) for h in hits]
        return out

    failed = []
    common = Counter(w for t in st.abstract for w in set(words(t)))
    rows = []
    with ThreadPoolExecutor(10) as pool:
        for job in (by_accession, by_title, openalex_by_accession, openalex_by_topic):
            for got in pool.map(job, list(st.itertuples())):
                rows += got
            print(job.__name__, len(rows), flush=True)
        listed = [dict(found_by="listed on study record", **x) for x in links]
        for x in projects.result():
            for s in project_study.get(x.pop("bioproject"), []):
                listed.append(dict(study=s, found_by="listed on BioProject", **x))
        for got in pool.map(resolve, listed):
            rows += got
        print(len(listed), "listed links", len(rows), flush=True)
    print(len(failed), "searches got no answer and can be retried by running this again", failed[:3])
    pd.DataFrame(rows).to_parquet(a.out, index=False)


if __name__ == "__main__":
    main()
