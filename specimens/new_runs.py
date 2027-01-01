"""Clean all reads of the wells of MycoMap.org's new runs, one run at a time, as its list says that they are ready.

    DATAMINE_KEY=... python new_runs.py EDITION REPORTS_DIR --flanks flanks.tsv --references FOLDER --near NEAR --only Run167 [--jobs 2] [--site SITE]

REPORTS_DIR/reports.sqlite holds the list, which ../site/edition/run_reports.py keeps up. This takes the oldest run whose reads are ready and were not cleaned,
or changed since, and leaves REPORTS_DIR/wells/ID with what the report and the site need of it: finds, links, wells and names as wells.py writes them, and
reads.json without addresses or bases. Until then the report covers the run's saved sequences. Prints nothing if there is nothing to do.
--only names the runs it may take, by their numbers on MycoMap.org or their names, with commas between them, or is `all`.
`Run171+` in it stands for Run171 and every run of that kind with a higher number, also those still to come.
A run that was read with another list of flanks than the one now comes again, after those that were never read.
A run that fails goes behind the others, and after 3 tries it is left until its reads change. REPORTS_DIR/wells/.tries.json counts them.

A well comes with reads only if a sequence made from it is public or in the Trash, and none is hidden. Those of eDNA and empty wells never come.
A read that lies in the files of two wells counts in one of them at most (wells.HOME).

If the folder REPORTS_DIR/originals is there, a run's original files are left in it as one archive, with the list that says which well and specimen each belongs to.
../site/deploy/originals.py sends it to private storage and deletes it. The same files are left there only once: REPORTS_DIR/originals/.kept.json has what was.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import duckdb

sys.path[:0] = [str(Path(__file__).parent)]
import wells  # noqa: E402

SITE = "https://mycomap.org"
TRIES = 3
KEPT = ("finds.parquet", "links.parquet", "wells.parquet", "names.parquet", "wells.json")


def files_of(entry):
    """The checksums of a run's reads: the same ones need no reading again."""
    return sorted(r["md5"] for w in entry["wells"] for r in w.get("reads") or ())


def tries_of(reports):
    """{run: [the checksums of its reads, how often it was begun]}, for those that were not finished."""
    path = Path(f"{reports}/wells/.tries.json")
    return json.loads(path.read_text()) if path.exists() else {}


def note_tries(reports, run, files=None):
    """Counts one more try of a run before it begins, so that one that is killed counts too. Without files the run is done."""
    tries = tries_of(reports)
    was, n = tries.pop(str(run), (None, 0))
    if files is not None:
        tries[str(run)] = [files, n + 1 if was == files else 1]
    path = Path(f"{reports}/wells/.tries.json")
    path.with_suffix(".new").write_text(json.dumps(tries))
    path.with_suffix(".new").replace(path)


def cut_with(reports, run):
    """The list of flanks that a run was read with."""
    path = Path(f"{reports}/wells/{run}/wells.json")
    return json.loads(path.read_text()).get("flanks") if path.exists() else None


def may_be_read(run, name, allowed):
    """Whether the list names this run: by its number on MycoMap.org, by its name, by `all`, or by a name with a plus, from which on all are read."""
    if {"all", str(run), name} & allowed:
        return True
    kind = re.match(r"([^\d]+)(\d+)(?!\d)", name)
    return bool(kind) and any(first and first[1] == kind[1] and int(first[2]) <= int(kind[2]) for first in (re.fullmatch(r"([^\d]+)(\d+)\+", x) for x in allowed))


def next_run(reports, only="all", flanks=None):
    """The run to read now: the one that was tried least, of these one that was never read, and then the oldest. Fails if all that is left was tried too often.
    With `flanks`, the name of the list in use, a run that was read with another one is read again."""
    waiting, tries = [], tries_of(reports)
    allowed = {x.strip() for x in only.split(",")}
    db = sqlite3.connect(f"file:{reports}/reports.sqlite?mode=ro", uri=True)
    try:
        for run, entry in db.execute("select id, entry from run order by id"):
            entry = json.loads(entry)
            if entry.get("removed") or entry.get("reads_status") != "ready" or not files_of(entry) or not may_be_read(run, entry["name"], allowed):
                continue
            done = f"{reports}/wells/{run}/reads.json"
            had = json.loads(Path(done).read_text()) if os.path.exists(done) else {}
            if had.get("files") != files_of(entry) or not had.get("apart") or flanks and cut_with(reports, run) != flanks:  # `apart`: before, reads that lie in two wells counted in both
                was, n = tries.get(str(run), (None, 0))
                waiting.append((n if was == files_of(entry) else 0, had.get("files") == files_of(entry), run))
    finally:
        db.close()
    if waiting and min(waiting)[0] >= TRIES:
        sys.exit(f"the reads of these runs could not be cleaned in {TRIES} tries: {', '.join(str(run) for *_, run in sorted(waiting))}")
    return min(waiting)[-1] if waiting else None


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
    return {"run": entry["name"], "id": entry["id"], "version": entry["version"], "reads_from": "whole wells", "apart": True, "files": files_of(entry), "sequences": sequences, "wells": listed}


def keep_originals(reports, entry, work):
    """Leaves the run's files and what the list says of them as one archive to be sent to private storage, if they were not kept before."""
    folder = Path(f"{reports}/originals")
    if not folder.is_dir():
        return None
    kept = folder / ".kept.json"
    had, now = json.loads(kept.read_text()) if kept.exists() else {}, hashlib.sha256("".join(files_of(entry)).encode()).hexdigest()
    if had.get(str(entry["id"])) == now:
        return None
    listed = {**entry, "wells": [{**w, "reads": [{k: v for k, v in r.items() if k != "url"} for r in w.get("reads") or ()]} for w in entry["wells"]]}
    Path(f"{work}/entry.json").write_text(json.dumps(listed))
    name = f"run-{entry['id']}-version-{entry['version']}-{now[:12]}.tar"
    with tarfile.open(folder / f".{name}", "w") as t:
        t.add(f"{work}/entry.json", "entry.json")
        for path in sorted(Path(f"{work}/files").iterdir()):
            t.add(path, f"files/{path.name}")
    os.chmod(folder / f".{name}", 0o600)
    os.rename(folder / f".{name}", folder / name)
    kept.with_suffix(".new").write_text(json.dumps(had | {str(entry["id"]): now}))
    kept.with_suffix(".new").replace(kept)
    return name


def main(edition, reports, flanks, references, near, jobs, site=SITE, only="all"):
    run = next_run(reports, only, Path(flanks).stem)
    entry = run and ask(site, run, os.environ.get("DATAMINE_KEY", ""))
    if not entry or entry.get("reads_status") != "ready":
        return None
    os.makedirs(f"{reports}/wells", exist_ok=True)
    with tempfile.TemporaryDirectory(dir=f"{reports}/wells", prefix=".cleaning-") as work:
        note_tries(reports, run, files_of(entry))
        info = to_read(entry, f"{edition}/vouchers/voucher_sequences.parquet")
        Path(f"{work}/reads.json").write_text(json.dumps(info))
        wells.fetch(work, 4)
        wells.cut(work, flanks, jobs, apart=True)
        wells.sort(work, flanks, jobs)
        wells.name(work, references, near)
        keep_originals(reports, entry, work)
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
        note_tries(reports, run)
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
