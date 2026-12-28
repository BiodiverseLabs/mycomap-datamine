"""Write the report of a pool that process.py has counted.

  python report.py POOL KNOWN NAMES NEIGHBOURS --title "Pool name" [--about about.json] [--others OTHERS]

KNOWN       region, sequence, copies, samples, studies, neighbour_copies: what DataMine has of the pool's sequences
NAMES       region, sequence, name, level, group_, why, matches (JSON, closest lines of names.table), close (lines found),
            alike (JSON, the species ITS can't tell it from): from names.py
NEIGHBOURS  region, sequence, edits, scored, neighbour, reads, samples, studies: the nearest other sequences in DataMine

about.json  says which data the pool was compared with: {"edition": "2026-12-26-plants", "references": "2026-12-26"}

OTHERS      what other private pools hold of the pool's sequences (pools.py). With it, the report says so without naming any of them, and that this pool counts too

POOL gets a folder `report` with:

    report.json       everything the page shows, for the API
    report.html       the page, which needs nothing else
    dm_numbers.tsv    one line for each DM number
    wells.tsv         reads of each DM number in each well
    reads.tsv         one line for each well: reads by outcome
    dropped.tsv.gz    every read that counts toward no DM number, with its reason and its bases
"""
import argparse
import csv
import gzip
import html
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

import duckdb
import edlib

import process
from names import RULE, UNSURE, marks, taxonomy
from process import COUNTED, ORDER, dm

OLDER_NAMES = "Older names are replaced with those that MycoMap.org uses"
REASONS = {
    "kept": "Exactly a sequence that cleaning kept in the well",
    "matched": "Exactly a sequence that DataMine lists without a likely-error flag",
    "placed": "A kept sequence of the well, with a few read errors",
    "flagged": "Exactly a sequence that DataMine lists as a likely error",
    "repeated": "Read twice or more in this pool, and not in DataMine yet",
    "elsewhere": "Read once in this pool, and also found in another private eDNA project",
    "partial": "Part of one sequence of this pool",
    "shared": "Part of several sequences of this pool, so it counts toward none of them",
    "singleton": "Read once in this pool, and not in DataMine",
    "unmatched": "Cut at one end only, and part of no sequence here",
    "errors": "More than 3% of its bases are expected to be wrong",
    "short": "Under 80 bases of ITS, or it holds letters other than A, C, G and T",
    "edge": "One end of the ITS was not recognized",
    "joined": "Two copies of the ITS joined in one read",
    "no ITS": "No ITS was found",
    "tiny": "Under 150 bases, and no ITS was found",
}
JOINS = ("This pool counts in DataMine. Until it is released, others see its sequences only as found in a private eDNA project, "
         "without its owner, title, places, dates or samples.")
STATUS = {"known": "In DataMine", "flagged": "In DataMine, as a likely error", "new": "New", "repeated": "Repeated here, not in DataMine yet", "elsewhere": "In another private project, not in DataMine yet"}


def rows(query):
    r = duckdb.execute(query)
    names = [d[0] for d in r.description]
    return [dict(zip(names, x)) for x in r.fetchall()]


def build(pool, known, names, neighbours, title, about=None, others=None, taxonomy_of=None):
    info = json.loads((Path(pool) / "wells.json").read_text())
    wells = {w["run"]: w for w in info["wells"]}
    totals = json.loads((Path(pool) / "outcomes.json").read_text())
    in_datamine = {(r["region"], r["sequence"]): r for r in rows(f"select * from '{known}'")}
    called = {(r["region"], r["sequence"]): r for r in rows(f"select * from '{names}'")}
    private = {(r["region"], r["sequence"]): r for r in rows(f"select * from '{others}'")} if others else {}
    near = defaultdict(list)
    # Pieces that stop inside the region have no count of samples, and fit almost anything: they are nobody's neighbour here.
    for r in rows(f"select * from '{neighbours}' where neighbour <> sequence and samples is not null"):
        near[r["region"], r["sequence"]].append({**r, "apart": edlib.align(r["sequence"], r["neighbour"])["editDistance"]})
    for some in near.values():
        some.sort(key=lambda r: (r["edits"] / r["scored"], r["apart"], -r["samples"], r["neighbour"]))
    found = defaultdict(lambda: dict(wells=Counter(), outcomes=Counter(), errors=Counter(), chimeras=Counter()))
    for run, region, target, outcome, reads, error, chimera in duckdb.execute(f"""select run, region, target, outcome, reads, error_of, chimera_of
            from '{pool}/pieces.parquet' where outcome in {COUNTED} order by all""").fetchall():
        f = found[region, target]
        f["wells"][run] += reads
        f["outcomes"][outcome] += reads
        if error:
            f["errors"][dm(error)] += reads
        if chimera:
            f["chimeras"][chimera] += reads
    out = []
    for (region, s), f in found.items():
        have, call = in_datamine.get((region, s)), called.get((region, s), {})
        kept = f["outcomes"]["kept"] + f["outcomes"]["placed"] > 0
        status = ("flagged" if have["neighbour_copies"] is not None else "known") if have else "new" if kept else "elsewhere" if set(f["outcomes"]) == {"elsewhere"} else "repeated"
        samples = defaultdict(int)
        for run, n in f["wells"].items():
            samples[wells[run]["role"], wells[run]["sample"]] += n
        out.append(dict(
            dm=dm(s), region=region, length=len(s), sequence=s, status=status, kept=kept,
            reads=sum(f["wells"].values()), outcomes=dict(f["outcomes"]), partial=f["outcomes"]["partial"],
            samples=sum(role == "sample" for role, _ in samples), wells=len(f["wells"]),
            blank_reads=sum(n for (role, _), n in samples.items() if role == "blank"),
            in_wells=[[run, n] for run, n in f["wells"].most_common()],
            datamine=dict(reads=have["copies"], samples=have["samples"], studies=have["studies"]) if have else None,
            private=dict(reads=other["reads"], samples=other["samples"]) if (other := private.get((region, s))) else None,
            page=bool(have) and have["copies"] > 1,  # DataMine's search and pages hold all but what was read once
            likely_error_of=f["errors"].most_common(1)[0][0] if f["errors"] else "", chimera_of=f["chimeras"].most_common(1)[0][0] if f["chimeras"] else "",
            name=call.get("name") or "", level=call.get("level") or "", group=call.get("group_") or "unclear", why=call.get("why") or "",
            names_close=call.get("close") or 0, matches=json.loads(call.get("matches") or "[]"), cannot_tell_from=json.loads(call.get("alike") or "[]"), **marks(call.get("why")),
            repeat_of=dm(near[region, s][0]["neighbour"]) if status in ("new", "repeated") and near[region, s] and not near[region, s][0]["edits"] else "",
            neighbours=[dict(dm=dm(x["neighbour"]), differences=x["edits"], bases_apart=x["apart"], identity=round(100 * (1 - x["edits"] / x["scored"]), 2), samples=x["samples"], studies=x["studies"])
                        for x in near[region, s][:3]]))
    out.sort(key=lambda d: (-d["reads"], d["dm"]))
    close_variants(out)
    by_well = defaultdict(Counter)
    for run, outcome, n in duckdb.execute(f"select run, outcome, sum(copies)::int from '{pool}/reads.parquet' group by all").fetchall():
        by_well[run][outcome] += n
    listed = [dict(run=r, id=w["id"], plate=w["plate"], well=w["well"], sample=w["sample"], role=w["role"], assumed=w["assumed"], replicate=w["replicate"], kind=w["kind"],
                   reads=sum(by_well[r].values()), counted=sum(by_well[r][o] for o in COUNTED), outcomes=dict(by_well[r])) for r, w in wells.items()]
    about = {k: (about or {}).get(k) for k in ("edition", "references")}
    notes = info["notes"] + ([f"Compared with DataMine's data {about['edition']}, and named with the references of {about['references']}."] if about["edition"] else []) + ([current_names(taxonomy_of)] if taxonomy_of else [])
    return dict(title=title, format=1, joins=others is not None, data=about, cut_with=info["flanks"], named_with=RULE, taxonomy_of=taxonomy_of, notes=notes, reads=sum(totals.values()), counted=sum(totals[o] for o in COUNTED),
                outcomes=[dict(outcome=o, reads=totals[o], counted=o in COUNTED, meaning=REASONS[o]) for o in ORDER], wells=listed, dm_numbers=out)


def current_names(taxonomy_of):
    return f"{OLDER_NAMES}, as of {taxonomy_of[:10]}."


def close_variants(listed):
    """Says which kept sequences are one or two bases from one with five times their reads that is in all of their wells: another copy of the gene in the same
    organism, a close relative, or a mistake that cleaning missed. Reads alone can't tell which."""
    kept = [d for d in listed if d["kept"]]                                   # most reads first
    wells = {d["dm"]: {run for run, _ in d["in_wells"]} for d in kept}
    for d in listed:
        d["variant_of"] = ""
    for i, d in enumerate(kept):
        for limit in (1, 2):
            for other in kept[:i]:
                if other["reads"] < 5 * d["reads"]:
                    break
                if other["region"] == d["region"] and abs(other["length"] - d["length"]) <= limit and wells[d["dm"]] <= wells[other["dm"]] \
                        and edlib.align(d["sequence"], other["sequence"], k=limit)["editDistance"] == limit:
                    d["variant_of"], d["variant_differences"] = other["dm"], limit
                    break
            if d["variant_of"]:
                break


def write_dropped(pool, path, wells):
    """Every read that counts toward nothing. A read is in the well's file as many times as `copies`."""
    con, n = duckdb.connect(), 0
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        out = csv.writer(f, delimiter="\t", lineterminator="\n")
        out.writerow(["well", "sample", "copies", "length", "reason", "explanation", "read"])
        for run, w in wells.items():
            reads = f"{pool}/runs/{run}.reads.parquet"
            if not os.path.exists(reads):
                continue
            for outcome, copies, length, s in con.execute(f"""select o.outcome, o.copies, o.length, r.sequence from '{pool}/reads.parquet' o join '{reads}' r using (read_no)
                    where o.run = '{run}' and o.outcome not in {COUNTED} order by o.outcome, o.copies desc, o.read_no""").fetchall():
                out.writerow([w["id"], w["sample"], copies, length, outcome, REASONS[outcome], s])
                n += copies
    return n


def write_tables(data, folder):
    def table(name, head, lines):
        with open(folder / name, "w", encoding="utf-8", newline="") as f:
            out = csv.writer(f, delimiter="\t", lineterminator="\n")
            out.writerow(head)
            out.writerows(lines)
    wells = {w["run"]: w for w in data["wells"]}
    table("dm_numbers.tsv", ["dm_number", "region", "length", "status", "reads", "samples", "wells", "reads_in_blanks", "partial_reads", "datamine_reads", "datamine_samples",
                             "datamine_studies", "tentative_name", "name_level", "likely_group", "name_rests_on", "closest_reference", "reference_kind", "percent_identity",
                             "bases_compared", "one_base_from", "possible_chimera_of", "close_variant_of", "nearest_in_datamine", "nearest_identity", "nearest_bases_apart", "only_repeat_lengths_from", "sequence", "datamine_page", "other_private_samples", "its_cannot_tell_from", "weak_samples", "weak_reads"],
          ([d["dm"], d["region"], d["length"], STATUS[d["status"]], d["reads"], d["samples"], d["wells"], d["blank_reads"], d["partial"],
            *([d["datamine"][k] for k in ("reads", "samples", "studies")] if d["datamine"] else ["", "", ""]), d["name"] and f"{d['name']} (tentative)", d["level"], d["group"], d["why"],
            *([m["name"] + " " + m["record"], kind(m), f"{m['identity']:.2f}", m["compared"]] if (m := (d["matches"] or [None])[0]) else ["", "", "", ""]),
            d["likely_error_of"], d["chimera_of"], d["variant_of"], *([d["neighbours"][0][k] for k in ("dm", "identity", "bases_apart")] if d["neighbours"] else ["", "", ""]), d["repeat_of"], d["sequence"], "yes" if d.get("page") else "no", d["private"]["samples"] if d.get("private") else "", "; ".join(d.get("cannot_tell_from") or []), d.get("weak_samples", ""), d.get("weak_reads", "")] for d in data["dm_numbers"]))
    table("wells.tsv", ["dm_number", "region", "well", "sample", "role", "reads", "weak_find"],
          ([d["dm"], d["region"], wells[r]["id"], wells[r]["sample"], wells[r]["role"], n, weak] for d in data["dm_numbers"]
           for these, weak in ((d["in_wells"], ""), (d.get("weak_wells", []), "yes")) for r, n, *_ in these))
    table("reads.tsv", ["well", "sample", "role", "role_assumed", "reads", "counted", *ORDER],
          ([w["id"], w["sample"], w["role"], "yes" if w["assumed"] else "no", w["reads"], w["counted"], *(w["outcomes"].get(o, 0) for o in ORDER)] for w in data["wells"]))


def kind(match):
    return {"type": "type", "specimen": "specimen", "voucher": "specimen", UNSURE: "specimen, not validated"}.get(match["mark"], "other reference") + f", {match['source'].replace(' type', '').replace(' specimen', '')}"


def write(data, folder):
    """Every file of the report but the dropped reads."""
    for d in data["dm_numbers"]:
        for m in d["matches"]:
            m["kind"] = kind(m)
    write_tables(data, folder)
    text = json.dumps(data, separators=(",", ":"))
    (folder / "report.json").write_text(text)
    page = (process.HERE / "report.html").read_text(encoding="utf-8")
    (folder / "report.html").write_text(page.replace("{{title}}", html.escape(data["title"])).replace("{{private}}", html.escape(JOINS) if data.get("joins") else "This pool is not in DataMine's public data or counts.").replace("{{data}}", text.replace("<", "\\u003c")), encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for x in ("pool", "known", "names", "neighbours"):
        p.add_argument(x)
    p.add_argument("--title", required=True)
    p.add_argument("--about", help="a JSON file that says which data the pool was compared with")
    p.add_argument("--taxonomy", help="the list of current names that names.py used, for its date")
    p.add_argument("--others", help="what other private pools hold of it, from pools.py")
    a = p.parse_args()
    folder = Path(a.pool) / "report"
    folder.mkdir(exist_ok=True)
    data = build(a.pool, a.known, a.names, a.neighbours, a.title, json.loads(Path(a.about).read_text()) if a.about else None, a.others, taxonomy(a.taxonomy)[0] if a.taxonomy else None)
    dropped = write_dropped(a.pool, folder / "dropped.tsv.gz", {w["run"]: w for w in data["wells"]})
    if dropped != data["reads"] - data["counted"]:
        raise SystemExit(f"{dropped} reads are listed as dropped, but {data['reads'] - data['counted']} were not counted")
    write(data, folder)
    status = Counter(d["status"] for d in data["dm_numbers"])
    (Path(a.pool) / "summary.json").write_text(json.dumps(dict(reads=data["reads"], counted=data["counted"], dropped=dropped, wells=len(data["wells"]),
        dm_numbers=len(data["dm_numbers"]), named_with=RULE, **{s: status[s] for s in STATUS})))
    print(f"{len(data['dm_numbers'])} DM numbers, {data['counted']} of {data['reads']} reads counted, {dropped} listed as dropped")


if __name__ == "__main__":
    main()
