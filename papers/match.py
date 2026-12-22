"""Decide how each candidate paper relates to a study: it made the data, reused it, or we cannot tell.

    python match.py --studies studies.parquet --candidates candidates.parquet --cache cache --out out
"""
import argparse
import math
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

import fulltext
from search import words
from web import Web

NUMBER = re.compile(r"\b(?:PRJ(?:NA|EB|DB)\d+|[SED]RP\d{5,}|[SED]RA\d{5,})\b")
HERE = Path(__file__).resolve().parent
READ = "read side by side: the paper describes the same work as the study record"
WORDING = ("similar words", "similar words, same institution", "similar words; similar words, same institution")
ANY_NUMBER = re.compile(r"\b(?:PRJ(?:NA|EB|DB)\d+|[SED]R[APRXS]\d{5,}|SAM(?:N|EA|D)\d+)\b")
RANGE = re.compile(r"\b([SED]R[RXS]|SAM(?:N|EA|D))(\d{5,})\s*(?:-|to|through|:|–)\s*(?:[SED]R[RXS]|SAM(?:N|EA|D))?(\d{5,})\b")
MADE = re.compile(
    r"deposit|submitted|submission|(?:been|were|was|are|is|made) (?:\w+ )?(?:available|archived|uploaded|lodged|stored|accessible)"
    r"|can be (?:found|accessed)|(?:found|available|accessible|archived|accessioned|uploaded) (?:at|in|on|from|through|under|via|with|to)"
    r"|data availability|availability of data|accession numbers?|our (?:raw |sequenc)|generated (?:in|for|during) this", re.I)
REUSED = re.compile(
    r"download|obtained from|retrieved|re-?analy[sz]|previously (?:published|reported|described|generated|sequenced|deposited)|publicly available (?:data|sequenc)"
    r"|public(?:ly)? (?:data ?set|data ?base)|meta-?analys|existing data|data ?sets? from|published (?:data|stud)|data from .{0,40}et al|were acquired from|collected from (?:the )?(?:NCBI|SRA)|harvested raw", re.I)
SURVEY = re.compile(r"meta-?analys|database|\breview\b|benchmark|pipeline|atlas of|correction", re.I)
OWN = re.compile(r"(?:obtained|retrieved|published) (?:from|in|for|during) (?:this|the present|the current|our) (?:study|work|paper|article)|downloaded from the (?:journal|publisher)", re.I)
PAPER_SOURCES = ("MED", "PMC", "AGR", "CBA", "PPR", "ETH", "OpenAlex")
NOT_PAPERS = ("dataset", "peer-review", "paratext", "component", "erratum", "supplementary-materials", "editorial", "grant", "retraction")


def vector(text, idf):
    c = Counter(words(text) and re.findall(r"[a-z][a-z-]{3,}", (text or "").lower()))
    v = {w: (1 + math.log(n)) * idf.get(w, 9.0) for w, n in c.items()}
    size = math.sqrt(sum(x * x for x in v.values())) or 1
    return {w: x / size for w, x in v.items()}


def cosine(a, b):
    if len(b) < len(a):
        a, b = b, a
    return sum(x * b.get(w, 0) for w, x in a.items())


def norm(title):
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip() if isinstance(title, str) else ""


def covered(text, numbers):
    """Study numbers inside a range the text gives, such as SRR100-SRR200."""
    out = set()
    for kind, first, last in RANGE.findall(text):
        if len(first) == len(last) and 0 < int(last) - int(first) < 5000:
            out |= {n for n in numbers if n.startswith(kind) and n[len(kind):].isdigit() and int(first) <= int(n[len(kind):]) <= int(last)}
    return out


def mentions(paragraphs, numbers):
    """Sentences that name one of the study's numbers, how many projects the paper names, and the projects it says it deposited."""
    found, others, deposited = [], set(), set()
    for section, text in paragraphs:
        seen = set(ANY_NUMBER.findall(text))
        if not seen:
            continue
        projects = set(NUMBER.findall(text))
        others |= {n for n in projects if n.startswith("PRJ")} or projects
        own = bool(seen & numbers or covered(text, numbers))
        for sentence in re.split(r"(?<=[a-z0-9)\]]\.)\s+(?=[A-Z])", text):
            if own and (set(ANY_NUMBER.findall(sentence)) & numbers or covered(sentence, numbers)):
                found.append((section, sentence))
            if MADE.search(sentence + " " + section) and not REUSED.search(OWN.sub(" ", sentence)):
                deposited |= set(re.findall(r"\bPRJ(?:NA|EB|DB)\d+\b", sentence))
    return found, len(others), deposited


def beside(project, deposited, reach=100):
    """A project registered within a few numbers of this one, as happens when a group files its 16S and ITS data together."""
    if not isinstance(project, str):
        return None
    kind, n = re.match(r"([A-Z]+)(\d+)", project).groups()
    close = [d for d in deposited if d.startswith(kind) and d != project and abs(int(d[len(kind):]) - int(n)) <= reach]
    return min(close, key=lambda d: abs(int(d[len(kind):]) - int(n))) if close else None


def read_paper(web, pmcid):
    """Parsed article, or None when it is not open access."""
    if not isinstance(pmcid, str):
        return None
    keys = [k for k, _ in fulltext.files(web, pmcid) if re.search(r"/PMC\d+\.\d+\.xml$", k)]
    if not keys:
        return None
    body = web.get(fulltext.BUCKET + keys[0], None, "pmc-xml")
    return fulltext.article(body) if body else None


def judge(row):
    """(relation, confidence, reason) from the evidence in one row."""
    listed = "listed" in row.found_by
    exact = row.title_same
    gap = row.years_after_release
    if row.is_mention_checked and row.sentence:
        made, reused = bool(MADE.search(row.sentence + " " + row.section)), bool(REUSED.search(OWN.sub(" ", row.sentence)))
        alike = row.similarity >= 0.35 or exact or listed
        if reused and not alike:
            return "reused the data", "high" if row.projects_named > 2 else "medium", "sentence describes data taken from elsewhere"
        if row.projects_named > 8 and not alike:
            return "reused the data", "medium", f"names {row.projects_named} projects and does not resemble the study"
        if listed or exact:
            return "made the data", "high", "names the number, and the submitter listed it or the title is the same"
        if made and (row.similarity >= 0.2 or row.projects_named <= 3) and not reused:
            return "made the data", "high" if row.similarity >= 0.2 else "medium", "sentence says the data were deposited"
        if alike:
            return "made the data", "medium", "names the number and resembles the study"
        return "unclear", "low", "names the number, role not clear"
    if "quoted" in row.found_by and row.quote_same:
        return "made the data", "high", "the study record quotes this paper's title"
    if listed:
        return "made the data", "high" if row.similarity >= 0.1 or exact else "medium", "submitter listed it on the archive record"
    if "ties it" in row.found_by and row.similarity >= 0.15 and gap >= -1.5:
        return "made the data", "medium", "PubMed ties the paper to the study's number, and it is on the same subject"
    if exact:
        return "made the data", "high" if len(norm(row.study_title).split()) >= 8 else "medium", "same title as the study"
    if "number" in row.found_by:
        if row.similarity >= 0.35:
            return "made the data", "medium", "search says it names the number (text not open to check), and it resembles the study"
        if row.first_to_name and -1.5 <= gap <= 4 and not SURVEY.search(row.paper_title or ""):
            return "made the data", "medium", "first paper found to name the number, soon after release (text not open to check)"
        return "unclear", "low", "search says it names the number, text not open to check"
    if isinstance(row.neighbor, str) and row.similarity >= 0.2:
        return "made the data", "medium", f"the paper deposited {row.neighbor}, registered beside this study, on the same subject"
    # tested on studies whose paper is known: these cut-offs mostly picked the right paper, the looser ones about half the time
    if row.closest_here and row.similarity >= 0.3 and row.lead_here >= 0.05 and not row.deposited_elsewhere:
        return "probably made the data", "low", "closest wording among papers from the institution that deposited the data"
    if row.closest and row.similarity >= 0.3 and row.deposited_elsewhere:
        return "unclear", "low", "closest wording, but the paper gives other numbers for its data"
    if row.closest and row.similarity >= 0.35 and row.lead >= 0.1 and gap >= -1:
        return "probably made the data", "low", "closest wording of all candidates, by a clear margin"
    if row.closest and row.similarity >= 0.3:
        return "unclear", "low", "closest wording, but not by a clear margin"
    return "unclear", "low", "only similar wording"


def paper_key(paper_id, doi, pmid):
    """DOI, else PubMed number, else the index's own number. A missing value arrives as None or NaN."""
    if isinstance(doi, str) and doi:
        return doi
    if isinstance(pmid, str) and pmid:
        return "pmid:" + pmid
    source, number = paper_id.split(":", 1)
    return ("openalex:" if source == "OA" else f"europepmc:{source}:") + number


def one_id_per_paper(c):
    """Europe PMC and OpenAlex list the same papers. Keep one identity, chosen by DOI, then by title and year."""
    c = c.assign(rank=c.source.map({"MED": 0, "PMC": 1, "AGR": 2, "PPR": 2, "OpenAlex": 3}).fillna(2), length=c.abstract.str.len())
    p = c.sort_values(["rank", "length"], ascending=[True, False]).drop_duplicates("paper_id").set_index("paper_id")
    for col in ("doi", "pmid"):
        first = p[p[col].notna()].reset_index().drop_duplicates(col).set_index(col).paper_id
        c["paper_id"] = c.paper_id.map(lambda i: first.get(p[col].get(i), i))
        p = p[p.index.isin(c.paper_id)]
    long = p[p.paper_title.map(norm).str.split().str.len() >= 6]
    label = long.paper_title.map(norm) + " " + long.published.fillna("").astype(str).str[:4]
    keep = pd.Series(label.index, index=label.values).groupby(level=0).first()
    same = {i: keep[t] for i, t in label.items()}
    c["paper_id"] = c.paper_id.map(lambda i: same.get(i, i))
    # fill what one index lacks from the other
    full = c.sort_values(["rank", "length"], ascending=[True, False]).groupby("paper_id")[
        ["pmid", "pmcid", "doi", "paper_title", "authors", "journal", "published", "pub_types", "open_access"]].first()
    full["abstract"] = c.sort_values("length", ascending=False).groupby("paper_id").abstract.first()
    return c, full


def sisters(studies, samples):
    """[(study, sister, why)]: studies filed from the same samples, or with the same long description."""
    out = []
    owner = {}
    for study, ids in samples.items():
        for i in ids:
            owner.setdefault(i, set()).add(study)
    shared = Counter((a, b) for group in owner.values() if 1 < len(group) < 20 for a in group for b in group if a != b)
    out += [(a, b, "same samples") for (a, b), n in shared.items() if n >= 3 and n >= 0.3 * min(len(samples[a]), len(samples[b]))]
    text = studies.abstract.dropna().map(norm)
    text = text[text.str.len() >= 150]
    for _, group in text.groupby(text):
        if 1 < len(group) <= 20:
            out += [(a, b, "same description") for a in group.index for b in group.index if a != b]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--studies", required=True)
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--runs", help="runs.parquet, to recognize run, experiment and sample numbers in papers")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    web = Web(a.cache)
    st = pd.read_parquet(a.studies).dropna(subset=["study"]).set_index("study")
    c = pd.read_parquet(a.candidates)
    c = c[c.paper_id.notna() & c.source.isin(PAPER_SOURCES) & ~c.pub_types.isin(NOT_PAPERS)].copy()
    c = c[~c.paper_title.fillna("").str.contains(r"^(?:full issue|front matter|back matter|table of contents|issue information|abstracts?\b|correction|corrigendum|erratum|review for|decision letter|author response)", case=False)]
    quoted = c[c.found_by.str.contains("quoted")].groupby("study").ref.agg(lambda x: {norm(t) for t in x}).to_dict()
    c, papers = one_id_per_paper(c)
    own, biosamples = {}, {}
    if a.runs:
        runs = pd.read_parquet(a.runs, columns=["study", "run", "experiment", "biosample"])
        for col in ("run", "experiment", "biosample"):
            for study, v in runs.dropna(subset=["study", col]).groupby("study")[col]:
                own.setdefault(study, set()).update(v)
                if col == "biosample":
                    biosamples[study] = set(v)

    texts = [f"{t} {b}" for t, b in zip(st.title.fillna(""), st.abstract.fillna(""))]
    texts += [f"{t} {b}" for t, b in zip(papers.paper_title.fillna(""), papers.abstract.fillna(""))]
    df = Counter(w for t in texts for w in set(re.findall(r"[a-z][a-z-]{3,}", t.lower())))
    idf = {w: math.log(len(texts) / n) for w, n in df.items()}
    sv = {s: vector(t, idf) for s, t in zip(st.index, texts)}
    pv = {p: vector(t, idf) for p, t in zip(papers.index, texts[len(st):])}

    g = c.groupby(["study", "paper_id"]).agg(
        found_by=("found_by", lambda x: "; ".join(sorted(set(x)))),
        numbers=("ref", lambda x: " ".join(ANY_NUMBER.findall(" ".join(v for v in x if isinstance(v, str)))))).reset_index()
    g["study_title"] = g.study.map(st.title)
    g["paper_title"] = g.paper_id.map(papers.paper_title)
    g["similarity"] = [round(cosine(sv[s], pv[p]), 3) for s, p in zip(g.study, g.paper_id)]
    g["title_same"] = [norm(x) == norm(y) and len(norm(x).split()) >= 5 for x, y in zip(g.study_title, g.paper_title)]
    released = pd.to_datetime(g.study.map(st.first_released))
    g["years_after_release"] = ((pd.to_datetime(g.paper_id.map(papers.published)) - released).dt.days / 365.25).round(2)
    named = g[g.found_by.str.contains("number")]
    g["first_to_name"] = g.index.isin(named.sort_values("years_after_release").drop_duplicates("study").index)
    near = g[g.years_after_release.between(-2, 6)].sort_values("similarity", ascending=False)
    top, second = near.groupby("study").head(1), near.groupby("study").nth(1).set_index("study").similarity
    g["closest"] = g.index.isin(top.index)
    g["lead"] = (g.similarity - g.study.map(second).fillna(0)).round(3)
    here = g[g.found_by.str.contains("same institution") & g.years_after_release.between(-2, 6)].sort_values("similarity", ascending=False)
    second = here.groupby("study").nth(1).set_index("study").similarity
    g["closest_here"] = g.index.isin(here.groupby("study").head(1).index)
    g["lead_here"] = (g.similarity - g.study.map(second).fillna(0)).round(3)
    # similar wording alone is only worth reading when it is very close
    g = g[(~g.found_by.isin(WORDING)) | (g.similarity >= 0.1)].reset_index(drop=True)

    g["quote_same"] = [("quoted" in f) and norm(t) in quoted.get(s, set()) for f, t, s in zip(g.found_by, g.paper_title, g.study)]
    # the closest few by wording are read too, since a paper may give its number in a form no index picks up
    g["place"] = g.groupby("study").similarity.rank(ascending=False, method="first")
    look = (~g.found_by.isin(WORDING)) | ((g.place <= 4) & (g.similarity >= 0.2))
    need = list(g[look].paper_id.unique())
    with ThreadPoolExecutor(16) as pool:
        text = dict(zip(need, pool.map(lambda p: read_paper(web, papers.pmcid[p]), need)))
    print(len(need), "papers,", sum(v is not None for v in text.values()), "readable", flush=True)

    rows = []
    for r in g.itertuples():
        art = text.get(r.paper_id)
        project = st.bioproject.get(r.study)
        numbers = set(r.numbers.split()) | own.get(r.study, set()) | {r.study} | ({project} if isinstance(project, str) else set())
        sentences, named, deposited = mentions(art["paragraphs"], numbers) if art else ([], 0, set())
        # a data statement says more than a table caption, so prefer sentences with a verb of either kind
        sentences.sort(key=lambda x: -(bool(MADE.search(x[1])) + bool(REUSED.search(x[1]))))
        rows.append(dict(
            is_mention_checked=art is not None, section=sentences[0][0] if sentences else "",
            sentence=sentences[0][1][:600] if sentences else "", projects_named=named,
            neighbor=beside(project, deposited), deposited_elsewhere=bool(deposited) and not sentences))
    g = pd.concat([g, pd.DataFrame(rows)], axis=1)
    g[["relation", "confidence", "reason"]] = [judge(r) for r in g.itertuples()]
    # links chosen by reading the study record beside the paper's title and abstract
    chosen = {}
    for r in pd.read_csv(HERE / "reviewed.csv").itertuples():
        # an index may give the same paper another number, so its title counts too
        chosen[r.study, r.paper_key.lower()] = chosen[r.study, norm(r.paper_title)] = r.relation
    for i, study, p in zip(g.index, g.study, g.paper_id):
        relation = chosen.get((study, paper_key(p, papers.doi[p], papers.pmid[p]).lower())) or chosen.get((study, norm(papers.paper_title[p])))
        if relation and g.at[i, "relation"] != "made the data":
            if relation == "not its paper":
                g.loc[i, ["relation", "confidence", "reason"]] = ["unclear", "low", "read side by side: a different work"]
                continue
            made = relation == "made the data"
            g.loc[i, ["relation", "confidence", "reason", "found_by"]] = [relation, "medium" if made else "low", READ if made else READ + ", less surely", "read and chosen"]
    # a study without a firm match takes the papers of a sister study
    firm = g[(g.relation == "made the data") & ~g.reason.str.startswith("closest")]
    has, by_study, extra = set(firm.study), {k: v for k, v in firm.groupby("study")}, []
    samples = {k: v for k, v in biosamples.items() if k in st.index}
    for study, sister, why in sisters(st, samples):
        if study not in has and sister in has:
            extra.append(by_study[sister].assign(study=study, study_title=st.title.get(study), found_by="sister study", confidence="medium",
                                                 reason=f"{sister}, filed from the {why}, is matched to this paper", section="", sentence=""))
    if extra:
        extra = pd.concat(extra).drop_duplicates(["study", "paper_id"])
        taken = set(zip(extra.study, extra.paper_id))
        g = pd.concat([g[[k not in taken for k in zip(g.study, g.paper_id)]], extra], ignore_index=True)
    # wording is the weakest evidence, so it only counts where nothing better was found
    strong = set(g[(g.relation == "made the data") & (~g.found_by.isin(WORDING))].study)
    weak = g.study.isin(strong) & (g.found_by.isin(WORDING))
    g.loc[weak, ["relation", "confidence", "reason"]] = ["unclear", "low", "only similar wording, and a better match exists"]
    out = Path(a.out)
    out.mkdir(exist_ok=True)
    g[(~g.found_by.isin(WORDING)) | (g.relation != "unclear") | (g.closest & (g.similarity >= 0.3))].to_parquet(out / "judged.parquet", index=False)
    g.to_parquet(out / "pairs_all.parquet", index=False)
    papers.reset_index().to_parquet(out / "papers_seen.parquet", index=False)
    print(g.groupby(["relation", "confidence"]).agg(pairs=("study", "size"), studies=("study", "nunique")))


if __name__ == "__main__":
    main()
