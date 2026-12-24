"""Read each study's full archive record: the reason a place is missing, who deposited it, and where the original is kept.

    python records.py --runs runs.parquet --out out --private private --cache cache

The catalog keeps only the fields it needs. The full record also says whether the submitter withheld the place on purpose,
which archive it was first sent to, and who to ask. Names and e-mail addresses go to --private and nowhere else.
"""
import argparse
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.append(str(Path(__file__).resolve().parent.parent / "papers"))
from web import Web  # noqa: E402

EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
PLACE = re.compile(r"^(geo_loc_name|geographic location \(country and/or sea\)|geographic location|country|location|locality|site|sampling site|region)$", re.I)
# Fields of a sample that may name a place although the place field is empty
TEXT = re.compile(r"title|description|isolation|location|site|provider|source|region|city|project name|collected", re.I)
WITHHELD = re.compile(r"restricted|human-identifiable|endangered|privacy|confidential", re.I)
AGREEMENT = re.compile(r"data agreement|third party", re.I)
NOT_FIELD = re.compile(r"not applicable|control sample|lab stock|synthetic|sample group", re.I)
BLANK = re.compile(r"\s*(n/?a|nan|none|null|not .*|missing.*|unknown|restricted.*|-*)\s*", re.I)


def reason(value):
    """Why the submitter says there is no place, in one of six words."""
    if not value:
        return "field absent"
    if WITHHELD.search(value):
        return "withheld"
    if AGREEMENT.search(value):
        return "not passed on"
    if NOT_FIELD.search(value):
        return "said not to apply"
    return "left blank" if BLANK.fullmatch(value) else "place given"


def read(package):
    """(public row, private contact or None) from one EXPERIMENT_PACKAGE."""
    study = package.find("STUDY")
    if study is None:
        return None, None
    attrs = {(a.findtext("TAG") or "").strip(): (a.findtext("VALUE") or "").strip() for a in package.iter("SAMPLE_ATTRIBUTE")}
    place = next((v for k, v in attrs.items() if PLACE.match(k) and v), None)
    # DDBJ holds copies of records first sent to China's archive (NGDC), whose sample numbers start with SAMC
    links = [x.findtext("URL") or "" for x in package.iter("URL_LINK")]
    ngdc = next((x for x in links if "ngdc.cncb.ac.cn/bioproject" in x), None) or next((x for x in links if "ngdc.cncb.ac.cn" in x), None)
    ids = [x.get("namespace") for x in package.iter("SUBMITTER_ID") if x.get("namespace") not in ("NGDC", None) and not re.match(r"[SED]RA\d", x.get("namespace"))]
    org = package.find("Organization")
    contact = org.find("Contact") if org is not None else None
    address = contact.find("Address") if contact is not None else None
    part = lambda k: address.findtext(k) if address is not None else None
    words = [v for k, v in attrs.items() if TEXT.search(k) and not BLANK.fullmatch(v)]
    row = dict(
        study=study.get("accession"), run=next((r.get("accession") for r in package.iter("RUN")), None),
        place_field=place, reason=reason(place), original_record=ngdc, original_sample=attrs.get("ngdc_sample_id"),
        institution=part("Institution") or (org.findtext("Name") if org is not None else None) or next(iter(ids), None),
        institution_city=part("City"), institution_country=part("Country"),
        sample_text=" . ".join(dict.fromkeys([package.findtext("SAMPLE/TITLE") or "", *words]))[:1000])
    if org is not None and org.findtext("Name") == "NGDC":  # the copy's address is the archive's own
        row["institution"], row["institution_city"], row["institution_country"] = next(iter(ids), None), None, None
    if contact is None or not contact.get("email"):
        return row, None
    name = " ".join(filter(None, (contact.findtext("Name/First"), contact.findtext("Name/Last"))))
    return row, dict(study=row["study"], name=name or None, email=contact.get("email").strip().lower(), source="archive submitter")


def main():
    ap = argparse.ArgumentParser()
    for name in ("--runs", "--out", "--private"):
        ap.add_argument(name, required=True)
    ap.add_argument("--cache", default="cache")
    a = ap.parse_args()
    web = Web(a.cache)
    runs = pd.read_parquet(a.runs, columns=["study", "run", "biosample"]).sort_values(["study", "biosample", "run"]).drop_duplicates(["study", "biosample"])
    g = runs.groupby("study")  # the first and last sample: submitters fill in a study's records alike
    ids = list(pd.concat([g.head(1), g.tail(1)]).drop_duplicates("run").sort_values("run").run)

    def one(part):
        body = web.get(EFETCH, {"db": "sra", "id": ",".join(part)}, "sra-record")
        return [read(p) for p in ET.fromstring(body).iter("EXPERIMENT_PACKAGE")]

    with ThreadPoolExecutor(3) as pool:
        got = [x for part in pool.map(one, [ids[i:i + 40] for i in range(0, len(ids), 40)]) for x in part]
    rows = pd.DataFrame([r for r, _ in got if r])
    out, private = Path(a.out), Path(a.private)
    out.mkdir(parents=True, exist_ok=True)
    private.mkdir(parents=True, exist_ok=True)
    rows.to_parquet(out / "records.parquet", index=False)
    people = pd.DataFrame([c for _, c in got if c], columns=["study", "name", "email", "source"]).drop_duplicates()
    people.to_csv(private / "submitters.csv", index=False)
    first = rows.drop_duplicates("study")
    print(len(first), "studies;", people.study.nunique(), "with a submitter to write to;", first.reason.value_counts().to_dict(),
          "; copies of China's archive:", int(first.original_record.notna().sum()))


if __name__ == "__main__":
    main()
