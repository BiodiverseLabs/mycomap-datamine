"""Make a new edition from the live one and the newest weekly catalog. Only the study catalog changes; the sequences stay.

    python refresh.py OLD EDITIONS_DIR [RELEASES_URL]

Looks for a catalog release on GitHub that is newer than the live edition's catalog. If there is one, makes a new edition
beside the old one and prints its folder. Prints nothing if the live edition is up to date. The old edition is not touched:
files that stay the same are hard links to it. The caller checks the new edition and switches to it.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # python -I leaves it out
import catalog  # noqa: E402
from layout import place_catalog, write_manifest  # noqa: E402

RELEASES = "https://api.github.com/repos/BiodiverseLabs/mycomap-datamine/releases?per_page=100"
TABLES = ("runs.parquet", "studies.parquet", "sample_units.parquet", "sample_terms.parquet")
# A catalog that lost this much is more likely a failed update than withdrawn studies.
SMALLEST_SHARE = 0.9
# So is one that lacks studies that the site lists, however many it adds: a few are withdrawn in a week. This one is smaller, because a catalog of fewer
# regions or sources can be large.
MOST_LOST = 0.01


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "datamine-server"})
    return urllib.request.urlopen(request, timeout=300)


def newest(releases):
    """The newest catalog release that has every table, as (date, {name: asset})."""
    found = []
    for r in releases:
        date = re.fullmatch(r"catalog-(\d{4}-\d\d-\d\d)", r["tag_name"])
        assets = {a["name"]: a for a in r["assets"]}
        if date and not r["draft"] and all(t in assets for t in TABLES):
            found.append((date[1], assets))
    return max(found, key=lambda f: f[0], default=None)


def download(asset, path):
    """Downloads one table and compares it with the checksum GitHub made when it was uploaded."""
    digest = hashlib.sha256()
    with fetch(asset["browser_download_url"]) as r, open(path, "wb") as f:
        while part := r.read(1 << 20):
            digest.update(part)
            f.write(part)
    if asset.get("digest") != f"sha256:{digest.hexdigest()}":
        sys.exit(f"{asset['name']} does not match GitHub's checksum")


def ready(pages):
    with open(f"{pages}/facts.json") as f:
        return next(s[1] for s in json.load(f)["status"] if s[0] == "ready")


def ready_studies(pages):
    with open(f"{pages}/studies.json") as f:
        return {s["id"] for s in json.load(f) if s["status"] == "ready"}


def link(old, new):
    """A copy of the old edition that takes no room. The manifest is left out: it is written anew."""
    shutil.copytree(old, new, copy_function=os.link, ignore=lambda folder, _: ["manifest.json"] if folder == old else [])


def add_file(edition, file, target):
    """Makes a new edition in the folder `target`, whose name is the edition's, with one file more or in place of the one of that name. It shares every
    other file with the old one, which does not change."""
    if os.path.exists(target):
        sys.exit(f"{target} exists")
    edition, target, name = os.path.realpath(edition), os.path.abspath(target), os.path.basename(file)
    with open(f"{edition}/manifest.json") as f:
        old = json.load(f)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(target), prefix=".add-") as work:
        made = f"{work}/edition"
        link(edition, made)
        if os.path.exists(f"{made}/{name}"):
            os.remove(f"{made}/{name}")  # a hard link to the old edition's
        shutil.copyfile(file, f"{made}/{name}")
        os.chmod(f"{made}/{name}", 0o644)
        write_manifest(made, os.path.basename(target), old["counts"], old["checks"], old.get("catalog", old["edition"]), old.get("specimens"), old.get("changes_after"), edition)
        os.rename(made, target)


def refresh(old, editions, releases_url=RELEASES):
    old = os.path.realpath(old)
    with open(f"{old}/manifest.json") as f:
        manifest = json.load(f)
    with fetch(releases_url) as r:
        release = newest(json.load(r))
    live = manifest.get("catalog", manifest["edition"])
    if not release or release[0] <= live:
        return None
    date, assets = release
    target = f"{editions}/{date}"
    if os.path.exists(target):
        sys.exit(f"{target} exists but is not live: it failed its check, or someone switched back. Remove it to try again.")
    with tempfile.TemporaryDirectory(dir=editions, prefix=".refresh-") as work:
        os.mkdir(f"{work}/tables")
        for t in TABLES:
            download(assets[t], f"{work}/tables/{t}")
        # The releases list ITS. The studies of other genes are those the edition was made with.
        catalog.main(f"{work}/tables", f"{work}/made", f"{old}/loci" if os.path.isdir(f"{old}/loci") else None)
        before, after = ready(f"{old}/pages"), ready(f"{work}/made")
        if after < SMALLEST_SHARE * before:
            sys.exit(f"the catalog of {date} has {after:,} ready studies, down from {before:,}: look at it before using it")
        listed = ready_studies(f"{old}/pages")
        lost = sorted(listed - ready_studies(f"{work}/made"))
        if len(lost) > max(1, MOST_LOST * len(listed)):
            sys.exit(f"the catalog of {date} lacks {len(lost):,} of the {len(listed):,} ready studies that the site lists, such as {', '.join(lost[:5])}: look at it before using it")
        link(old, f"{work}/edition")
        place_catalog(f"{work}/made", f"{work}/edition")
        write_manifest(f"{work}/edition", date, manifest["counts"], manifest["checks"], date, manifest.get("specimens"), manifest.get("changes_after"), old)
        os.rename(f"{work}/edition", target)
    return target


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    if made := refresh(*sys.argv[1:]):
        print(made)
