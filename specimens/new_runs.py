"""Clean all reads of the wells of MycoMap.org's new runs, one run at a time, as its list says that they are ready.

    DATAMINE_KEY=... python new_runs.py EDITION REPORTS_DIR --flanks flanks.tsv --references FOLDER --near NEAR --only Run167 [--jobs 2] [--site SITE]

REPORTS_DIR/reports.sqlite holds the list, which ../site/edition/run_reports.py keeps up. This takes the oldest run whose reads are ready and were not cleaned,
or changed since, and leaves REPORTS_DIR/wells/ID with what the report and the site need of it: finds, links, wells and names as wells.py writes them, and
reads.json without addresses or bases. Until then the report covers the run's saved sequences. Prints nothing if there is nothing to do.
--only names the runs it may take, with commas between them, or is `all`.

A well comes with reads only if a sequence made from it is public or in the Trash, and none is hidden. Those of eDNA and empty wells never come.
"""
import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import duckdb

sys.path[:0] = [str(Path(__file__).parent)]
import wells  # noqa: E402

SITE = "https://mycomap.org"
KEPT = ("finds.parquet", "links.parquet", "wells.parquet", "names.parquet", "wells.json")


def files_of(entry):
    """The checksums of a run's reads: the same ones need no reading again."""
    return sorted(r["md5"] for w in entry["wells"] for r in w.get("reads") or ())


def next_run(reports, only="all"):
    allowed = {x.strip() for x in only.split(",")}
    db = sqlite3.connect(f"file:{reports}/reports.sqlite?mode=ro", uri=True)
    try:
        for run, entry in db.execute("select id, entry from run order by id"):
            entry = json.loads(entry)
            if entry.get("removed") or entry.get("reads_status") != "ready" or not files_of(entry) or not {"all", entry["name"]} & allowed:
                continue
            done = f"{reports}/wells/{run}/reads.json"
            if not os.path.exists(done) or json.loads(Path(done).read_text())["files"] != files_of(entry):
                return run
    finally:
        db.close()


def ask(site, run, key):
    """The run as it is now. The addresses of its reads are good for a day."""
    request = urllib.request.Request(f"{site}/api/runs/{run}", headers={"User-Agent": "datamine-server", "X-DataMine-Key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as r:
            answer = json.load(r)
        return answer.get("run", answer)
    except urllib.error.HTTPError as e:
        if e.code in (404, 429, 500, 502, 503, 504):
            return None
        sys.exit(f"MycoMap.org refused to give run {run}: status {e.code}")
    except OSError:
        return None


def to_read(entry, vouchers):
    """RUN/reads.json as wells.py takes it. The sequences are all public ones of the run's specimens, of other runs too, because the validated one may be of another."""
    listed = [dict(plate=w["plate"], well=w["well"], kind=w["kind"], observation=w.get("observation") or "", sequences=w.get("sequences") or [], reads=w["reads"]) for w in entry["wells"] if w.get("reads")]
    specimens = sorted({w["observation"] for w in listed} - {""})
    places = {i: (w["plate"], w["well"]) for w in listed for i in w["sequences"]}
    rows = duckdb.execute(f"select substr(mm_id, 3)::bigint, observation, record_read, flags, sequence from '{vouchers}' where observation in (select unnest(?))", [specimens]).fetchall()
    sequences = [dict(id=i, observation=o, record_read=read or "", flags=[f.strip().lower() for f in re.split("[,;]", flags or "") if f.strip()], bases=bases, fastq=[],
                      plate=str(places[i][0]) if i in places else "", well=places[i][1] if i in places else "") for i, o, read, flags, bases in rows]
    # wells.py goes by the exact flag, and MycoMap.org writes them in several ways.
    for s in sequences:
        s["flags"] = [("wrong" if "wrong" in f else "contaminant" if re.search("contaminant|non[-_ ]?target", f) else f) for f in s["flags"]]
    return {"run": entry["name"], "id": entry["id"], "version": entry["version"], "reads_from": "whole wells", "files": files_of(entry), "sequences": sequences, "wells": listed}


def main(edition, reports, flanks, references, near, jobs, site=SITE, only="all"):
    run = next_run(reports, only)
    entry = run and ask(site, run, os.environ.get("DATAMINE_KEY", ""))
    if not entry or entry.get("reads_status") != "ready":
        return None
    os.makedirs(f"{reports}/wells", exist_ok=True)
    with tempfile.TemporaryDirectory(dir=f"{reports}/wells", prefix=".cleaning-") as work:
        info = to_read(entry, f"{edition}/vouchers/voucher_sequences.parquet")
        Path(f"{work}/reads.json").write_text(json.dumps(info))
        wells.fetch(work, 4)
        wells.cut(work, flanks, jobs)
        wells.sort(work, flanks, jobs)
        wells.name(work, references, near)
        os.mkdir(f"{work}/done")
        for name in KEPT:
            os.rename(f"{work}/{name}", f"{work}/done/{name}")
        kept = {k: v for k, v in info.items() if k not in ("sequences", "wells")}
        Path(f"{work}/done/reads.json").write_text(json.dumps(kept))
        os.chmod(f"{work}/done", 0o755)
        target = f"{reports}/wells/{run}"
        if os.path.exists(target):
            shutil.rmtree(target)
        os.rename(f"{work}/done", target)
    print(f"the reads of run {run} are cleaned")
    return run


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("edition")
    p.add_argument("reports")
    for x in ("flanks", "references", "near"):
        p.add_argument(f"--{x}", required=True)
    p.add_argument("--only", required=True)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--site", default=SITE)
    a = p.parse_args()
    main(os.path.realpath(a.edition), a.reports, a.flanks, a.references, a.near, a.jobs, a.site, a.only)
