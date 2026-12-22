"""Pull primers, coordinates, dates and sites out of the papers that made each study's data.

    python extract.py --runs runs.parquet --judged out/judged.parquet --papers out/papers_seen.parquet --cache cache --out out

Every value keeps the words it came from and the archive's own value beside it. Nothing is overwritten.
"""
import argparse
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

import fulltext
from match import read_paper
from places import STATES
from web import Web

# name: (direction, sequence, position along the ITS region)
PRIMERS = {
    "ITS1F": ("F", "CTTGGTCATTTAGAGGAAGTAA", 0), "ITS1": ("F", "TCCGTAGGTGAACCTGCGG", 0),
    "ITS5": ("F", "GGAAGTAAAAGTCGTAACAAGG", 0), "ITS1-F_KYO1": ("F", "CTHGGTCATTTAGAGGAASTAA", 0),
    "ITS1-F_KYO2": ("F", "TAGAGGAAGTAAAAGTCGTAA", 0), "ITS1FI2": ("F", "GAACCWGCGGARGGATCA", 0),
    "BITS": ("F", "ACCTGCGGARGGATCA", 0), "ITS1-30F": ("F", "GTCCCTGCCCTTTGTACACA", 0),
    "ITS9MUNngs": ("F", "TACACACCGCCCGTCG", 0),
    "ITS2": ("R", "GCTGCGTTCTTCATCGATGC", 1), "58A2R": ("R", "CTGCGTTCTTCATCGAT", 1),
    "ITS2_KYO2": ("R", "TTYRCTRCGTTCTTCATC", 1), "B58S3": ("R", "GAGATCCRTTGYTRAAAGTT", 1),
    "ITS1-217R": ("R", "TTTCGCTGCGTTCTTCATCG", 1), "ITS86R": ("R", "TTCAAAGATTCGATGATTCAC", 1),
    "ITS3": ("F", "GCATCGATGAAGAACGCAGC", 1), "58A1F": ("F", "GCATCGATGAAGAACGC", 1),
    "ITS3_KYO2": ("F", "GATGAAGAACGYAGYRAA", 1), "fITS7": ("F", "GTGARTCATCGAATCTTTG", 1),
    "gITS7": ("F", "GTGARTCATCGARTCTTTG", 1), "ITS86F": ("F", "GTGAATCATCGAATCTTTGAA", 1),
    "ITS9F": ("F", "GAACGCAGCRAANNGYGA", 1), "5.8S-Fun": ("F", "AACTTTYRRCAAYGGATCWCT", 1),
    "ITS4": ("R", "TCCTCCGCTTATTGATATGC", 2), "ITS4-Fun": ("R", "AGCCTCCGCTTATTGATATGCTTAART", 2),
    "ITS4_KYO1": ("R", "TCCTCCGCTTWTTGWTWTGC", 2), "ITS4ngsUni": ("R", "CCTSCSCTTANTDATATGC", 2),
    "ITS4B": ("R", "CAGGAGACTTGTACACGGTCCAG", 2), "LR3": ("R", "CCGTGTTTCAAGACGGG", 2),
}
IUPAC = dict(A="A", C="C", G="G", T="T", U="T", R="AG", Y="CT", S="GC", W="AT", K="GT", M="AC",
             B="CGT", D="AGT", H="ACT", V="ACG", N="ACGT", I="ACGT")
SEQUENCE = re.compile(r"(?<![A-Za-z])(?:[ACGTURYSWKMBDHVNI][ \-.*]?){14,}(?![a-z])")
# names that cannot be confused with the ITS1 and ITS2 regions
NAMES = [
    ("ITS1-F_KYO1", r"ITS1-?F?[_-]?KYO1"), ("ITS1-F_KYO2", r"ITS1-?F?[_-]?KYO2"), ("ITS1FI2", r"ITS1-?FI2"),
    ("ITS1-30F", r"ITS1-30F?"), ("ITS1-217R", r"ITS1-217R?"),
    ("ITS1F", r"ITS-?1[ _-]?[Ff](?:ngs|bc)?"), ("ITS2_KYO2", r"ITS2[_-]?KYO2"), ("ITS3_KYO2", r"ITS3[_-]?KYO2"),
    ("ITS4_KYO1", r"ITS4[_-]?KYO1"), ("ITS4-Fun", r"ITS4[ _-]?Fun"), ("ITS4ngsUni", r"ITS4[_-]?ngs(?:[_-]?Uni)?"),
    ("5.8S-Fun", r"5\.8S?[ _-]?Fun"), ("ITS4B", r"ITS4-?B"), ("ITS86F", r"ITS86-?F"), ("ITS86R", r"ITS86-?R"),
    ("gITS7", r"gITS-?7(?:ngs)?"), ("fITS7", r"fITS-?7"), ("ITS9F", r"ITS9-?F"), ("ITS9MUNngs", r"ITS9-?MUN(?:ngs)?"),
    ("58A1F", r"58A1-?F"), ("58A2R", r"58A2-?R"), ("B58S3", r"B58S3(?:-ITS2)?"), ("BITS", r"BITS"),
    ("ITS2", r"ITS-?2[ _-]?[Rr](?:bc)?"), ("ITS5", r"ITS-?5"), ("ITS3", r"ITS-?3F?"), ("ITS4", r"ITS-?4[Rr]?"),
]
NAME = re.compile("|".join(f"(?P<n{i}>(?<![A-Za-z0-9.]){p}(?![A-Za-z0-9]))" for i, (_, p) in enumerate(NAMES)))
# "ITS2" is a primer only right beside an ITS1F or ITS5 that it is paired with
PAIR_ITS2 = re.compile(
    r"(?:ITS-?1[ _-]?F|ITS-?5|58A1F)\b[^.;]{0,60}?(?:/|-|and|with|,|\+|&|:)\s*(?:the )?(?:reverse )?(?:primer )?\(?(?:ITS-?2)\b(?!\s*(?:region|spacer|gene|locus|sub-?region|amplicon|r?DNA|sequence))", re.I)
PAIR_ITS1 = re.compile(
    r"primers?[^.;]{0,40}\bITS-?1\b\s*(?:\([^)]*\)\s*)?(?:/|-|and|&)\s*ITS-?4\b|\bITS-?1\s*[/-]\s*ITS-?4\b", re.I)



def degree(n):
    return rf"(?P<{n}d>\d{{1,3}}(?:\.\d+)?)\s*°\s*(?:(?P<{n}m>\d{{1,2}}(?:\.\d+)?)\s*')?\s*(?:(?P<{n}s>\d{{1,2}}(?:\.\d+)?)\s*(?:\"|''))?"


AFTER = re.compile(degree("a") + r"\s*(?P<ns>[NS])\b.{0,25}?" + degree("b") + r"\s*(?P<ew>[EWO])\b")
BEFORE = re.compile(r"\b(?P<ns>[NS])\s*" + degree("a") + r".{0,12}?\b(?P<ew>[EWO])\s*" + degree("b"))
PLAIN = re.compile(r"(?P<a>\d{1,2}\.\d{2,})\s*°?\s*(?P<ns>[NS])\b.{0,15}?(?P<b>-?\d{1,3}\.\d{2,})\s*°?\s*(?P<ew>[EWO])\b")
SIGNED = re.compile(r"(?<![\d.])(?P<a>[+-]?\d{1,2}\.\d{2,})\s*°?\s*[,;/ ]\s*(?P<b>[+-]\s?\d{2,3}\.\d{2,})(?![\d])\s*°?")
# "35.1 degrees" in a sentence about something else needs one of these words when signs are the only clue
GEO = re.compile(r"latitude|longitude|\blat\b|\blong?\b|coordinate|GPS|°|located|\bsite", re.I)

MONTHS = "January February March April May June July August September October November December".split()
MONTH = "|".join(f"{m}|{m[:3]}\\.?" for m in MONTHS) + "|Sept\\.?"
DATE = re.compile(
    rf"\b(?:(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? )?(?P<mon>{MONTH})(?: (?P<d2>\d{{1,2}})(?:st|nd|rd|th)?)?,? (?:of )?(?P<y>(?:19[89]|20[012])\d)\b"
    r"|\b(?P<iso>(?:19[89]|20[012])\d-[01]\d(?:-[0-3]\d)?)\b"
    r"|\b(?:in|during|of|from|between|summer|spring|fall|autumn|winter|season),? (?:the )?(?:years? |summer |spring |fall |autumn |winter )?(?:of )?(?P<only>(?:19[89]|20[012])\d)\b")
SAMPLED = re.compile(r"\b(?:we|was|were|been|be) (?:\w+ ){0,3}(?:collected|sampled|harvested|cored|excavated|swabbed)\b|\b(?:collected|sampled|harvested)\b|\bsampling (?:was|took|occurred|campaign|date)|samples? (?:collection|taken)", re.I)
MISLEADING_DATE = re.compile(r"accessed|downloaded|database|version|release|UNITE|GenBank|SILVA|published|et al|approved|permit", re.I)
STATE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, STATES), key=len, reverse=True)) + r")\b")


POLYMERASE = re.compile(
    r"\b(?:Phusion|Q5|KAPA ?HiFi|HotStar ?Taq|Platinum(?: \w+)? Taq|Platinum SuperFi|Ampli ?Taq(?: Gold)?|Pfu ?\w*|GoTaq|Phire|AccuPrime|AccuStart|MyTaq|Ex ?Taq|"
    r"PrimeSTAR|LongAmp|FastStart(?: High Fidelity)?|5 ?PRIME Hot ?Master|Hot ?Start(?: Plus)? Taq|Herculase|Dream ?Taq|Taq)\b[^.;,()]{0,40}?(?:polymerase|master ?mix|mix|kit)", re.I)
CYCLES = re.compile(r"\b(\d{2})\s*(?:(?:PCR |amplification |thermal |denaturation )?cycles\b|x \(|rounds of amplification)", re.I)
READS = re.compile(r"\b2\s*[x×X\*]\s*(\d{2,3})\b(?:[ -]?(?:bp|nt|base|cycle|paired|PE))?|\bPE\s?(\d{3})\b|\b(\d{3})[ -]?(?:bp|nt|base)[ -](?:paired|pair)[- ]end")


def amplification_in(text):
    """[(field, normalized, quote)]: details that decide which fungi a sample could have shown."""
    out = []
    if re.search(r"\bPCR|primer|amplif", text):
        out += [("polymerase", re.sub(r"\s+", " ", m.group(0)), window(text, *m.span())) for m in POLYMERASE.finditer(text)]
        out += [("pcr_cycles", m.group(1), window(text, *m.span())) for m in CYCLES.finditer(text) if 15 <= int(m.group(1)) <= 50]
    if re.search(r"MiSeq|HiSeq|NovaSeq|NextSeq|Illumina|AVITI|iSeq|DNBSEQ", text):
        out += [("read_length", "2x" + next(g for g in m.groups() if g), window(text, *m.span()))
                for m in READS.finditer(text) if 50 <= int(next(g for g in m.groups() if g)) <= 350]
    return out


def fits(canonical, seq):
    """Best place for a primer inside a written sequence, allowing one mismatch at the 5' half."""
    n = len(canonical)
    for i in range(len(seq) - n + 1):
        misses = [j for j in range(n) if not set(IUPAC[canonical[j]]) & set(IUPAC[seq[i + j]])]
        if not misses or (len(misses) == 1 and misses[0] < n // 2):
            return len(misses)
    return None


def primers_in(text):
    """{primer: (quote, how)} from one paragraph."""
    found = {}
    for m in SEQUENCE.finditer(text):
        seq = re.sub(r"[^A-Z]", "", m.group(0))
        if len(seq) > 120 or sum(b in "ACGT" for b in seq) < 0.7 * len(seq):
            continue
        for strand in (seq, seq[::-1].replace(" ", "")):
            hits = [(fits(p[1], strand), -len(p[1]), -sum(b in "ACGT" for b in p[1]), n) for n, p in PRIMERS.items()]
            hits = sorted(h for h in hits if h[0] is not None)
            if hits:
                name = hits[0][3]
                found[name] = (window(text, *m.span()), "sequence", seq)
                break
    if not re.search(r"primer|amplif|PCR", text):
        return found
    for m in NAME.finditer(text):
        name = NAMES[int(m.lastgroup[1:])][0]
        if name == "ITS1F" and re.match(r"ITS1 f", m.group(0)):
            continue
        found.setdefault(name, (window(text, *m.span()), "name", None))
    for rule, name in ((PAIR_ITS2, "ITS2"), (PAIR_ITS1, "ITS1")):
        m = rule.search(text)
        if m:
            found.setdefault(name, (window(text, *m.span()), "name", None))
    return found


def window(text, a, b, size=130):
    a, b = max(0, a - size), min(len(text), b + size)
    return ("..." if a else "") + text[a:b].strip() + ("..." if b < len(text) else "")


def degrees(d, m=None, s=None):
    return float(d) + float(m or 0) / 60 + float(s or 0) / 3600


def coordinates_in(text):
    """[(lat, lon, as written, span)] for coordinate pairs in running text."""
    text = re.sub(r"[º˚∘]|\bdegrees?\b", "°", text)
    out, used = [], []
    for rule in (AFTER, BEFORE, PLAIN, SIGNED):
        for m in rule.finditer(text):
            if any(m.start() < b and a < m.end() for a, b in used):
                continue
            g = m.groupdict()
            try:
                if "ad" in g:
                    lat, lon = degrees(g["ad"], g["am"], g["as"]), degrees(g["bd"], g["bm"], g["bs"])
                else:
                    lat, lon = float(g["a"]), float(g["b"].replace(" ", ""))
            except ValueError:
                continue
            if g.get("ns") == "S":
                lat = -abs(lat)
            if g.get("ew") in ("W", "O"):
                lon = -abs(lon)
            if rule is SIGNED and not GEO.search(text[max(0, m.start() - 200) : m.end() + 60]):
                continue
            if abs(lat) <= 90 and abs(lon) <= 180:
                used.append(m.span())
                out.append((round(lat, 6), round(lon, 6), m.group(0), m.span()))
    return out


def dates_in(sentence):
    out = []
    for m in DATE.finditer(sentence):
        if m["iso"]:
            out.append(m["iso"])
        elif m["only"]:
            out.append(m["only"])
        else:
            month = next(i for i, name in enumerate(MONTHS, 1) if name[:3].lower() == m["mon"][:3].lower())
            day = m["d1"] or m["d2"]
            out.append(f"{m['y']}-{month:02d}" + (f"-{int(day):02d}" if day and 1 <= int(day) <= 31 else ""))
    return out


def sentences(text):
    return re.split(r"(?<=[a-z0-9)\]°NSEW]\.)\s+(?=[A-Z])", text)


# --- tables ---------------------------------------------------------------------------------------------

LAT = re.compile(r"^\W*(?:gps |decimal |site |sample |geographic )?lat(?:itude)?\b|^lat[_ .(]|[_ ]lat(?:itude)?$", re.I)
LON = re.compile(r"^\W*(?:gps |decimal |site |sample |geographic )?long?(?:itude)?\b|^long?[_ .(]|[_ ]long?(?:itude)?$", re.I)
BOTH = re.compile(r"coordinate|lat.{0,12}long?|\bgps\b", re.I)
WHEN = re.compile(r"^(?:.*\b)?(?:collection|sampling|sample|harvest|collected|isolation)?[ _]*(?:date|date collected|collection time)(?:\b.*)?$|collection.?date|sampling.?date|date.?collected|year (?:collected|sampled)|collection year|sampling year", re.I)
WHERE = re.compile(r"^(?:site|location|locality|sampling (?:site|location)|collection (?:site|location)|site name|place|geo_loc_name|county|city|state|plot)\b", re.I)


def key(x):
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def header(rows):
    """Index of the row that names the columns, or None."""
    for i, row in enumerate(rows[:12]):
        if any(LAT.search(c or "") or WHEN.search(c or "") or BOTH.search(c or "") for c in row) and sum(bool(c) for c in row) > 1:
            return i
    return None


def number(text):
    text = fulltext.squash(str(text)).replace("º", "°").replace("˚", "°")
    m = re.fullmatch(r"(?P<h1>[NSEWO])?\s*(?P<sign>[+-])?\s*(?P<d>\d{1,3}(?:\.\d+)?)\s*°?\s*(?:(?P<m>\d{1,2}(?:\.\d+)?)\s*'?)?\s*(?:(?P<s>\d{1,2}(?:\.\d+)?)\s*(?:\"|'')?)?\s*(?P<h2>[NSEWO])?", text)
    if not m:
        return None
    if (m["m"] or m["s"]) and "°" not in text and "'" not in text and " " not in text:
        return None
    v = degrees(m["d"], m["m"], m["s"])
    return -v if m["sign"] == "-" or (m["h1"] or m["h2"]) in ("S", "W", "O") else v


def day(text):
    text = fulltext.squash(str(text))
    m = re.match(r"((?:19[89]|20[012])\d)(?:-(\d{2})(?:-(\d{2}))?)?(?:[ T]\d.*)?$", text)
    if m:
        return "-".join(x for x in m.groups() if x)
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-]((?:19[89]|20[012])\d|\d{2})", text)
    if m:
        a, b, y = int(m[1]), int(m[2]), m[3] if len(m[3]) == 4 else "20" + m[3]
        if a > 12 >= b:
            a, b = b, a
        elif a <= 12 and b <= 12 and a != b:
            return f"{y}"  # day and month cannot be told apart
        return f"{y}-{a:02d}-{b:02d}" if a <= 12 and b <= 31 else None
    got = dates_in(text) if len(text) < 30 else []
    return got[0] if got else None


ACCESSION = re.compile(r"^(?:[SED]R[RXS]\d+|SAM(?:N|D|EA)\d+)$")


def read_table(rows, ids):
    """Rows of a table that carry coordinates, dates or sites. ids maps a cleaned sample name to its BioSamples."""
    h = header(rows)
    if h is None:
        return []
    head, body = [c or "" for c in rows[h]], [r for r in rows[h + 1 :] if any(r)]
    col = lambda rule, skip=(): next((i for i, c in enumerate(head) if i not in skip and len(c) < 60 and rule.search(c)), None)
    lat, lon = col(LAT), col(LON)
    both = None if lat is not None and lon is not None else col(BOTH)
    when, where = col(WHEN, (lat, lon)), col(WHERE, (lat, lon, both))
    if lon is None or lat is None:
        lat = lon = None
    if lat is None and both is None and when is None:
        return []
    # the sample column is the one whose values are most often this study's own sample names
    best, id_col, unique = 0, None, 0
    for i in range(min(len(head), 40)):
        if i in (lat, lon, when, both):
            continue
        cells = [key(r[i]) for r in body if i < len(r) and r[i]]
        hit = {c for c in cells if c in ids}
        solid = {c for c in hit if len(c) >= 4 or re.search(r"[a-z]", c) and re.search(r"\d", c)}
        if len(hit) > best and len(hit) >= 3 and len(solid) >= 0.6 * len(hit) and len(hit) >= 0.3 * len(set(cells)):
            best, id_col = len(hit), i
    out = []
    for r in body:
        if id_col is None and any(ACCESSION.match(c or "") for c in r):
            continue  # a row about somebody else's archived sample
        cell = lambda i: r[i] if i is not None and i < len(r) else ""
        x = y = None
        written = ""
        if lat is not None:
            x, y = number(cell(lat)), number(cell(lon))
            written = f"{cell(lat)}, {cell(lon)}"
        elif both is not None:
            got = coordinates_in("latitude " + fulltext.squash(cell(both)))
            if got:
                x, y, written = got[0][:3]
        if x is None or y is None or not (abs(x) <= 90 and abs(y) <= 180) or (x == 0 and y == 0):
            x = y = None
        d = day(cell(when)) if when is not None else None
        site = cell(where).strip()
        if x is None and not d:
            continue
        name = cell(id_col) if id_col is not None else ""
        out.append(dict(
            samples=sorted(ids.get(key(name), ())) if name else [], label=name or site or cell(0), site=site or None,
            lat=x, lon=y, coordinates_written=written if x is not None else None, date=d, date_written=cell(when) if d else None))
    return out


def one_paper(job):
    """Everything found in one paper, for each study it made."""
    cache, pmcid, studies = job
    web = Web(cache)
    art = read_paper(web, pmcid)
    if not art:
        return []
    texts = [("text", s, t) for s, t in art["paragraphs"]]
    tables = [("table", label, rows) for label, rows in art["tables"]]
    for name, size in fulltext.files(web, pmcid):
        short = name.split("/")[-1]
        if short.lower().endswith(fulltext.SHEETS) and not re.fullmatch(r"PMC\d+\.\d+\.txt", short) and size < fulltext.BIG:
            body = web.get(fulltext.BUCKET + name, None, "pmc-supp")
            if body:
                tables += [("supplement", label, rows) for label, rows in fulltext.sheets(short, body)]
                if short.lower().endswith(".docx"):
                    texts += [("supplement", short, t) for t in fulltext.docx_text(body)]
    out = []
    general = []
    primers = {}
    for kind, label, rows in tables:
        for r in rows[:300]:
            line = " | ".join(c for c in r if c)
            if SEQUENCE.search(line) and len(line) < 3000:
                for n, v in primers_in(line).items():
                    if v[1] == "sequence":
                        primers.setdefault(n, (*v, kind, label))
    for kind, label, text in texts:
        for n, v in primers_in(text).items():
            if n not in primers or (primers[n][1] == "name" and v[1] == "sequence"):
                primers[n] = (*v, kind, label)
        if label != "Abstract":
            for field, value, quote in amplification_in(text):
                general.append(dict(field=field, value=value, normalized=value, quote=quote, where=kind, section=label))
        for lat, lon, written, span in coordinates_in(text):
            general.append(dict(field="coordinates", value=written, lat=lat, lon=lon, quote=window(text, *span), where=kind, section=label))
        for s in sentences(text):
            if SAMPLED.search(s) and label != "Abstract" and len(s) < 1200:
                if not MISLEADING_DATE.search(s):
                    for d in dates_in(s):
                        general.append(dict(field="collection_date", value=d, normalized=d, quote=s[:500], where=kind, section=label))
                # an address such as "University of Kansas" is not a sampling place
                states = sorted({STATES[x] for x in STATE.findall(re.sub(rf"Universit\w+ (?:of |at )?(?:{STATE.pattern}).{{0,40}}|{STATE.pattern} State Univ\w+|\bInc\.?,.{{0,60}}|\(.{{0,40}}(?:Inc|LLC|Corp|Kit|Bio).{{0,60}}\)", " ", s))})
                if states:
                    general.append(dict(field="site", value=s[:500], normalized="; ".join(states), quote=s[:500], where=kind, section=label))
    for n, (quote, how, seq, kind, label) in primers.items():
        general.append(dict(field="forward_primer" if PRIMERS[n][0] == "F" else "reverse_primer", value=seq or n, normalized=n,
                            method="matched by sequence" if how == "sequence" else "matched by name", quote=quote, where=kind, section=label))
    for study, ids in studies.items():
        out += [dict(study=study, pmcid=pmcid, level="study", **g) for g in general]
        for kind, label, rows in tables:
            got = read_table(rows, ids)
            for t in got:
                base = dict(study=study, pmcid=pmcid, where=kind, section=label, label=t["label"], site=t["site"])
                targets = [dict(level="sample", biosample=b, method="same sample name") for b in t["samples"]] or [dict(level="site in paper", biosample=None)]
                for target in targets:
                    if t["lat"] is not None:
                        out.append(dict(base, **target, field="coordinates", value=t["coordinates_written"], lat=t["lat"], lon=t["lon"]))
                    if t["date"]:
                        out.append(dict(base, **target, field="collection_date", value=t["date_written"], normalized=t["date"]))
    return out


def sample_ids(runs):
    """{study: {cleaned name: set of BioSamples}}; a name used by several BioSamples keeps all of them."""
    out = {}
    for col in ("sample_name", "library_name", "biosample", "run", "experiment"):
        part = runs[["study", "biosample", col]].dropna().drop_duplicates() if col != "biosample" else runs[["study", "biosample"]].dropna().drop_duplicates()
        for r in part.itertuples(index=False):
            k = key(r[-1])
            if k:
                out.setdefault(r[0], {}).setdefault(k, set()).add(r[1])
    # library names often add the marker, as in "S12_ITS"
    for ids in out.values():
        for k in list(ids):
            short = re.sub(r"(its[12]?|fungal|fungi)$|^(its[12]?|fungal|fungi)", "", k)
            if short and short != k and len(short) >= 2:
                ids.setdefault(short, set()).update(ids[k])
    return out


COLUMNS = ["study", "pmcid", "level", "field", "value", "normalized", "quote", "where", "section", "method", "label", "site", "biosample", "lat", "lon"]


def main():
    ap = argparse.ArgumentParser()
    for name in ("--runs", "--judged", "--papers", "--out"):
        ap.add_argument(name, required=True)
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    runs = pd.read_parquet(a.runs, columns=["study", "biosample", "sample_name", "library_name", "run", "experiment"])
    j = pd.read_parquet(a.judged)
    j = j[(j.relation == "made the data")]
    pmcid = pd.read_parquet(a.papers).set_index("paper_id").pmcid
    j = j.assign(pmcid=j.paper_id.map(pmcid)).dropna(subset=["pmcid"])
    runs = runs[runs.study.isin(j.study)]
    ids = sample_ids(runs)
    jobs = [(a.cache, p, {s: ids.get(s, {}) for s in g.study.unique()}) for p, g in j.groupby("pmcid")]
    rows = []
    with ProcessPoolExecutor(a.jobs) as pool:
        for i, got in enumerate(pool.map(one_paper, jobs, chunksize=4)):
            rows += got
            if i % 200 == 0:
                print(i, len(rows), flush=True)
    d = pd.DataFrame(rows, columns=COLUMNS).drop_duplicates()  # a small batch may have no value of some kind
    d.to_parquet(Path(a.out) / "found_values.parquet", index=False)
    print(len(jobs), "papers;", d.groupby(["level", "field"]).agg(rows=("study", "size"), studies=("study", "nunique")))


if __name__ == "__main__":
    main()
