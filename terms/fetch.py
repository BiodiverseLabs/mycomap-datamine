"""Download what clean.py needs beyond the catalog. No account needed; finished pieces are skipped.

    python fetch.py --runs runs.parquet --raw raw

Sample records come from ENA, which mirrors BioSample. NCBI-only samples it does not hold keep the catalog's own columns.
"""
import argparse
import json
import subprocess
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb

from classify import codes

FIELDS = ("sample_accession,sample_title,description,scientific_name,host,host_scientific_name,host_tax_id,host_body_site,tissue_type,isolation_source,"
          "ncbi_reporting_standard,broad_scale_environmental_context,local_environmental_context,environmental_medium,country,collection_date")
ENA = "https://www.ebi.ac.uk/ena/portal/api/search"
OLS = "https://www.ebi.ac.uk/ols4/api/terms?iri="
ECOREGIONS = "https://storage.googleapis.com/teow2016/Ecoregions2017.zip"


def curl(*args):
    return subprocess.run(["curl", "-sSf", "--retry", "3", "-m", "600", *args], capture_output=True, text=True)


def samples(raw, con, runs):
    have = raw / "samples"
    have.mkdir(parents=True, exist_ok=True)
    done = set()
    for f in have.glob("*.asked"):
        done.update(f.read_text().split(","))
    # A few runs carry an ERS number here; ENA refuses a whole request that holds one.
    ids = [r[0] for r in con.execute(f"select distinct biosample from '{runs}' where biosample like 'SAM%' order by 1").fetchall() if r[0] not in done]
    stamp = time.strftime("%Y%m%d%H%M%S")

    def one(i):
        asked = ",".join(ids[i:i + 2000])
        name = have / f"{stamp}-{i:07d}"
        body = name.with_suffix(".body")
        body.write_text(f"result=sample&includeAccessionType=sample&format=tsv&limit=0&fields={FIELDS}&includeAccessions={asked}")
        for wait in (5, 15, 45, 0):
            part = name.with_suffix(".part")
            if curl("--compressed", "-o", str(part), "-d", f"@{body}", ENA).returncode == 0 and part.read_text().startswith("sample_accession"):
                part.rename(name.with_suffix(".tsv"))
                name.with_suffix(".asked").write_text(asked)
                body.unlink()
                return True
            time.sleep(wait)
        return False

    with ThreadPoolExecutor(3) as pool:                                 # polite to ENA
        ok = list(pool.map(one, range(0, len(ids), 2000)))
    print(f"samples: asked for {len(ids):,}, {ok.count(False)} requests failed")
    if not all(ok):
        raise SystemExit("run again to fetch the rest")


def labels(raw, con, runs):
    """Names of the ontology codes submitters used, from the Ontology Lookup Service."""
    path = raw / "labels.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    seen = set()
    for table, cols in ((f"read_csv('{raw}/samples/*.tsv', delim='\t', header=true, all_varchar=true, quote='')",
                         ["broad_scale_environmental_context", "local_environmental_context", "environmental_medium", "isolation_source", "host_body_site", "tissue_type"]),
                        (f"'{runs}'", ["env_broad", "env_local", "env_medium", "isolation_source"])):
        for col in cols:
            for (v,) in con.execute(f"select distinct {col} from {table} where {col} is not null").fetchall():
                seen.update(codes(v))

    def one(code):
        r = curl(OLS + urllib.parse.quote("http://purl.obolibrary.org/obo/" + code.replace(":", "_"), safe=""))
        try:
            return code, json.loads(r.stdout)["_embedded"]["terms"][0]["label"]
        except (ValueError, KeyError, IndexError):
            return code, None

    with ThreadPoolExecutor(8) as pool:
        known.update(pool.map(one, sorted(seen - known.keys())))
    path.write_text(json.dumps(known, indent=0, sort_keys=True))
    print(f"ontology codes: {len(known):,}, {sum(v is None for v in known.values())} without a name")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--raw", required=True)
    a = ap.parse_args()
    raw = Path(a.raw)
    con = duckdb.connect()
    samples(raw, con, a.runs)
    labels(raw, con, a.runs)
    zipped = raw / "Ecoregions2017.zip"
    if not zipped.exists():
        curl("-o", str(zipped) + ".part", ECOREGIONS).check_returncode()
        Path(str(zipped) + ".part").rename(zipped)


if __name__ == "__main__":
    main()
