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

Also marks `repeat_of`: runs of one BioSample with the same number of reads and
bases as an earlier one, which are the same data deposited again.

Usage: real_samples.py runs.parquet out.parquet
"""
import re
import sys

import duckdb

MIN_READS = 1000  # small runs can match in size by chance
LAB = re.compile(
    r"\.fastq|\.gz|(?<![a-z0-9])(l00\d|r[12]_001|r[12]_00|s\d+(?=_l00\d))(?![a-z0-9])"
    r"|its[12]?[ _.-]?f?(?![a-z0-9])"
    r"|(?<![a-z])its[12]?(?![0-9])"
    r"|(?<![a-z0-9])(fungi|fungal|fun|oom|bits|16s|18s|454|miseq|pacbio|m13f|[fp]its(and[fp]?)?|c?dna)(?![a-z0-9])"
    r"|(pcr|tech)[ _.-]?(rep(licate)?)[ _.-]?\d+|(?<![a-z])(lib|run)[ _.-]?\d+(?![a-z0-9])")
REP = re.compile(r"(?<!bio)(?<!bio[ _.-])rep(licate)?[ _.-]?\d+")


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
    return out


def repeats(rows):
    """rows: (run, biosample, reads, mbases). Returns {run: earlier run}."""
    first, out = {}, {}
    for run, bs, reads, mb in sorted(rows, key=lambda r: (len(r[0]), r[0])):
        if not bs or not reads or reads < MIN_READS or not mb:
            continue
        k = (bs, reads, mb)
        if k in first:
            out[run] = first[k]
        else:
            first[k] = run
    return out


def main(src, dst):
    c = duckdb.connect()
    q = lambda cols: c.execute(f"select {cols} from read_parquet(?)", [src]).fetchall()
    u = units(q("run,study,biosample,library_name,experiment_title"))
    d = repeats(q("run,biosample,reads,mbases"))
    import pandas as pd
    df = pd.DataFrame([(r, k, h, d.get(r)) for r, (k, h) in u.items()],
                      columns=["run", "sample_unit", "unit_from", "repeat_of"])
    c.execute("copy (select * from df order by run) to '%s' (format parquet)" % dst)
    print(f"{len(df):,} runs, {df.sample_unit.nunique():,} samples, {df.repeat_of.notna().sum():,} deposited again")


if __name__ == "__main__":
    main(*sys.argv[1:])
