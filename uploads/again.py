"""Gives finished reports new names and groups, after a change to names.py or to its references, without reading the pools again.

  python again.py REPORTS REFERENCES NEAR OUT --references-of DATE

REPORTS  a folder with ID/report.json for each pool
OUT      gets ID/report.json, report.html, dm_numbers.tsv, wells.tsv and reads.tsv for each, and ID/changed.tsv: what the name or group was, and is now

A sequence of several pools is looked up once. Reads, counts, DM numbers and what DataMine had of them stay as they were, and so does dropped.tsv.gz.
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import names
import report

NAMED = "named with the references of "


def rename(data, called, date):
    """Changes the report, and returns the rows (dm, region, reads, name, level and group before, and after) of what is different."""
    changed = []
    for d in data["dm_numbers"]:
        call = called[d["region"], d["sequence"]]
        old = d["name"], d["level"], d["group"]
        d.update(name=call["name"], level=call["level"], group=call["group_"], why=call["why"], names_close=call["close"], matches=json.loads(call["matches"]))
        new = d["name"], d["level"], d["group"]
        if new != old:
            changed.append((d["dm"], d["region"], d["reads"], *old, *new))
    about = data.get("data") or {}                       # the first reports didn't say which data they were made with
    before = about.get("references")
    data["data"] = {**about, "references": date}
    data["notes"] = [n.replace(NAMED + str(before), NAMED + date) for n in data["notes"]]
    return changed


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("reports", "references", "near", "out"):
        p.add_argument(x)
    p.add_argument("--references-of", required=True, metavar="DATE")
    a = p.parse_args()
    reports = {f.parent.name: json.loads(f.read_text()) for f in sorted(Path(a.reports).glob("*/report.json"))}
    references, matches = names.References(a.references, a.near), {}
    for region in ("ITS1", "ITS2"):
        sequences = sorted({d["sequence"] for data in reports.values() for d in data["dm_numbers"] if d["region"] == region})
        found = references.matches({str(i): s for i, s in enumerate(sequences)}, region)
        matches.update({(region, s): found.get(str(i), []) for i, s in enumerate(sequences)})
        print(f"{region}: {len(sequences)} sequences, {len(found)} with a reference", flush=True)
    called = {(r["region"], r["sequence"]): r for r in names.table(matches).to_dict("records")}
    for name, data in reports.items():
        folder = Path(a.out) / name
        folder.mkdir(parents=True)
        changed = rename(data, called, a.references_of)
        report.write(data, folder)
        with open(folder / "changed.tsv", "w", encoding="utf-8", newline="") as f:
            out = csv.writer(f, delimiter="\t", lineterminator="\n")
            out.writerow(["dm_number", "region", "reads", "name_before", "level_before", "group_before", "name", "level", "group"])
            out.writerows(changed)
        groups = Counter((r[5], r[8]) for r in changed if r[5] != r[8])
        print(name, len(data["dm_numbers"]), "DM numbers,", len(changed), "changed;", ", ".join(f"{x} to {y}: {n}" for (x, y), n in groups.most_common()), flush=True)


if __name__ == "__main__":
    main()
