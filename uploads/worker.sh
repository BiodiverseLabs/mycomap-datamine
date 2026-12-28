#!/bin/bash
# Fills worker/ in the storage of the uploads, which the machine of each pool reads. Run it after a change to uploads/, sequences/ or chimeras/, on an ARM computer, as
# the machines are:
#
#   uploads/worker.sh BUCKET [listed DIR] [edition DIR] [counted DIR] [references DIR] [about FILE]
#
# Without folders it only replaces the programs. The folders are described in listed.py, neighbours.py and names.py. Give edition, counted and listed of
# one edition together: they have to be of the same data. Give about, which report.py describes, whenever any of the folders is given.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"; to="s3://${1:?usage: worker.sh BUCKET [listed DIR] [edition DIR] [counted DIR] [references DIR] [about FILE]}/worker"; shift
[ "$(uname -m)" = aarch64 ] || { echo "The machines are ARM, and this computer isn't, so near would not run there." >&2; exit 1; }
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
(cd "$here/search" && cargo build --release --locked --bin near)
tar czf "$work/uploads.tgz" -C "$here" --exclude=tests --exclude=__pycache__ uploads sequences chimeras
while [ $# -gt 1 ]; do
  case "$1" in listed|counted|references) aws s3 sync --quiet --delete "$2/" "$to/$1/" ;;
    about) python3 -c 'import json, sys; a = json.load(open(sys.argv[1])); assert a["edition"] and a["references"]' "$2"; aws s3 cp --quiet "$2" "$to/about.json" ;;
    edition) aws s3 sync --quiet --delete "$2/" "$to/edition/" --exclude "*" --include "samples.ITS*.seg" ;; *) echo "not a folder of worker/: $1" >&2; exit 64 ;; esac
  shift 2
done
aws s3 cp --quiet "$here/search/target/release/near" "$to/near"
aws s3 cp --quiet "$work/uploads.tgz" "$to/uploads.tgz"; aws s3 cp --quiet "$here/uploads/pool.sh" "$to/pool.sh"; aws s3 cp --quiet "$here/uploads/names.sh" "$to/names.sh"
echo "worker/ is up to date"
