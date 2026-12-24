"""Look for the papers behind each study. Writes one row per study, paper and way it was found.

    python search.py --studies studies.parquet --out candidates.parquet --cache cache
"""
import argparse
import json
import math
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


def pubmed_links(web, accessions):
    """Papers PubMed ties to a project, usually from the paper's own data statement."""
    ids = {re.sub(r"\D", "", a): a for a in accessions if a.startswith("PRJNA")}
    out = []

    def one(part):
        return web.get(NCBI + "elink.fcgi?" + "&".join(f"id={i}" for i in part), {"dbfrom": "bioproject", "db": "pubmed"}, "bioproject")

    with ThreadPoolExecutor(2) as pool:
        for body in pool.map(one, chunks(sorted(ids), 60)):
            for x in ET.fromstring(body).iter("LinkSet"):
                found = sorted({n.text for n in x.findall("LinkSetDb/Link/Id")})
                if 0 < len(found) <= 15:  # reference projects are tied to thousands
                    out += [dict(bioproject=ids[x.findtext("IdList/Id")], ref=i, ref_type="pubmed", ref_title=None) for i in found]
    return out


def ena_links(web, studies):
    """PubMed links and submission numbers from the study record."""
    links, submissions = [], {}
    def one(part):
        return web.get("https://www.ebi.ac.uk/ena/browser/api/xml/" + ",".join(part), None, "ena")
    parts = list(chunks(sorted(studies), 50))
    try:
        first = one(parts[0]) if parts else None
    except RuntimeError as e:  # this service is sometimes down for hours, and the other searches do not need it
        print("ENA's study records are not answering, so their links are left out:", str(e)[:200], flush=True)
        return links, submissions
    with ThreadPoolExecutor(4) as pool:
        for body in [first] * bool(parts) + list(pool.map(one, parts[1:])):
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


PAPER_TYPES = ("journal-article", "posted-content", "dissertation", "proceedings-article", "book-chapter", "report")
QUOTED_TITLE = re.compile(r"(?:paper|manuscript|article|publication|published|entitled|titled|thesis|dissertation)[^\"\u201c]{0,30}[\"\u201c]([^\"\u201d]{25,300})[\"\u201d]", re.I)


def plain_title(title):
    """A study title without what archives add. JGI files each plate as a study: "Soil from Hopland, California, USA - 13_Bulk"."""
    title = re.sub(r"(,? (?:USA|Mexico|Canada|United States))\s+-\s+.*$", r"\1", title or "")
    return BOILERPLATE.sub(" ", title).strip()


DEPOSITORS = {"PENN STATE": "Pennsylvania State University", "USDA ARS": "Agricultural Research Service", "USDA-ARS": "Agricultural Research Service"}


def institution(center):
    """The depositor's name as papers write it, or None for a sequencing center or a name too short to search."""
    if not isinstance(center, str):
        return None
    center = DEPOSITORS.get(center.strip().upper(), center)
    center = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", center)).strip()
    return None if len(center) < 4 or center.upper() in ("JGI", "USDA", "NCBI") else center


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
    ap.add_argument("--runs", help="runs.parquet, to search by run, experiment and sample numbers too")
    ap.add_argument("--meaning", action="store_true", help="also search OpenAlex by meaning; the free service is rationed, so this can take hours")
    a = ap.parse_args()
    web = Web(a.cache)
    st = pd.read_parquet(a.studies, columns=["study", "bioproject", "title", "abstract", "first_released", "center_name"])
    st = st[st.study.notna()].astype(object).where(lambda d: d.notna(), None)
    project_study = st.dropna(subset=["bioproject"]).groupby("bioproject").study.apply(list).to_dict()

    background = ThreadPoolExecutor(1)
    projects = background.submit(bioproject_links, web, set(project_study))
    tied = background.submit(pubmed_links, web, set(project_study))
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

    def openalex_by_meaning():
        """Finds papers that say the same thing in other words. The service rations it, so it runs alone and gives up quietly."""
        out = []
        for s in st.itertuples():
            text = re.sub(r"[^\w\s.-]", " ", f"{plain_title(s.title)}. {s.abstract or ''}")[:900]
            if len(text) < 25:
                continue
            try:
                n, hits = openalex(web, {"search.semantic": text}, 15)
            except RuntimeError as e:
                failed.append((s.study, str(e)[:200]))
                continue
            out += [dict(study=s.study, found_by="similar words", ref=None, hits=n, **h) for h in hits]
        return out

    def crossref(s):
        """Crossref has titles but few abstracts, so OpenAlex is asked for the papers it names."""
        text = f"{plain_title(s.title)} {(s.abstract or '')[:200]}".strip()
        if len(text) < 25:
            return []
        try:
            body = web.get("https://api.crossref.org/works", {"query.bibliographic": text, "rows": 10, "select": "DOI,type"}, "crossref")
            dois = [w["DOI"].lower() for w in json.loads(body)["message"]["items"] if w.get("type") in PAPER_TYPES and not re.search(r"[|,\s]", w["DOI"])]
            n, hits = openalex(web, {"filter": "doi:" + "|".join(dois)}, 25) if dois else (0, [])
        except RuntimeError as e:
            failed.append((s.study, str(e)[:200]))
            return []
        return [dict(study=s.study, found_by="similar words", ref=None, hits=n, **h) for h in hits]

    def by_quoted_title(s):
        out = []
        for title in QUOTED_TITLE.findall(s.abstract or ""):
            title = re.sub(r'["\\]', " ", title).strip(" .")
            if len(title.split()) >= 5:
                hits = epmc(web, f'TITLE:"{title}"', 3)[1] + openalex(web, {"filter": "title.search:" + re.sub(r"[^\w\s-]+", " ", title)}, 3)[1]
                out += [dict(study=s.study, found_by="title quoted in the study record", ref=title, hits=len(hits), **h) for h in hits]
        return out

    def openalex_by_institution(s):
        """Papers on the subject by people at the institution that deposited the data."""
        place = institution(getattr(s, "center_name", None))
        count = Counter(words(s.title) * 2 + words(s.abstract))
        key = sorted(count, key=lambda w: -min(count[w], 3) / (1 + math.log(1 + common[w])))[:8]
        if not place or len(key) < 2:
            return []
        released = pd.Timestamp(s.first_released)
        dates = f"from_publication_date:{(released - pd.DateOffset(years=2)).date()},to_publication_date:{(released + pd.DateOffset(years=6)).date()}"
        subject = "(fungal OR fungi OR microbial OR microbiome OR mycobiome OR mycorrhizal)"
        try:
            n, hits = openalex(web, {"filter": f'raw_affiliation_strings.search:"{place}",title_and_abstract.search:({" OR ".join(key)}) AND {subject},{dates}'}, 15)
        except RuntimeError as e:
            failed.append((s.study, str(e)[:200]))
            return []
        return [dict(study=s.study, found_by="similar words, same institution", ref=None, hits=n, **h) for h in hits]

    def by_run_number(s):
        """Papers often give only the first and last run or sample."""
        ids = own_numbers.get(s.study)
        if not ids:
            return []
        n, hits = epmc(web, " OR ".join(f'"{x}"' for x in ids), 50)
        return [dict(study=s.study, found_by="paper names a run or sample number", ref=" ".join(ids), hits=n, **h) for h in hits]

    own_numbers = {}
    if a.runs:
        runs = pd.read_parquet(a.runs, columns=["study", "run", "experiment", "biosample"])
        for study, g in runs[runs.study.isin(st.study)].groupby("study"):
            own_numbers[study] = sorted({v for c in ("run", "experiment", "biosample") for v in (g[c].dropna().min(), g[c].dropna().max()) if isinstance(v, str)})

    failed = []
    common = Counter(w for t in st.abstract for w in set(words(t)))
    rows = []
    meaning = ThreadPoolExecutor(1).submit(openalex_by_meaning) if a.meaning else None
    with ThreadPoolExecutor(10) as pool:
        for job in (by_accession, by_title, openalex_by_accession, openalex_by_topic, openalex_by_institution, by_quoted_title, by_run_number, crossref):
            for got in pool.map(job, list(st.itertuples())):
                rows += got
            print(job.__name__, len(rows), flush=True)
        listed = [dict(found_by="listed on study record", **x) for x in links]
        for x in projects.result():
            for s in project_study.get(x.pop("bioproject"), []):
                listed.append(dict(study=s, found_by="listed on BioProject", **x))
        for x in tied.result():
            for s in project_study.get(x.pop("bioproject"), []):
                listed.append(dict(study=s, found_by="PubMed ties it to the study's number", **x))
        for got in pool.map(resolve, listed):
            rows += got
        print(len(listed), "listed links", len(rows), flush=True)
        if meaning:
            rows += meaning.result()
            print("openalex_by_meaning", len(rows), flush=True)
    print(len(failed), "searches got no answer and can be retried by running this again", failed[:3])
    pd.DataFrame(rows).to_parquet(a.out, index=False)


if __name__ == "__main__":
    main()
