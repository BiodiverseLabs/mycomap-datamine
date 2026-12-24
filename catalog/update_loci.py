"""Bring the counts of the other fungal loci (../loci) up to date, and say what changed.

    python update_loci.py --state state --work work --its-catalog CATALOG WORLD_CATALOG --references loci.fa

Works as update.py does for ITS and shares its downloads. STATE holds ENA's records (raw/ena, raw/geo), calls.csv, NCBI's
rows of the runs we know, and the last tables. Nothing in STATE is replaced until the whole update has succeeded. The ITS catalogs should be this week's.
"""
import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import duckdb

import update

LOCI = Path(__file__).resolve().parents[1] / "loci"
TABLES = ("run_loci.parquet", "study_loci.csv", "summary.csv")


def compare(con, old, new, seen, today):
    """Tables `added` and `gone`, a row per run and locus, between two run_loci.parquet files."""
    con.execute(f"create or replace view o as from read_parquet('{old}')")
    con.execute(f"create or replace view n as from read_parquet('{new}')")
    con.execute("create or replace table added as select n.* from n anti join o using (run, locus)")
    con.execute(f"""create or replace table gone as
        select o.run, o.study, o.sample_unit, o.locus, o.target, o.released, date '{today}' noticed,
          case when s.acc is null then 'withdrawn' when s.consent <> 'public' then 'no longer public'
               else 'no longer counted for this locus' end reason
        from o anti join n using (run, locus) left join (select acc, any_value(consent) consent
          from read_parquet('{seen}/*.parquet') group by 1) s on s.acc = o.run""")


def check(con):
    old = con.execute("select count(distinct run) from o").fetchone()[0]
    lost = con.execute("select count(distinct run) from gone where reason <> 'no longer counted for this locus'").fetchone()[0]
    if old and lost > max(50, update.MAX_WITHDRAWN * old):
        raise RuntimeError(f"{lost} of {old} runs look withdrawn, which is too many to believe. Nothing was replaced.")


def report(con, today, since, facts):
    """What changed for fungi, as numbers and as text. Counts samples as ../loci does: real samples, without repeated deposits."""
    con.execute("create or replace view ns as select * from n where target = 'fungi' and repeat_of is null")
    con.execute("create or replace view os as select * from o where target = 'fungi' and repeat_of is null")
    loci = con.execute("""
        with a as (select locus, count(distinct study) studies, count(distinct sample_unit) samples, sum(read_count)::bigint reads from ns group by 1),
        x as (select locus, count(distinct sample_unit) samples, count(distinct study) filter (study not in (select study from os o2 where o2.locus = x.locus)) studies
              from ns x where not exists (select 1 from os where os.locus = x.locus and os.sample_unit = x.sample_unit) group by 1),
        y as (select locus, count(distinct sample_unit) samples from os y
              where not exists (select 1 from ns where ns.locus = y.locus and ns.sample_unit = y.sample_unit) group by 1)
        select locus, coalesce(a.studies, 0), coalesce(a.samples, 0), coalesce(a.reads, 0), coalesce(x.studies, 0), coalesce(x.samples, 0), coalesce(y.samples, 0)
        from a full join x using (locus) full join y using (locus) order by 3 desc, 1""").fetchall()
    names = ("locus", "studies", "samples", "reads", "new_studies", "new_samples", "gone_samples")
    if not since:  # nothing to compare with, so everything would count as new
        loci = [(*x[:4], None, None, None) for x in loci]
    r = {"date": str(today), "since": str(since) if since else None, **facts, "loci": [dict(zip(names, x)) for x in loci]}
    lines = [f"# Other fungal loci, {today}", "",
             f"Compared with {since}." if since else "First update; nothing to compare with.", "",
             "Studies and samples whose reads at the locus are mostly fungal. A sample counts under every locus it has.", ""]
    if since:
        lines += ["| Locus | Studies | Samples | New studies | New samples | Samples gone |", "| --- | --- | --- | --- | --- | --- |"]
        lines += [f"| {l} | {s:,} | {n:,} | {xs:,} | {xn:,} | {y:,} |" for l, s, n, _, xs, xn, y in loci]
    else:
        lines += ["| Locus | Studies | Samples |", "| --- | --- | --- |"]
        lines += [f"| {l} | {s:,} | {n:,} |" for l, s, n, *_ in loci]
    lines += update.late_copy(facts.get("ncbi_reaches"), today)
    if since:
        new = con.execute("""select study, any_value(study_title), string_agg(distinct locus, ', ' order by locus), count(distinct sample_unit) c
            from ns where study not in (select study from os) group by 1 order by c desc, 1""").fetchall()
        if new:
            lines += ["", "## New studies", "", "| Study | Title | Loci | Samples |", "| --- | --- | --- | --- |"]
            lines += [f"| [{s}](https://www.ncbi.nlm.nih.gov/sra/?term={s}) | {' '.join((t or 'no title').replace('|', ' ').split())[:160]} | {l} | {c:,} |"
                      for s, t, l, c in new[:200]]
            if len(new) > 200:
                lines += ["", f"{len(new) - 200} more are in added_run_loci.parquet."]
    return r, "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--state", type=Path, default=Path("state-loci"))
    p.add_argument("--work", type=Path, default=Path("work-loci"))
    p.add_argument("--its-catalog", type=Path, nargs="+", required=True, help="folders with the newest runs.parquet and unscreened.parquet")
    p.add_argument("--references", type=Path, required=True)
    p.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--open-jobs", type=int, default=40)
    p.add_argument("--max-open", type=int, default=5000, help="most runs to open in one update")
    p.add_argument("--memory", default="6GB")
    p.add_argument("--fastq-dump", default="fastq-dump")
    p.add_argument("--vsearch", default="vsearch")
    a = p.parse_args()
    state, work = a.state.resolve(), a.work.resolve()
    out, raw, calls, db = work / "out", work / "raw", work / "calls.csv", work / "loci.duckdb"
    state.mkdir(parents=True, exist_ok=True)
    raw.mkdir(parents=True, exist_ok=True)
    clock = time.time()

    def say(what):
        print(f"[{(time.time() - clock) / 60:.1f} min] {what}", flush=True)

    info = json.loads((state / "update_loci.json").read_text()) if (state / "update_loci.json").exists() else {}
    since = dt.date.fromisoformat(info["date"]) if info else None
    previous = state / "run_loci.parquet"
    if (state / "raw/ena/date.txt").exists() and not (raw / "ena").exists():
        shutil.copytree(state / "raw", raw, dirs_exist_ok=True)
    stamp = raw / "ena/date.txt"
    ena_since = dt.date.fromisoformat(stamp.read_text().strip()) if stamp.exists() else None
    if ena_since != a.date:  # the ITS update of the same day has just asked
        update.fetch_ena(raw, work, ena_since, a.date)
        stamp.write_text(f"{a.date}\n")
    say("ENA records are up to date")
    if (state / "ncbi_kept_loci.parquet").exists():
        shutil.copy(state / "ncbi_kept_loci.parquet", raw)
    reach = update.fetch_ncbi(raw, work, str(previous) if previous.exists() else None, a.jobs)
    say("NCBI's bulk files are reduced")
    if (state / "calls.csv").exists() and not calls.exists():
        shutil.copy(state / "calls.csv", calls)

    def find(step, ask=False):
        subprocess.run([sys.executable, LOCI / "find.py", "--raw", raw, "--out", out, "--calls", calls, "--db", db, "--memory", a.memory,
                        "--from-step", step, "--its-catalog", *a.its_catalog, *([] if ask else ["--no-ask"])], check=True)

    find("load")
    dates = work / "released.parquet"
    with duckdb.connect(str(db), read_only=True) as con:
        con.execute(f"copy (select run, releasedate::date released from ev) to '{dates}' (format parquet)")
    update.drop_retries(calls, dates, a.date)
    find("decide")
    say("found from labels and the reads opened before")
    opened = 0
    for _ in range(update.ROUNDS):
        n, _ = update.newest_first(out / "to_open.csv", dates, calls, a.max_open - opened, work / "next.csv")
        if not n:
            break
        subprocess.run([sys.executable, LOCI / "open_reads.py", work / "next.csv", calls, "--references", a.references,
                        "--fastq-dump", a.fastq_dump, "--vsearch", a.vsearch, "--jobs", str(a.open_jobs)], check=True)
        opened += n
        say(f"opened {opened} runs")
        find("decide")
        if n < update.SMALL_ROUND:
            break
    waiting = update.newest_first(out / "to_open.csv", dates, calls, 0, work / "next.csv")[1]
    find("decide", ask=True)  # once more, asking ENA for read counts that are missing

    con = duckdb.connect()
    old = previous
    if not previous.exists():
        old = work / "nothing.parquet"
        con.execute(f"copy (select * from read_parquet('{out}/run_loci.parquet') limit 0) to '{old}'")
    compare(con, old, out / "run_loci.parquet", work / "seen", a.date)
    check(con)
    summary, text = report(con, a.date, since, dict(opened=opened, waiting=waiting, ncbi_reaches=str(reach) if reach else None))
    con.execute(f"copy (select * from added order by study, run, locus) to '{out}/added_run_loci.parquet' (compression zstd)")
    earlier = state / "gone_run_loci.parquet"
    if earlier.exists():
        con.execute(f"insert into gone select e.* from read_parquet('{earlier}') e anti join n using (run, locus) anti join gone using (run, locus)")
    con.execute(f"copy (select * from gone order by noticed, run, locus) to '{out}/gone_run_loci.parquet' (compression zstd)")

    update.save_rows(raw, out / "run_loci.parquet", out / "ncbi_kept_loci.parquet")
    for t in (*TABLES, "ncbi_kept_loci.parquet", "added_run_loci.parquet", "gone_run_loci.parquet"):
        shutil.copy(out / t, state)
    shutil.copy(calls, state)
    (state / "changes.md").write_text(text)
    (state / "update_loci.json").write_text(json.dumps(summary, indent=1))
    say("done")
    print(text)


if __name__ == "__main__":
    main()
