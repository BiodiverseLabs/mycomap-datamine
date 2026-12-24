#!/usr/bin/env python3
"""Count the samples a study really holds, when many were filed under one record.

Some submitters register one BioSample for a whole study and hang every
sample's run on it. This gives each run a `sample_unit`, and a study's real
sample count is the number of different units.

1. In a study that registered samples properly (10 or more BioSamples, 5 or
   fewer runs each on average) a BioSample is a unit. Extra runs there are
   repeats, or the other half of ITS. A BioSample holding more than 10 runs
   is still checked by rule 2.
2. Otherwise each different library name inside a BioSample is a unit, after
   removing words that only describe the lab work: the marker, PCR or technical
   repeat, lane, sequencing machine. Runs of density fractions (qSIP) are one.
3. With no library names, more than 10 runs with different titles are units by
   title. If they all carry one name, each run is a unit when the study has
   fewer than 10 BioSamples. 10 or fewer runs are one unit.

4. Some submitters did the opposite and registered a sample again for each time
   it was sequenced. BioSamples of one study whose library names differ only in
   a sequencing run, lane or technical repeat (lj34_run1, lj34_run2) are one
   unit, if that happens for 3 or more names in the study.

Also marks `repeat_of`: runs of one BioSample with the same number of reads and
bases as an earlier one, which are the same data deposited again.

`read_count` is the archive's number of reads, one for each pair. Counts missing
from runs.parquet are asked for at ENA, study by study (--no-fetch skips that);
what ENA lacks too stays empty. Recent European records count both mates of a
pair, so they are halved.

Usage: real_samples.py runs.parquet sample_units.parquet [--no-fetch]
"""
import argparse
import csv
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import duckdb

MIN_READS = 1000  # small runs can match in size by chance
LAB = re.compile(
    r"\.fastq|\.gz|(?<![a-z0-9])(l00\d|r[12]_001|r[12]_00|s\d+(?=_l00\d))(?![a-z0-9])"
    r"|its[12]?[ _.-]?f?(?![a-z0-9])"
    r"|(?<![a-z])its[12]?(?![0-9])"
    r"|(?<![a-z0-9])(fungi|fungal|fun|oom|bits|16s|18s|454|miseq|pacbio|m13f|[fp]its(and[fp]?)?|c?dna)(?![a-z0-9])"
    r"|(pcr|tech)[ _.-]?(rep(licate)?)[ _.-]?\d+|(?<![a-z])(lib|run)[ _.-]?\d+(?![a-z0-9])")
REP = re.compile(r"(?<!bio)(?<!bio[ _.-])rep(licate)?[ _.-]?\d+")


SEQUENCING = re.compile(
    r"(?<![a-z0-9])((run|lane)[ _.-]?\d+(?![0-9])|(se|pe)\d{3}(?![0-9])([_-]\d(?![0-9]))?([_-]l0\d)?"
    r"|(pcr|tech)[ _.-]?(rep(licate)?)[ _.-]?\d+)")


def sequenced_again(name):
    """The library name without its sequencing run, or None if it names no run."""
    s = (name or "").lower()
    if not SEQUENCING.search(s) or re.search(r"(run|lane)[ _.-]?\d+[ _.-]\d+$", s):
        return None  # run1_180 and run2_180 may be sample 180 of two different plates
    return re.sub(r"[^a-z0-9]+", " ", SEQUENCING.sub(" ", s)).strip() or None


def norm(name, few=False):
    """The part of a library name that says which sample it is."""
    s = name.lower()
    s = LAB.sub(" ", s)
    if few:  # Rep1 to Rep3 of one record are repeats; Rep1 to Rep40 are plots
        s = REP.sub(" ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s or name.lower()


def units(rows):
    """rows: (run, study, biosample, library, title). Returns {run: (unit, how)}."""
    studies, out = {}, {}
    for run, study, bs, lib, title in rows:
        if not bs:
            out[run] = (run, "run")
            continue
        studies.setdefault(study, {}).setdefault(bs, []).append((run, lib, title))
    for groups in studies.values():
        n = sum(map(len, groups.values()))
        registered = len(groups) >= 10 and n / len(groups) <= 5
        for bs, runs in groups.items():
            k = len(runs)
            one = k == 1 or (registered and k <= 10) or any(
                re.search(r"qsip|density fraction", (t or "").lower()) for _, _, t in runs)
            libs = {l for _, l, _ in runs if l}
            titles = {t for _, _, t in runs if t}
            if one:
                keys, how = [bs] * k, "record"
            elif len(libs) > 1:
                keys = [f"{bs}|{norm(l or '', k <= 6)}" for _, l, _ in runs]
                how = "library name"
            elif k > 10 and len(titles) > 10:
                keys, how = [f"{bs}|{norm(t or '')}" for _, _, t in runs], "title"
            elif k > 10 and len(groups) < 10:
                keys, how = [run for run, _, _ in runs], "run"
            else:
                keys, how = [bs] * k, "record"
            for (run, _, _), key in zip(runs, keys):
                out[run] = (key, how)
    again = {}
    for run, study, bs, lib, _ in rows:
        name = bs and sequenced_again(lib)
        if name:
            again.setdefault(study, {}).setdefault(name, {})[out[run][0]] = run
    merged = {}
    for study, names in again.items():
        same = {n: u for n, u in names.items() if len(u) > 1}
        if len(same) >= 3:
            merged.update((u, f"{study}|{n}") for n, us in same.items() for u in us)
    return {run: (merged[u], "registered again") if u in merged else (u, how) for run, (u, how) in out.items()}


def repeats(rows):
    """rows: (run, biosample, reads, mbases, mislabelled). Returns {run: the run it repeats}.

    The earliest run counts as the original, except that one labelled as another marker never does when a
    copy with a better label exists. `mislabelled` is higher the less the labels fit the reads.
    """
    first, out = {}, {}
    for run, bs, reads, mb, _ in sorted(rows, key=lambda r: (r[4], len(r[0]), r[0])):
        if not bs or not reads or reads < MIN_READS or not mb:
            continue
        k = (bs, reads, mb)
        if k in first:
            out[run] = first[k]
        else:
            first[k] = run
    return out


def ask_ena(study):
    """{run: reads} of one study, or None if ENA does not answer."""
    url = ("https://www.ebi.ac.uk/ena/portal/api/filereport?result=read_run&format=tsv&limit=0"
           f"&fields=run_accession,read_count&accession={study}")
    for wait in (2, 10, 30, None):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                rows = csv.DictReader(r.read().decode().splitlines(), delimiter="\t")
                return {x["run_accession"]: int(x["read_count"]) for x in rows if (x["read_count"] or "").isdigit()}
        except (OSError, ValueError, KeyError):
            if wait is None:
                return None
            time.sleep(wait)


def read_counts(rows, found):
    """rows: (run, study, layout, reads); found: ENA's {run: reads}. Returns {run: reads or None}."""
    out = {run: reads or found.get(run) or None for run, _, _, reads in rows}
    pairs = {}
    for run, study, layout, _ in rows:
        if run.startswith("ERR") and layout == "PAIRED" and out[run]:
            pairs.setdefault(study, []).append(run)
    for runs in pairs.values():
        odd = sum(out[r] % 2 for r in runs)
        if len(runs) >= 5 and odd < 0.05 * len(runs):  # (nearly) all even: both mates were counted
            for r in runs:
                if out[r] % 2 == 0:  # an odd one lacks some mates
                    out[r] //= 2
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs")
    p.add_argument("out")
    p.add_argument("--no-fetch", action="store_true", help="do not ask ENA for missing read counts")
    a = p.parse_args()
    c = duckdb.connect()

    def q(cols):
        return c.execute(f"select {cols} from read_parquet(?)", [a.runs]).fetchall()
    u = units(q("run,study,biosample,library_name,experiment_title"))
    d = repeats(q("run,biosample,reads,mbases,case evidence[1] when '8' then 2 when '2' then 1 else 0 end"))
    rows, found = q("run,study,layout,reads"), {}
    if not a.no_fetch:
        ask = sorted({study for _, study, _, reads in rows if study and not reads})
        with ThreadPoolExecutor(4) as pool:
            answers = list(pool.map(ask_ena, ask))
        for x in answers:
            found.update(x or {})
        print(f"asked ENA about {len(ask):,} studies, {answers.count(None):,} did not answer")
    n = read_counts(rows, found)
    c.execute("create table t (run varchar, sample_unit varchar, unit_from varchar, repeat_of varchar, read_count bigint)")
    import pandas as pd
    df = pd.DataFrame([(r, k, h, d.get(r), n[r]) for r, (k, h) in u.items()],
                      columns=["run", "sample_unit", "unit_from", "repeat_of", "read_count"])
    df["read_count"] = df["read_count"].astype("Int64")
    c.execute("insert into t select * from df")
    c.execute(f"copy (select * from t order by run) to '{a.out}' (format parquet, compression zstd)")
    print(f"{len(df):,} runs, {df.sample_unit.nunique():,} samples, {df.repeat_of.notna().sum():,} deposited again, "
          f"{df.read_count.isna().sum():,} without a read count")


if __name__ == "__main__":
    main()
