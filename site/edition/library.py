"""Ask MycoMap Library which of the live edition's papers it holds, and save the answers for the site.

    python library.py EDITION ANSWERS_FILE [LOOKUP_URL]

The papers are those of the studies and those that GenBank's records name. Library only answers a question here; nothing is written
to it. Two files come of it, beside the editions, because an edition never changes. The site reads each again when it changes
(server/src/library.rs):

    ANSWERS_FILE            {"asked": time, "works": {DOI or "pmid:" and a PubMed number: Library's number for the paper}}
    library-studies.json    in the same folder, the other way round, for Library's own pages: the studies whose confirmed paper each of its
                            works is. Anyone can read it at /data/library-studies.json

If anything goes wrong both files stay as they were, so the links people have keep working.
"""
import contextlib
import datetime
import gzip
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import urllib.request

LOOKUP = "https://library.mycomap.org/api/works/lookup"
MOST_ASKED = 500  # Library refuses more in one request
# Losing this many at once is more likely a fault in Library than papers taken out of it.
SMALLEST_SHARE = 0.5
STUDIES = "library-studies.json"
SHOWN = ("id", "title", "samples", "places", "released", "sampled")
# Library's name also has an IPv6 address, which did not answer on 2027-01-01. Each request waited a full minute on it before the one that does.
SECONDS_TO_CONNECT = 3
LONGEST = 200  # what a submitter typed in place of a DOI can hold anything


def read(path):
    return contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True))


def papers(edition):
    """The papers on the pages of each study: {study: [paper, ...]}."""
    with read(f"{os.path.realpath(edition)}/datamine.sqlite") as db:
        return {study: json.loads(facts)["papers"] for study, facts in db.execute("select id, facts from study")}


def ids_of(doi, pubmed):
    """What Library is asked about a paper of GenBank. server/src/library.rs looks for the same."""
    if doi and doi.startswith("10.") and len(doi) <= LONGEST:
        yield doi
    if pubmed and str(pubmed).isdecimal():
        yield f"pmid:{pubmed}"


def genbank_papers(edition):
    """The DOIs and PubMed numbers that GenBank's records and bulk sets give. Many thousands of records can share one.

    The records are read from the table to download, because reading all of genbank.sqlite takes far more from the disk."""
    folder, ids = os.path.realpath(edition), set()
    table, sets = f"{folder}/downloads/genbank-records.tsv.gz", f"{folder}/genbank-sets.sqlite"
    if os.path.exists(table):
        with gzip.open(table, "rt", encoding="utf-8", newline="\n") as f:
            columns = f.readline().rstrip("\n").split("\t")
            doi, pubmed = columns.index("doi"), columns.index("pubmed")
            for line in f:
                row = line.rstrip("\n").split("\t")
                ids.update(ids_of(row[doi], row[pubmed]))
    if os.path.exists(sets):
        with read(sets) as db:
            for facts, in db.execute("select facts from record"):
                p = json.loads(facts).get("paper") or {}
                ids.update(ids_of(p.get("doi"), p.get("pubmed")))
    return ids


class QuickToConnect:
    """Gives up soon on an address that doesn't answer and tries the next, but waits as long as it was told for the answer itself."""
    def connect(self):
        patience, self.timeout = self.timeout, SECONDS_TO_CONNECT
        super().connect()
        self.timeout = patience
        self.sock.settimeout(patience)


class Http(QuickToConnect, http.client.HTTPConnection):
    pass


class Https(QuickToConnect, http.client.HTTPSConnection):
    pass


class HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(Http, request)


class HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(Https, request)


OPENER = urllib.request.build_opener(HttpHandler, HttpsHandler)


def ask(ids, url):
    body = json.dumps({"ids": ids}).encode()
    request = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "datamine-server"})
    with OPENER.open(request, timeout=60) as r:
        works = json.load(r)["works"]
    if not (works.keys() <= set(ids) and all(type(number) is int and number > 0 for number in works.values())):
        raise ValueError("Library's answer is not a list of its papers")
    return works


def studies_of(edition, of_study, works):
    """The studies behind each of Library's works, the largest first. A paper that only probably made a study's data is left out."""
    with open(f"{os.path.realpath(edition)}/pages/studies.json", encoding="utf-8") as f:
        catalog = {s["id"]: s for s in json.load(f)}
    found = {}
    for study in sorted(of_study.keys() & catalog.keys(), key=lambda s: (-(catalog[s].get("samples") or 0), s)):
        for work in sorted({works[p["doi"]] for p in of_study[study] if p.get("confirmed") and p.get("doi") in works}):
            found.setdefault(str(work), []).append({k: catalog[study].get(k) for k in SHOWN})
    return found


def save(path, value):
    with tempfile.NamedTemporaryFile("w", dir=os.path.dirname(path), prefix=".library-", delete=False) as f:
        json.dump(value, f)
    os.chmod(f.name, 0o644)
    os.replace(f.name, path)


def update(edition, answers, url=LOOKUP):
    """Returns, for the papers of the studies and then for those of GenBank, how many were asked about and how many Library holds."""
    answers, of_study = os.path.abspath(answers), papers(edition)
    ours = {p["doi"] for of in of_study.values() for p in of if p.get("doi")}
    # Each is watched on its own: GenBank's are so many that the studies' could all be gone and hardly show.
    groups = {"papers of the studies": ours, "papers of GenBank": genbank_papers(edition) - ours}
    ids, works, before = sorted(set().union(*groups.values())), {}, {}
    print(f"asking about {len(ids):,} DOIs and PubMed numbers", flush=True)
    for i in range(0, len(ids), MOST_ASKED):
        works |= ask(ids[i:i + MOST_ASKED], url)
    if os.path.exists(answers):
        with open(answers) as f:
            before = json.load(f)["works"]
    for name, group in groups.items():
        had, has = len(before.keys() & group), len(works.keys() & group)
        if has < SMALLEST_SHARE * had:
            sys.exit(f"Library now holds {has:,} of these {name}, down from {had:,}. If that is right, remove {answers} and run this again")
    behind = studies_of(edition, of_study, works)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    save(answers, {"asked": now, "works": works})
    save(os.path.join(os.path.dirname(answers), STUDIES), {"asked": now, "works": behind})
    return [(len(group), len(works.keys() & group)) for group in groups.values()]


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    for of, (asked, held) in zip(("the studies", "GenBank"), update(*sys.argv[1:])):
        print(f"{of}: asked about {asked:,} papers, Library holds {held:,}")
