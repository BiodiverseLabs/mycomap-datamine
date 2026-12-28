#!/bin/bash
# Gets the references that names.py names with, on the machine of an upload:
#
#   get_references.sh s3://BUCKET HAVE
#
# references/now.json in the storage says which files are in use: {"references": the set, "files": {name: SHA-256}}. The site's server writes it for each new set of
# renew.py. They go to HAVE/references, and the name of the set into HAVE/about.json. Without it, the machine takes the ones in worker/, which worker.sh put there.
set -euo pipefail
store="$1"; have="$2"; mkdir -p "$have"
if ! aws s3 ls "$store/references/now.json" > /dev/null; then
  aws s3 sync --quiet "$store/worker/" "$have/" --exclude "*" --include "references/*"; exit
fi
mkdir -p "$have/references"
aws s3 cp --quiet "$store/references/now.json" "$have/now.json"
python3 -c 'import json, sys; [print(sha, name, sep="  ") for name, sha in json.load(open(sys.argv[1]))["files"].items()]' "$have/now.json" > "$have/sums"
while read -r sha name; do aws s3 cp --quiet "$store/references/files/$sha" "$have/references/$name"; done < "$have/sums"
(cd "$have/references" && sha256sum --quiet -c ../sums)
python3 -c 'import json, os, sys
now, path = json.load(open(sys.argv[1])), sys.argv[2]
about = json.load(open(path)) if os.path.exists(path) else {}
json.dump({**about, "references": now["references"]}, open(path, "w"))' "$have/now.json" "$have/about.json"
