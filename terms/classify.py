"""Turn one piece of submitter text into at most one material, habitat and control role."""
import re
from functools import lru_cache

from vocab import (ANIMAL, BOILERPLATE, HABITAT_RULES, JOINED_MOCK, JOINED_NEGATIVE, MASK, MASK_MATERIAL_ONLY, MATERIAL_RULES, MATERIALS, MISSING, MOCK, NEGATIVE,
                   NOT_CONTROL, PLACE_NAME, PLANT_ORGANS)

CODE = re.compile(r"\b(ENVO|ENV0|PO|UBERON|FOODON|EO|BTO|NCIT|OHMI)\s*[:_ ]\s*0*(\d{2,9})\b", re.I)
WIDTH = {"ENVO": 8, "FOODON": 8}


def codes(text):
    """[('ENVO:00001998', ...)] in the text, in one spelling."""
    out = []
    for prefix, number in CODE.findall(text or ""):
        prefix = prefix.upper().replace("ENV0", "ENVO")
        out.append(f"{prefix}:{number.zfill(WIDTH.get(prefix, 7))}")
    return out


def tidy(text, labels=None):
    """Plain words: codes become their names when no words stand beside them, separators become spaces."""
    if not text or MISSING.fullmatch(text):
        return ""
    labels = labels or {}
    named = CODE.sub(" ", text)
    if re.search(r"[A-Za-z]{3}|\bpm ?(?:2\.5|10)\b", named, re.I):
        text = named
    else:
        text = " | ".join(labels.get(c) or "" for c in codes(text))
    text = BOILERPLATE.sub(" ", text)
    text = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", text)              # RootTissue
    text = re.sub(r"(?<=[A-Za-z])[._](?=[A-Za-z0-9])|(?<=\d)[_.](?=[A-Za-z])|_", " ", text)
    text = re.sub(r"(?<=[A-Za-z]{4})(?=\d)|(?<=\d)(?=[A-Za-z]{4})", " ", text)   # soil12, 15soil
    text = re.sub(r"[\[\](){}\"]", " ", text)
    text = re.sub(r"\b(?:non?|not)[- ]?rhizospher\w*(?: soils?)?", "bulk soil", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return "" if MISSING.fullmatch(text) else text


def hits(text, rules):
    """Terms named in the text, most specific wording first; each match is used once."""
    text = MASK.sub(" ~ ", text)
    found = []
    for term, rule in rules:
        text, n = rule.subn(" ~ ", text)
        if n and term not in found:
            found.append(term)
    return found


def one_material(found):
    """(material, note). Several terms become one only when one of them plainly contains the other."""
    s = set(found)
    if len(s) > 1:
        if s - {"plant, part unstated"}:
            s.discard("plant, part unstated")
        if s - {"animal, part unstated"}:
            s.discard("animal, part unstated")
        if len(s) > 1 and s - {"whole animal"} <= ANIMAL:
            s.discard("whole animal")                                   # "gut of whole bees"
        if "root and soil" in s:
            s -= {"root", "soil", "rhizosphere soil"}
        if "rhizosphere soil" in s:
            s.discard("soil")
        if s & {"rhizosphere soil"} and "root" in s:
            s = s - {"rhizosphere soil", "root"} | {"root and soil"}
        if len(s) > 1 and "water" in s:
            s.discard("water")
        if s == {"air", "dust or surface"} or s == {"dead wood", "wood"}:
            s = {found[0]} if s == {"dead wood", "wood"} else {"dust or surface"}
        if "manure or compost" in s and "soil" in s:
            s.discard("manure or compost")                              # amended soil
        if s == {"wood", "stem or bark"}:
            s = {"stem or bark"}
        if len(s) > 1 and s <= PLANT_ORGANS:
            return "plant, part unstated", "several parts: " + ", ".join(sorted(s))
        if len(s) > 1 and s <= ANIMAL:
            return "animal, part unstated", "several parts: " + ", ".join(sorted(s))
    if len(s) == 1:
        return s.pop(), None
    return None, ("several named: " + ", ".join(sorted(s)) if s else None)


def one_habitat(found):
    s = set(found)
    for strong in ("greenhouse or laboratory", "indoor", "cave", "mine or industrial"):
        if strong in s:                                                 # crops in a greenhouse, soil in a growth chamber
            return strong, None
    if len(s) > 1:
        s.discard("urban or garden")
        s.discard("desert" if s & {"grassland", "shrubland", "farmland"} else "")
        if s == {"farmland", "grassland"}:
            s = {found[0]}
        if s == {"wetland", "marine or coastal"} or s == {"wetland", "freshwater"} or s == {"wetland", "forest"}:
            s = {"wetland"}
        if s == {"forest", "freshwater"}:
            s = {"freshwater"}                                          # a forest stream
        if s == {"forest", "woodland or savanna"}:
            s = {"woodland or savanna"}
    if len(s) == 1:
        return s.pop(), None
    return None, ("several named: " + ", ".join(sorted(s)) if s else None)


@lru_cache(maxsize=None)
def material(text):
    found = hits(MASK_MATERIAL_ONLY.sub(" ~ ", text), MATERIAL_RULES)
    if len(found) > 1 and re.search(r"\bor\b", text, re.I):              # "tree or neighboring soil": the submitter is not sure
        return None, "several named: " + ", ".join(sorted(found))
    return one_material(found)


@lru_cache(maxsize=None)
def habitat(text):
    return one_habitat(hits(PLACE_NAME.sub(" ~ ", text), HABITAT_RULES))


@lru_cache(maxsize=None)
def role(text, title=False):
    """'negative', 'mock' or None. A 'control' treatment or plot is an ordinary sample, and in a title a bare "mock" may be a mock treatment."""
    if not text or len(text) > 120 or NOT_CONTROL.search(text):
        return None
    m = MOCK.search(text)
    if m and not (title and re.fullmatch(r"mock\W*\d*", m[0], re.I) and not re.search(r"fung\w*[- ]mock", text, re.I)):
        return "mock"
    return "negative" if NEGATIVE.search(text) else None


def role_in_name(name):
    """As role(), for run, library and sample names, where words are joined together."""
    found = role(tidy(name))
    if found or not name or NOT_CONTROL.search(name) or len(name) > 120:
        return found
    return "mock" if JOINED_MOCK.search(name) else "negative" if JOINED_NEGATIVE.search(name) else None


def refines(old, new):
    """Whether a later field says the same thing more exactly."""
    group = lambda t: MATERIALS[t][0]
    return (old == "soil" and new in ("rhizosphere soil", "root and soil")
            or old == "plant, part unstated" and (new in PLANT_ORGANS or new in ("wood", "dead wood", "litter", "rhizosphere soil", "moss or lichen", "algae"))
            or old == "animal, part unstated" and group(new) == "Animal or human" and new != old
            or old == "whole animal" and new == "gut or feces"
            or old == "wood" and new == "dead wood"
            or old == "leaf" and new == "litter")


CONTROLLED = re.compile(r"\b(?:green ?houses?|glass ?houses?|growth (?:chambers?|rooms?|cabinets?)|micro ?cosms?|meso ?cosms?|in vitro|potted|pot (?:culture|experiment|study)s?|potting \w+|"
                        r"agricultural potting mixture|controlled[- ]environments?|hydroponics?|axenic|agar|bioreactors?|incubat(?:ion|ed)|phytotron|laboratory (?:environment|microcosm|culture|experiment)|synthetic communit\w+|rhizotrons?)\b", re.I)


@lru_cache(maxsize=None)
def controlled(text):
    """Whether the text says the sample was grown or kept under controlled conditions."""
    return bool(CONTROLLED.search(MASK.sub(" ~ ", text)))


def when(text):
    """(start, end, precision) from an ISO-like or US-style collection date; precision is day, month, year or range."""
    text = (text or "").strip()
    iso = r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?(?:T[\d:.]+Z?)?"
    m = re.fullmatch(rf"{iso}(?:/{iso})?", text)
    if m:
        first, last = [x for x in m.groups()[:3] if x], [x for x in m.groups()[3:] if x]
        if not all(1950 <= int(p[0]) <= 2100 and (len(p) < 2 or 1 <= int(p[1]) <= 12) and (len(p) < 3 or 1 <= int(p[2]) <= 31) for p in (first, last) if p):
            return None, None, None
        a, b = "-".join(first), "-".join(last or first)
        return a, b, ("day", "month", "year")[3 - len(first)] if a == b else "range"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})(?: [\d:]+)?", text)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        if a > 12 >= b:
            a, b = b, a
        elif b <= 12 and a != b:                                         # 01/02/2015 could be January or February
            return str(y), str(y), "year"
        if 1 <= a <= 12 and 1 <= b <= 31 and 1950 <= y <= 2100:
            day = f"{y}-{a:02d}-{b:02d}"
            return day, day, "day"
    return None, None, None
