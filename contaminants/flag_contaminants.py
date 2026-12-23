"""Find sequences that keep turning up in blanks, lab after lab, more than in the real samples beside them.

    python flag_contaminants.py --observations 'OBS/*.parquet' --runs runs.csv --out DIR [--shuffles 20]

observations: run, region, sequence, left_edge, right_edge, copies, copies_mate, as in ../sequences/schema.sql.
runs.csv: run, study, center, control_role (sample, negative, mock), one row per run.
Writes contaminant_results.parquet, one row per sequence seen in a blank, and contaminant_studies.parquet, the blanks and
samples behind it in each study. Nothing is removed and no count is changed. README.md explains the rule and its limits.
"""
import argparse
import json
import os
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

METHOD, VERSION = "datamine-contaminants", "1"
SHARE = 0.005              # a sequence is present in a run when it makes up this share of the run's complete ITS reads
MIN_COPIES = 2
BLANK_READS = 50           # complete ITS reads a blank needs before it is compared
SAMPLE_READS = 500
MIN_SAMPLES = 5            # samples a study needs beside its blanks
NEIGHBOUR = 50             # left out of a run where a one-base neighbour is this many times commoner: probably its copying error
MIN_LABS = 3               # independent labs whose blanks hold more of it than their samples do
MIN_ODDS = 3.0
MIN_Z = 3.0
MIN_Z_WITHOUT_ANY_LAB = 2.0    # so that no single lab decides


def one_base_apart(a, b):
    """One base changed, missing or extra."""
    if abs(len(a) - len(b)) > 1 or a == b:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + 1:] == b[i + 1:] if len(a) == len(b) else a[i:] == b[i + 1:]


def load(observations, runs):
    """(runs compared, presences): the runs of each study's main region, and every sequence present in them."""
    con = duckdb.connect()
    con.execute("create table info as select run, study, coalesce(nullif(center, ''), study) lab, control_role from read_csv(?, all_varchar = true)",
                [str(runs)])
    con.execute("""create table seen as select o.run, o.region::varchar region, o.sequence, sum(o.copies - o.copies_mate)::bigint copies
        from read_parquet(?) o semi join info using (run)
        where o.left_edge::varchar = 'closed' and o.right_edge::varchar = 'closed' and o.region::varchar <> 'ITS' group by all""", [str(observations)])
    con.execute(f"""create table depth as with d as (select run, study, lab, control_role, region, sum(copies) reads from seen join info using (run) group by all),
        main as (select study, arg_max(region, reads) region from (select study, region, sum(reads) reads from d group by all) group by study),
        deep as (select d.* from d join main using (study, region) where (control_role = 'negative' and reads >= {BLANK_READS})
            or (control_role = 'sample' and reads >= {SAMPLE_READS}))
        select * from deep where study in (select study from deep group by study
            having count(*) filter (control_role = 'negative') >= 1 and count(*) filter (control_role = 'sample') >= {MIN_SAMPLES})""")
    depth = con.execute("select * from depth order by study, run").df()
    present = con.execute(f"""select run, region, sequence, copies, copies / reads share from seen join depth using (run, region)
        where copies >= {MIN_COPIES} and copies >= {SHARE} * reads""").df()
    return depth, without_errors(present)


def without_errors(present):
    drop = []
    for _, g in present.groupby("run", sort=False):
        copies, sequences = g["copies"].values, g["sequence"].values
        for j in np.flatnonzero(copies >= NEIGHBOUR * copies.min()):
            for i in np.flatnonzero(copies * NEIGHBOUR <= copies[j]):
                if one_base_apart(sequences[i], sequences[j]):
                    drop.append(g.index[i])
    return present.drop(index=set(drop)).reset_index(drop=True)


def by_study(depth, present, blank):
    """One row per sequence and study: in how many blanks and samples, and its mean share in each. blank: True per row of depth."""
    d = depth.assign(blank=blank)
    size = d.groupby("study").agg(blanks=("blank", "sum"), runs=("blank", "size"), lab=("lab", "first"))
    p = present.merge(d[["run", "study", "blank"]], on="run")
    p["in_blanks"], p["in_samples"] = p.blank.astype(int), (~p.blank).astype(int)
    p["blank_share"], p["sample_share"] = p.share.where(p.blank, 0.0), p.share.where(~p.blank, 0.0)
    p["max_blank_share"], p["max_sample_share"] = p.blank_share, p.sample_share
    g = p.groupby(["region", "sequence", "study"], sort=False).agg(
        in_blanks=("in_blanks", "sum"), in_samples=("in_samples", "sum"), blank_share=("blank_share", "sum"), sample_share=("sample_share", "sum"),
        max_blank_share=("max_blank_share", "max"), max_sample_share=("max_sample_share", "max")).reset_index()
    g = g.merge(size, left_on="study", right_index=True)
    g["samples"] = g.runs - g.blanks
    g["blank_share"] /= g.blanks
    g["sample_share"] /= g.samples
    return g.drop(columns="runs")


def score(studies):
    """Pool the studies (Mantel-Haenszel): each study compares its own blanks with its own samples, then the comparisons are added."""
    g = studies.copy()
    a, b, n1, n0 = g.in_blanks, g.in_samples, g.blanks, g.samples
    n, m = n1 + n0, a + b
    g["over"] = a - m * n1 / n                                   # blanks holding it, above what chance would give
    g["variance"] = m * (n - m) * n1 * n0 / (n * n * (n - 1))
    g["top"], g["bottom"] = a * (n0 - b) / n, b * (n1 - a) / n
    g["more"] = (g.in_blanks > 0) & (g.blank_share > g.sample_share)
    key = ["region", "sequence"]
    labs = g.groupby(key + ["lab"], sort=False)[["over", "variance", "top", "bottom", "in_blanks", "in_samples", "more"]].agg(
        {**dict.fromkeys(["over", "variance", "top", "bottom", "in_blanks", "in_samples"], "sum"), "more": "max"}).reset_index()
    total = labs.groupby(key, sort=False).agg(
        over=("over", "sum"), variance=("variance", "sum"), top=("top", "sum"), bottom=("bottom", "sum"), in_blanks=("in_blanks", "sum"),
        in_samples=("in_samples", "sum"), labs=("lab", "size"), labs_with_it_in_blanks=("in_blanks", lambda x: int((x > 0).sum())),
        labs_with_more_in_blanks=("more", "sum"))
    total["z"] = total.over / np.sqrt(total.variance.clip(lower=1e-9))
    total["odds"] = total.top / total.bottom.clip(lower=1e-3)
    rest = labs.merge(total[["over", "variance"]], left_on=key, right_index=True, suffixes=("", "_all"))
    left = rest.variance_all - rest.variance
    rest["z"] = np.where(left > 1e-6, (rest.over_all - rest.over) / np.sqrt(left.clip(lower=1e-6)), 0.0)
    total["z_without_any_lab"] = rest.groupby(key, sort=False).z.min()
    total = total[total.in_blanks > 0].drop(columns=["over", "variance", "top", "bottom"]).reset_index()
    likely = ((total.labs_with_more_in_blanks >= MIN_LABS) & (total.odds >= MIN_ODDS) & (total.z >= MIN_Z)
              & (total.z_without_any_lab >= MIN_Z_WITHOUT_ANY_LAB))
    total["result"] = np.where(likely, "likely contaminant", np.where(total.labs_with_it_in_blanks >= MIN_LABS, "in blanks, not more than in samples",
                                                                      "in blanks, too few labs"))
    return total


def shuffled(depth, rng):
    """The same number of blanks in each study, given to runs at random."""
    blank = (depth.control_role == "negative").values
    out = blank.copy()
    for rows in depth.groupby("study").indices.values():
        out[rows] = rng.permutation(blank[rows])
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--observations", required=True)
    p.add_argument("--runs", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--shuffles", type=int, default=20)
    a = p.parse_args()
    depth, present = load(a.observations, a.runs)
    if depth.empty:
        raise SystemExit("No study has a readable blank and enough samples")
    studies = by_study(depth, present, (depth.control_role == "negative").values)
    results = score(studies).assign(method=METHOD, method_version=VERSION).sort_values("z", ascending=False)
    studies = studies.merge(results[["region", "sequence"]], on=["region", "sequence"])
    rng = np.random.default_rng(1)
    chance = [int((score(by_study(depth, present, shuffled(depth, rng))).result == "likely contaminant").sum()) for _ in range(a.shuffles)]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for name, table in (("contaminant_results", results), ("contaminant_studies", studies)):
        con.register("t", table)
        con.execute(f"copy t to '{out / name}.parquet.tmp' (format parquet)")
        os.replace(out / f"{name}.parquet.tmp", out / f"{name}.parquet")
    print(json.dumps({"studies": int(depth.study.nunique()), "labs": int(depth.lab.nunique()), "blanks": int((depth.control_role == "negative").sum()),
                      "samples": int((depth.control_role == "sample").sum()), "results": results.result.value_counts().to_dict(),
                      "likely_with_shuffled_labels": float(np.mean(chance)) if chance else None}))


if __name__ == "__main__":
    main()
