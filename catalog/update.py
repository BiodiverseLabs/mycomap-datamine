"""Bring the catalog up to date: find new, changed and withdrawn runs and say what changed.

    python update.py --state state --work work --date 2026-12-29

STATE is what one update hands to the next: ENA records (raw/ena), NCBI's rows of the runs we know, calls.csv, the last catalog tables
and withdrawn.parquet. Without earlier ENA records, everything is downloaded once.
WORK can be deleted afterwards. Nothing in STATE is replaced until the whole update has succeeded.

NCBI publishes its run metadata only as one full copy, so each file is downloaded, reduced to the rows
build.py can use, and deleted. ENA is asked only for records that changed since the last update,
and each time for the whole lists of fungal runs and of files named for ITS.
"""
import argparse
import csv
import datetime as dt
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import duckdb

import rules

HERE = Path(__file__).resolve().parent
FIRST_ROWS = HERE.parent / "seed/ncbi_kept.parquet"  # for the first update, from NCBI's copy of 2026-12-22
BUCKET = "https://sra-pub-metadata-us-east-1.s3.amazonaws.com"
ENA = "https://www.ebi.ac.uk/ena/portal/api/search"
SARS2 = "Severe acute respiratory syndrome coronavirus 2"
EMAIL = r"[^\s@]+@[^\s@]+\.[A-Za-z]{2,}"
OVERLAP_DAYS = 7       # ENA is asked again for the days before the last update,
LATE_DAYS = 60         # and for everything released this recently, because it copies NCBI's records with a delay
CARRY_DAYS = 60        # rows of all runs released this recently are kept, in case NCBI's next copy is an older one
MAX_MISSING = 0.05     # more than this share of the runs we know absent from NCBI's copy means a broken download,
MANY_MISSING = 50_000  # if it is also more than this many; the seed holds only such runs
LATE_COPY_DAYS = 7     # say so in the notes when NCBI's copy ends longer ago than this
COMMON_DAY = 100       # NCBI's copy reaches as far as the last day with this many releases; single dates can be wrong
ROUNDS = 8             # most times to open runs of mixed groups and rebuild
SMALL_ROUND = 50       # after opening fewer than this, leave the rest for next week instead of rebuilding again
RETRY_DAYS = 60        # a new run whose reads could not be opened is tried again for this long
MAX_WITHDRAWN = 0.02   # more than this share gone at once means a broken download, not withdrawals
TABLES = ("runs", "samples", "studies", "unscreened", "sample_units")
# Record fields worth reporting. Sizes and links are left out: archives recompute them.
FIELDS = ("study", "bioproject", "biosample", "organism", "country", "state", "lat", "lon", "collection_date",
          "isolation_source", "host", "env_broad", "env_local", "env_medium", "its_region", "its_target", "evidence",
          "library_name", "sample_name", "experiment_title", "protocol", "target_gene", "status")


def curl(*args, tries=5):
    for n in range(tries):
        r = subprocess.run(["curl", "-sSf", *map(str, args)], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        time.sleep(30 * (n + 1))  # ENA can be down for some minutes
    raise RuntimeError(f"download failed: {r.stderr.strip()[:300]}")


# ---------------------------------------------------------------- NCBI

def ncbi_keys():
    listing = curl(f"{BUCKET}/?list-type=2&prefix=sra/metadata/&max-keys=1000")
    if "<IsTruncated>true" in listing:
        raise RuntimeError("NCBI's file listing no longer fits on one page")
    keys = sorted(k for k in re.findall(r"<Key>([^<]+)</Key>", listing) if not k.endswith("/"))
    if not keys:
        raise RuntimeError("NCBI's bulk metadata folder is empty")
    return keys


def reduce_file(key, raw, work, previous):
    """Download one bulk file, keep the rows build.py can use, and note which known runs are still public."""
    name = key.rsplit("/", 1)[-1]
    kept, seen, full = raw / "ncbi" / name, work / "seen" / f"{name}.parquet", work / f"{name}.full"
    if kept.exists() and seen.exists():
        return name
    curl("-o", full, f"{BUCKET}/{key}")
    con = duckdb.connect()
    con.execute("set threads=1")
    rules.register(con)
    if previous:
        known = f"select f.acc, f.consent from read_parquet('{full}') f semi join read_parquet('{previous}') p on p.run = f.acc"
    else:
        known = "select '' acc, '' consent where false"
    con.execute(f"copy ({known}) to '{seen}' (format parquet)")
    # At least the runs load() in build.py takes, for every country. Small environmental runs are kept whatever
    # they are filed as, because some fungal ITS studies are filed as WGS or RNA-Seq, and so is every run whose file is named for ITS.
    named = f"""or acc in (select run_accession from read_csv('{raw}/ena/file_names_*.tsv', delim='\t', header=true, quote='', escape='',
        all_varchar=true))""" if list((raw / "ena").glob("file_names_*.tsv")) else ""
    part = kept.with_name(f".part.{name}")
    con.execute(f"""copy (select * exclude (jattr) from read_parquet('{full}')
        where consent = 'public' and organism is distinct from '{SARS2}'
          and (assay_type in ('AMPLICON', 'OTHER', 'POOLCLONE')
               or (mbases <= 500 and organism ilike '%metagenom%')
               or {rules.SAYS_FUNGI} or acc in {rules.found_runs()}
               or is_its(coalesce(library_name, '') || ' | ' || coalesce(sample_name, ''))
               {named}))
        to '{part}' (format parquet, compression zstd)""")
    part.rename(kept)
    full.unlink()
    return name


def fetch_ncbi(raw, work, previous, jobs):
    keys = ncbi_keys()
    (raw / "ncbi").mkdir(parents=True, exist_ok=True)
    (work / "seen").mkdir(exist_ok=True)
    names = {k.rsplit("/", 1)[-1] for k in keys}
    for old in (raw / "ncbi").iterdir():  # left by an interrupted update from an earlier copy
        if old.name not in names:
            old.unlink()
    with ProcessPoolExecutor(jobs) as pool:
        list(pool.map(reduce_file, keys, *([x] * len(keys) for x in (raw, work, previous))))
    if ncbi_keys() != keys:
        raise RuntimeError("NCBI replaced its files during the download; run the update again")
    return carry_over(raw, work)


def carry_over(raw, work):
    """Add runs we know that this copy of NCBI's files lacks although they are public. Returns the last day the copy covers.

    Being absent does not mean being withdrawn. The copy of 2026-12-23 ended on December 8, although the one of the day before
    had later runs, and it lacked about 1 in 200 older runs, too. Rows of the runs we know wait in raw/ncbi_kept*.parquet, from
    save_rows, and in the seed. Runs later than the copy reaches are added; for the others ENA says whether they are still public.
    """
    con, extra = duckdb.connect(), raw / "ncbi/carried_over"
    extra.unlink(missing_ok=True)
    reach = con.execute(f"""select max(day) from (select releasedate::date as day from read_parquet('{raw}/ncbi/*')
        where releasedate::date <= current_date group by 1 having count(*) >= {COMMON_DAY})""").fetchone()[0]
    kept = [str(f) for f in (*sorted(raw.glob("ncbi_kept*.parquet")), FIRST_ROWS) if f.exists()]
    if not kept or not reach:
        return reach
    con.execute(f"""create table missing as select * from read_parquet({kept}, union_by_name=true)
        where acc not in (select acc from read_parquet('{raw}/ncbi/*')) qualify row_number() over (partition by acc) = 1""")
    older = [r for (r,) in con.execute(f"select acc from missing where releasedate::date <= date '{reach}'").fetchall()]
    known = con.execute(f"select count(distinct acc) from read_parquet({kept}, union_by_name=true)").fetchone()[0]
    if len(older) > max(MANY_MISSING, MAX_MISSING * known):
        raise RuntimeError(f"NCBI's copy lacks {len(older):,} of {known:,} runs, which is too many to believe. Nothing was replaced.")
    public = still_public(older, work)
    con.execute("create table public as select unnest(?::varchar[]) acc", [sorted(public)])
    con.execute(f"delete from missing where releasedate::date <= date '{reach}' and acc not in (from public)")
    n = con.execute("select count(*) from missing").fetchone()[0]
    print(f"NCBI's copy ends on {reach}. Added {n - len(public):,} later runs, and {len(public):,} of {len(older):,} others it lacks, "
          "which ENA says are public", flush=True)
    if n:
        # NCBI may have added or dropped a column since
        con.execute(f"create table rows as select * from read_parquet('{raw}/ncbi/*') limit 0")
        both = [c for (c,) in con.execute("""select column_name from duckdb_columns() where table_name in ('rows', 'missing')
            group by 1 having count(*) = 2""").fetchall()]
        con.execute(f"insert into rows by name select {', '.join(both)} from missing")
        con.execute(f"copy rows to '{extra}' (format parquet, compression zstd)")
        con.execute(f"copy (select acc, consent from rows) to '{work}/seen/carried_over.parquet' (format parquet)")
    return reach


def still_public(runs, work):
    """Those of `runs` that ENA lists. Asked twice about the ones it leaves out, because its answers can be cut short.

    Without an answer, runs count as public: the next update asks again."""
    found = set()
    for _ in range(2):
        ask = [r for r in runs if r not in found]
        for i in range(0, len(ask), 1000):
            (work / "ask.txt").write_text("result=read_run&fields=run_accession&format=tsv&limit=0&includeAccessionType=run"
                                          "&includeAccessions=" + ",".join(ask[i:i + 1000]))
            try:
                found.update(curl("-m", 300, ENA, "-d", f"@{work}/ask.txt").split()[1:])
            except RuntimeError as e:
                print(f"ENA did not say which of {len(ask) - i:,} runs are public, so they are kept: {e}", flush=True)
                return found & set(runs) | set(ask[i:])
    return found & set(runs)


def save_rows(raw, runs, target):
    """Keep NCBI's rows of the runs in the parquet file `runs`, and of all recent ones, for carry_over in the next update."""
    # The workflow publishes this file, so submitters' email addresses are taken out.
    duckdb.execute(f"""copy (select * replace (if(regexp_matches(center_name, '{EMAIL}'), null, center_name) as center_name,
          list_filter(attributes, lambda a: not a.k like '%email%' and not regexp_matches(coalesce(a.v, ''), '{EMAIL}')) as attributes)
        from read_parquet('{raw}/ncbi/*') where releasedate::date >= current_date - {CARRY_DAYS} or acc in (select run from read_parquet('{runs}')))
        to '{target}' (format parquet, compression zstd)""")


# ---------------------------------------------------------------- ENA

def fetch_script_fields():
    """The fields fetch.sh asks ENA for, so that both always ask for the same ones."""
    text = (HERE / "fetch.sh").read_text()
    runs = re.search(r"^\s+(run_accession,\S+)$", text, re.M).group(1)
    studies = re.search(r"^\s+(study_accession,\S+)$", text, re.M).group(1)
    return runs, studies


def fetch_file_names(raw, work):
    """The submitted files named for ITS, with the queries and fields of file_names in fetch.sh. ENA cannot say which are new."""
    text = (HERE / "fetch.sh").read_text()
    fields = re.search(r'"\$2" (run_accession,\S+)$', text, re.M).group(1)
    queries = re.findall(r"\|\| file_names (\w+) '([^']+)'$", text, re.M)
    if not queries:
        raise RuntimeError("fetch.sh no longer lists the file_names queries as expected")
    for name, query in queries:
        ena("read_run", query, fields, work / f"{name}.all")
        with open(work / f"{name}.all", "rb") as fh, open(work / f"{name}.tsv", "wb") as out:
            out.write(fh.readline())
            out.writelines(line for line in fh if b"its" in line.lower())
        (work / f"{name}.all").unlink()
        shutil.move(work / f"{name}.tsv", raw / f"ena/{name}.tsv")


def ena(result, query, fields, path, tries=4):
    """Save ENA's answer. It sometimes sends only part of one without an error, so the rows are compared with its own count."""
    ask = ["-d", f"result={result}", "--data-urlencode", f"query={query}"]
    for n in range(tries):
        time.sleep(30 * n)
        count = int(curl("-m", 300, ENA.removesuffix("search") + "count", *ask).split()[-1])
        curl("-m", 1500, "--compressed", ENA, *ask, "-d", f"fields={fields}", "-d", "format=tsv", "-d", "limit=0", "-o", path)
        with open(path, "rb") as fh:
            if fields.split(",")[0].encode() not in fh.readline().split(b"\t")[0]:
                raise RuntimeError(f"ENA did not answer with a table for: {query}")
            rows = sum(1 for _ in fh)
        if rows >= count - 10:  # a few may have been withdrawn in between
            return
        print(f"ENA sent {rows:,} of {count:,} records; asking again", flush=True)
    raise RuntimeError(f"ENA keeps sending part of its answer for: {query}")


def replace_records(folder, new, name):
    """Put the records in `new` into `folder` as NAME.tsv.gz and drop older copies of them from the other files."""
    with open(new, "rb") as fh:
        header = fh.readline()
        fresh = {line.split(b"\t", 1)[0].strip() for line in fh}
    if not fresh:
        return 0
    for old in sorted(folder.glob("*.tsv.gz")):
        with gzip.open(old, "rb") as fh:
            if fh.readline() != header:
                raise RuntimeError(f"{old.name} has other columns than ENA's answer; start again without raw/ena")
            lines = fh.readlines()
        keep = [x for x in lines if x.split(b"\t", 1)[0].strip() not in fresh]
        if len(keep) < len(lines):
            write_gz(old, [header, *keep])
    with open(new, "rb") as fh:
        write_gz(folder / f"{name}.tsv.gz", fh)
    return len(fresh)


def write_gz(path, lines):
    part = path.with_suffix(".part")
    with gzip.open(part, "wb", compresslevel=5) as out:
        out.writelines(lines)
    part.rename(path)


def fetch_ena(raw, work, since, today):
    """Changed records since the last update, or everything when there is no earlier copy."""
    run_fields, study_fields = fetch_script_fields()
    if since is None:
        subprocess.run(["bash", HERE / "fetch.sh", raw], check=True, env={**os.environ, "SKIP_NCBI": "1"})
        return {"ena_runs_changed": None, "ena_studies_changed": None}
    recent = f"(last_updated>={since - dt.timedelta(OVERLAP_DAYS)} OR first_public>={since - dt.timedelta(LATE_DAYS)})"
    ena("read_run", f'library_strategy="AMPLICON" AND NOT tax_id=2697049 AND {recent}', run_fields, work / "ena_runs.tsv")
    ena("study", recent[1:-1], study_fields, work / "ena_studies.tsv")
    ena("read_run", 'library_strategy="AMPLICON" AND tax_tree(4751)', "run_accession,scientific_name", work / "fungal_taxa.tsv")
    shutil.move(work / "fungal_taxa.tsv", raw / "ena/fungal_taxa.tsv")
    fetch_file_names(raw, work)
    return {"ena_runs_changed": replace_records(raw / "ena/amplicon", work / "ena_runs.tsv", f"update-{today}"),
            "ena_studies_changed": replace_records(raw / "ena/studies", work / "ena_studies.tsv", f"update-{today}")}


# ---------------------------------------------------------------- opening reads

def drop_retries(calls, runs, today):
    """Forget failed attempts on recent runs: reads can reach the public bucket after the metadata does.

    Always writes the file anew, with one kind of line ending, because DuckDB cannot read a mix of two."""
    if not calls.exists():
        return
    recent = {r for (r,) in duckdb.execute("select run from read_parquet(?) where released >= ?",
                                           [str(runs), today - dt.timedelta(days=RETRY_DAYS)]).fetchall()} if runs.exists() else set()
    with calls.open(newline="") as fh:
        reader = csv.DictReader(fh)
        rows, names = list(reader), reader.fieldnames
    keep = [r for r in rows if r["status"] in ("ok", "bad accession") or r["run"] not in recent]
    with calls.open("w", newline="") as fh:
        w = csv.DictWriter(fh, names, lineterminator="\n")
        w.writeheader()
        w.writerows(keep)


def newest_first(todo, runs, calls, limit, target):
    """Write to `target` up to `limit` runs of a list that are not opened yet, newest first. Returns how many, and how many are left."""
    done = {r["run"] for r in csv.DictReader(calls.open())} if calls.exists() else set()
    order = dict(duckdb.execute("select run, released from read_parquet(?)", [str(runs)]).fetchall())
    wanted = [r["run"] for r in csv.DictReader(todo.open()) if r["run"] not in done]
    wanted.sort(key=lambda r: order.get(r) or dt.date.max, reverse=True)
    with target.open("w", newline="") as fh:
        csv.writer(fh).writerows([["run"], *([r] for r in wanted[:limit])])
    return len(wanted[:limit]), max(len(wanted) - limit, 0)


# ---------------------------------------------------------------- what changed

def compare(con, old, new, seen, today):
    """Tables `added`, `gone` and `changed` between two runs.parquet files."""
    con.execute(f"create or replace view o as from read_parquet('{old}')")
    con.execute(f"create or replace view n as from read_parquet('{new}')")
    con.execute("create or replace table added as select n.* from n anti join o using (run)")
    con.execute(f"""create or replace table gone as
        select o.run, o.study, o.bioproject, o.biosample, o.status, o.released, date '{today}' noticed,
          case when s.acc is null then 'withdrawn' when s.consent <> 'public' then 'no longer public'
               else 'record changed, no longer matches' end reason
        from o anti join n using (run) left join (select acc, any_value(consent) consent
          from read_parquet('{seen}/*.parquet') group by 1) s on s.acc = o.run""")
    have = [set(r[0] for r in con.execute(f"describe {t}").fetchall()) for t in ("o", "n")]
    fields = [f for f in FIELDS if f in have[0] and f in have[1]]
    con.execute("create or replace table changed as " + " union all ".join(
        f"""select run, n.study study, '{f}' field, o."{f}"::varchar old, n."{f}"::varchar new
            from o join n using (run) where o."{f}" is distinct from n."{f}" """ for f in fields))


def check(con, old_count):
    withdrawn = con.execute("select count(*) from gone where reason <> 'record changed, no longer matches'").fetchone()[0]
    if old_count and withdrawn > max(50, MAX_WITHDRAWN * old_count):
        raise RuntimeError(f"{withdrawn} of {old_count} runs look withdrawn, which is too many to believe. Nothing was replaced.")


def late_copy(reach, today):
    """A line for the notes when NCBI's full copy is behind."""
    if not reach or (today - dt.date.fromisoformat(reach)).days <= LATE_COPY_DAYS:
        return []
    return ["", f"NCBI's full copy of its records ended on {reach} this time. Later studies that are not listed yet will be added when it catches up."]


def report(con, new, today, since, facts, name="Catalog", old_units=None):
    """What changed, as numbers and as text. The text counts samples only, as the catalog page does; runs stay in the tables."""
    one = lambda q: con.execute(q).fetchone()[0]
    con.execute(f"create or replace view st as from read_parquet('{new}/studies.parquet')")
    # Some studies are filed under one BioSample, so a sample is a sample_unit of real_samples.py. Runs that
    # left the catalog are only in the last update's table.
    units = f"select run, sample_unit from read_parquet('{new}/sample_units.parquet')"
    if old_units and Path(old_units).exists():
        units += f" union all select run, sample_unit from read_parquet('{old_units}') anti join ({units}) using (run)"
    con.execute(f"create or replace table unit as {units}")
    for t in ("o", "n", "added", "gone", "changed"):
        con.execute(f"""create or replace view {t}_s as select x.*, coalesce(x.study, '') || ' ' || coalesce(u.sample_unit, x.run) as sample
            from {t} x left join unit u using (run)""")
    # A sample is added or gone only when none of its runs were there before, or are left.
    con.execute("create or replace view new_s as select * from added_s where sample not in (select sample from o_s)")
    con.execute("create or replace view lost_s as select * from gone_s where sample not in (select sample from n_s)")
    ready = "status = 'ready'"
    r = {
        "date": str(today), "since": str(since) if since else None, **facts,
        "ready_studies": one(f"select count(distinct study) from n where {ready}"),
        "ready_samples": one(f"select count(distinct sample) from n_s where {ready}"),
        "unsettled_samples": one("""select count(distinct sample) from n_s where status = 'check each run'
            and sample not in (select sample from n_s where status <> 'check each run')"""),
        "added_samples": one("select count(distinct sample) from new_s"),
        "added_ready_samples": one(f"select count(distinct sample) from new_s where {ready}"),
        "new_studies": one("select count(*) from (select distinct study from added) anti join o using (study)"),
        "new_ready_studies": one(f"""select count(*) from (select distinct study from added where {ready})
            anti join o using (study)"""),
        "newly_ready_samples": one(f"""select count(distinct sample) from n_s where {ready} and sample in (select sample from o_s)
            and sample not in (select sample from o_s where {ready})"""),
        "changed_samples": one("select count(distinct sample) from changed_s where field <> 'status'"),
        "changed_fields": dict(con.execute("select field, count(distinct sample) c from changed_s group by 1 order by 2 desc, 1").fetchall()),
        "gone_samples": one("select count(distinct sample) from lost_s"),
        "gone": dict(con.execute("select reason, count(distinct sample) from lost_s group by 1 order by 1").fetchall()),
    }
    studies = con.execute(f"""select a.study, any_value(st.title), count(distinct sample) filter (a.{ready}) ready, count(distinct sample) samples,
          list_sort(list(distinct a.country)) countries
        from added_s a left join st using (study) where a.study not in (select study from o where study is not null)
        group by 1 order by ready desc, samples desc, 1""").fetchall()
    gone = con.execute("select study, reason, count(distinct sample) c from lost_s group by all order by c desc, 1").fetchall()
    clean = lambda s: re.sub(r"[\s|]+", " ", s or "no title").strip()[:160]
    lines = [f"# {name} update, {today}", "",
             f"Compared with the catalog of {since}." if since else "First catalog; nothing to compare with.", "",
             f"- Ready: {r['ready_samples']:,} samples in {r['ready_studies']:,} studies"]
    if since:
        lines += [
             f"- New: {r['added_samples']:,} samples, {r['added_ready_samples']:,} of them ready; {r['new_studies']:,} new studies",
             f"- Became ready, after a look at the reads or a changed record: {r['newly_ready_samples']:,} samples",
             f"- Records changed: {r['changed_samples']:,} samples",
             f"- Left the catalog: {r['gone_samples']:,} samples"
             + (f" ({', '.join(f'{n:,} {k}' for k, n in r['gone'].items())})" if r["gone"] else "")]
    lines += [f"- Not settled yet: {r['unsettled_samples']:,} samples"]
    lines += late_copy(facts.get("ncbi_reaches"), today)
    if studies and since:
        lines += ["", "## New studies", "", "| Study | Title | Ready samples | Samples | Countries |", "| --- | --- | --- | --- | --- |"]
        lines += [f"| [{s}](https://www.ncbi.nlm.nih.gov/sra/?term={s}) | {clean(t)} | {a:,} | {b:,} | {', '.join(c)} |"
                  for s, t, a, b, c in studies[:200]]
        if len(studies) > 200:
            lines += ["", f"{len(studies) - 200} more are in added_runs.parquet."]
    if gone:
        lines += ["", "## Left the catalog", "", "| Study | Why | Samples |", "| --- | --- | --- |"]
        lines += [f"| {s} | {why} | {c:,} |" for s, why, c in gone[:100]]
    if r["changed_fields"]:
        lines += ["", "## Changed fields", "", "| Field | Samples |", "| --- | --- |"]
        lines += [f"| {f} | {c:,} |" for f, c in r["changed_fields"].items()]
    return r, "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the update

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--state", type=Path, default=Path("state"))
    p.add_argument("--work", type=Path, default=Path("work"))
    p.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    p.add_argument("--jobs", type=int, default=4, help="bulk files to reduce at a time; each needs about 1 GB of disk and memory")
    p.add_argument("--open-jobs", type=int, default=40)
    p.add_argument("--max-open", type=int, default=5000, help="most runs to open one by one in one update")
    p.add_argument("--fastq-dump", default="fastq-dump")
    p.add_argument("--name", default="Catalog", help="what the report calls this catalog")
    p.add_argument("--build-args", default="", help="more options for build.py")
    a = p.parse_args()
    state, work, out = a.state.resolve(), a.work.resolve(), a.work.resolve() / "out"
    state.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    clock = time.time()

    def say(what):
        print(f"[{(time.time() - clock) / 60:.1f} min] {what}", flush=True)

    info = json.loads((state / "update.json").read_text()) if (state / "update.json").exists() else {}
    since = dt.date.fromisoformat(info["date"]) if "date" in info else None
    previous = state / "runs.parquet"
    ena_date = state / "raw/ena/date.txt"
    ena_since = dt.date.fromisoformat(ena_date.read_text().strip()) if ena_date.exists() else None

    # Work on copies, so that a failed update leaves STATE as it was.
    raw = work / "raw"
    raw.mkdir(exist_ok=True)
    if ena_since and not (raw / "ena").exists():
        shutil.copytree(state / "raw", raw, dirs_exist_ok=True)
    calls = work / "calls.csv"
    if (state / "calls.csv").exists() and not calls.exists():
        shutil.copy(state / "calls.csv", calls)
    drop_retries(calls, previous, a.date)

    facts = fetch_ena(raw, work, ena_since, a.date)
    (raw / "ena/date.txt").write_text(f"{a.date}\n")
    say("ENA records are up to date")
    reach = fetch_ncbi(raw, work, str(previous) if previous.exists() else None, a.jobs)
    facts["ncbi_reaches"] = str(reach) if reach else None
    say("NCBI's bulk files are reduced")

    def build(step):
        subprocess.run([sys.executable, HERE / "build.py", "--raw", raw, "--out", out, "--db", work / "catalog.duckdb",
                        "--calls", calls, "--from-step", step, *a.build_args.split()], check=True)

    def open_reads(todo, limit):
        n, _ = newest_first(out / todo, out / "runs.parquet", calls, limit, work / "next.csv")
        if n:
            subprocess.run([sys.executable, HERE / "screen.py", work / "next.csv", calls, "--fastq-dump", a.fastq_dump,
                            "--jobs", str(a.open_jobs)], check=True)
        return n

    build("load")
    say("built from labels")
    first = open_reads("to_open.csv", 10**9)
    say(f"opened {first} runs in new groups")
    if first:
        build("catalog")
    # Opening some runs of a mixed group can settle it or show that more must be opened, so build.py
    # lists what to open next each time. Stop when it lists nothing new or the week's limit is reached.
    second = 0
    for _ in range(ROUNDS):
        n = open_reads("to_sort.csv", a.max_open - second)
        if not n:
            break
        second += n
        say(f"opened {second} runs of mixed groups")
        build("catalog")
        if n < SMALL_ROUND:
            break
    waiting = newest_first(out / "to_sort.csv", out / "runs.parquet", calls, 0, work / "next.csv")[1]
    facts.update(opened=first + second, waiting=waiting)

    subprocess.run([sys.executable, HERE / "real_samples.py", out / "runs.parquet", out / "sample_units.parquet"], check=True)
    con = duckdb.connect()
    old = previous if previous.exists() else work / "nothing.parquet"
    if not previous.exists():
        con.execute(f"copy (select * from read_parquet('{out}/runs.parquet') limit 0) to '{old}'")
    compare(con, old, out / "runs.parquet", work / "seen", a.date)
    check(con, con.execute("select count(*) from o").fetchone()[0])
    summary, text = report(con, out, a.date, since, facts, a.name, state / "sample_units.parquet")

    changes = work / "changes"
    changes.mkdir(exist_ok=True)
    con.execute(f"copy (select * from changed order by study, run, field) to '{changes}/changed_fields.parquet' (compression zstd)")
    con.execute(f"copy (select * from added order by study, run) to '{changes}/added_runs.parquet' (compression zstd)")
    # Withdrawn runs stay listed, with the date we noticed. A run that comes back is taken off the list.
    earlier = state / "withdrawn.parquet"
    if earlier.exists():
        con.execute(f"insert into gone select w.* from read_parquet('{earlier}') w anti join n using (run) anti join gone using (run)")
    con.execute(f"copy (select * from gone order by noticed, run) to '{work}/withdrawn.parquet' (compression zstd)")
    (changes / "changes.md").write_text(text)
    (changes / "update.json").write_text(json.dumps(summary, indent=1))

    shutil.rmtree(state / "raw", ignore_errors=True)
    shutil.copytree(raw / "ena", state / "raw/ena")
    shutil.copytree(raw / "geo", state / "raw/geo")
    save_rows(raw, out / "runs.parquet", state / "raw/ncbi_kept.parquet")
    for t in TABLES:
        shutil.copy(out / f"{t}.parquet", state)
    shutil.copy(calls, state)
    shutil.copy(work / "withdrawn.parquet", state)
    for f in changes.iterdir():
        shutil.copy(f, state)
    say("done")
    print(text)


if __name__ == "__main__":
    main()
