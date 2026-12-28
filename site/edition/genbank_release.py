"""GenBank's part of an edition, made anew every week on GitHub (.github/workflows/weekly-genbank.yml) and taken from there by the server.

    python genbank_release.py vouchers FOLDER [EARLIER] [DOWNLOADS_URL]    on GitHub: what from_genbank.py needs to know about MycoMap's specimens
    python genbank_release.py update OLD EDITIONS_DIR [RELEASES_URL]       on the server

`vouchers` makes FOLDER/vouchers and FOLDER/pages/synonymy.json from MycoMap.org's newest nightly files. EARLIER is the voucher_sequences.parquet of a
run before, which saves an hour.

`update` looks for a release genbank-YEAR-MONTH-DAY that is newer than the GenBank files of the live edition. If there is one, it makes a new edition
beside the old one and prints its folder. It prints nothing if there is nothing newer. The old edition is not touched. The caller checks the new one and
switches to it. An edition without GenBank stays without: it gets its first files by hand, with from_genbank.py add.
"""
import gzip
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse

import duckdb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import from_genbank  # noqa: E402
import refresh  # noqa: E402

# A release that lost this much is more likely a failed run than withdrawn records.
SMALLEST_SHARE = 0.95
PACKED = {n: f"{n}.gz" for n in from_genbank.FILES}
NEEDED = (*PACKED.values(), *from_genbank.LISTS)
WINDOWS = {n: f"{n}.gz" for n in from_genbank.WINDOW_FILES}  # of 18S and 28S, which a release can lack


def vouchers(folder, earlier=None, downloads_url=None):
    import synonymy
    import update_specimens as daily
    import voucher_files

    url = downloads_url or daily.DOWNLOADS
    with refresh.fetch(url) as r:
        files = {f["id"]: f for f in json.load(r)["latest"]["files"]}
    os.makedirs(f"{folder}/vouchers", exist_ok=True)
    os.makedirs(f"{folder}/pages", exist_ok=True)
    made = f"{folder}/vouchers/voucher_sequences.parquet"
    with tempfile.TemporaryDirectory(dir=folder) as work:
        for i, name in voucher_files.FILES.items():
            daily.download(files[i], f"{work}/{name}")
        voucher_files.main(work, made, earlier)
    daily.linked_observations(made, f"{folder}/vouchers/linked_observations.csv")
    # This file is published with the copy, and nothing here needs the places of the specimens.
    away = ", ".join(f"null::{'double' if c in ('latitude', 'longitude') else 'varchar'} as {c}" for c in voucher_files.PLACE)
    duckdb.sql(f"copy (select * replace ({away}) from '{made}') to '{made}.new' (format parquet, compression zstd)")
    os.replace(f"{made}.new", made)
    synonymy.update(folder, refresh.fetch, urllib.parse.urljoin(url, "/api/species/synonymy"))


def newest(releases):
    """The newest GenBank release that has every file, as (date, {name: asset})."""
    found = []
    for r in releases:
        date, assets = re.fullmatch(r"genbank-(\d{4}-\d\d-\d\d)", r["tag_name"]), {a["name"]: a for a in r["assets"]}
        if date and not r["draft"] and all(n in assets for n in NEEDED):
            found.append((date[1], assets))
    return max(found, key=lambda f: f[0], default=None)


def update(old, editions, releases_url=refresh.RELEASES):
    old = os.path.realpath(old)
    if not os.path.exists(f"{old}/pages/genbank.json"):
        return None
    with open(f"{old}/pages/genbank.json") as f:
        before = json.load(f)
    with refresh.fetch(releases_url) as r:
        release = newest(json.load(r))
    if not release or release[0] <= before["records"]["as_of"]:
        return None
    date, assets = release
    target = f"{editions}/{date}-genbank"
    if os.path.exists(target):
        sys.exit(f"{target} exists but is not live: it failed its check, or someone switched back. Remove it to try again.")
    with tempfile.TemporaryDirectory(dir=editions, prefix=".genbank-") as work:
        for name in from_genbank.LISTS:
            refresh.download(assets[name], f"{work}/{name}")
        for name, packed in (PACKED | {n: p for n, p in WINDOWS.items() if p in assets}).items():
            refresh.download(assets[packed], f"{work}/{packed}")
            with gzip.open(f"{work}/{packed}") as f, open(f"{work}/{name}", "wb") as g:
                shutil.copyfileobj(f, g, 1 << 20)
            os.remove(f"{work}/{packed}")
        for part, file, count in ("records", "genbank.sqlite", "records"), ("sets", "genbank-sets.sqlite", "listed"):
            made = from_genbank.counts_in(f"{work}/{file}")
            for of, here, there in ("", made, before.get(part, {})), (" of 18S and 28S", made.get("genes", {}), before.get(part, {}).get("genes", {})):
                now, was = here.get(count, 0), there.get(count, 0)
                if now < SMALLEST_SHARE * was:
                    sys.exit(f"the GenBank files of {date} have {now:,} {part}{of}, down from {was:,}: look at them before using them")
        from_genbank.add(work, old, target)
    return target


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4, 5) or sys.argv[1] not in ("vouchers", "update"):
        sys.exit(__doc__)
    if made := {"vouchers": vouchers, "update": update}[sys.argv[1]](*sys.argv[2:]):
        print(made)
