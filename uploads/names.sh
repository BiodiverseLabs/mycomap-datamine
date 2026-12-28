#!/bin/bash
# What the machine of the monthly look runs: works out which names finished reports would have with the references in use now, and changes none of them.
#
#   names.sh BUCKET ID
#
# The site's server starts it (site/server/src/uploads.rs) with uploads/ID/job.json, {"run", "pools": {pool: version of its report}}, and taxonomy.json beside it (names.py).
# A report that would change is left as uploads/POOL/report/next/, with changed.tsv, the list of what would. uploads/ID/status.json says how far this is, as pool.sh does, and its
# summary has for each pool {"of": the version it was made from, "references", "named_with", "changed", "reads", "gained", "lost"} (again.py). The server puts
# the new report in the place of the old one when someone asks for it.
set -uo pipefail
export HOME="${HOME:-/root}" AWS_REGION="${AWS_REGION:-us-east-1}"
bucket="$1"; id="$2"; store="s3://$bucket"; mine="$store/uploads/$id"; work="${POOL_WORK:-/w}"; python="${POOL_PYTHON:-/opt/py/bin/python}"
[[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "not an id: $id" >&2; exit 64; }
umask 077; mkdir -p "$work"; cd "$work" || exit 1
shutdown -h +360 2>/dev/null             # whatever happens, the machine doesn't stay
ticker=""
say() { # state
  python3 -c 'import json, sys, time
s = {"run": sys.argv[1], "at": int(time.time()), "state": sys.argv[2]}
if sys.argv[2] == "done": s["summary"] = json.load(open("summary.json"))
json.dump(s, sys.stdout)' "$id" "$1" > status.json && aws s3 cp --quiet status.json "$mine/status.json"
}
end() {
  local code=$?
  [ -n "$ticker" ] && kill "$ticker" 2>/dev/null
  if [ "$code" != 0 ]; then say failed; aws s3 cp --quiet log.txt "$store/logs/$id.txt"; fi
  shutdown -c 2>/dev/null; [ -n "${POOL_STAY:-}" ] || shutdown -h now
}
trap end EXIT
exec > log.txt 2>&1
must() { "$@" || { echo "failed: $*"; exit 1; }; }

must aws s3 cp --quiet "$mine/job.json" job.json
say running
( while sleep 300; do say running; done ) & ticker=$!
if [ -z "${POOL_PYTHON:-}" ]; then
  must dnf install -y -q python3.13 python3.13-pip python3.13-devel gcc-c++; must python3.13 -m venv /opt/py
fi
must aws s3 cp --quiet "$store/worker/uploads.tgz" uploads.tgz; mkdir -p program; must tar xzf uploads.tgz -C program
[ -n "${POOL_PYTHON:-}" ] || must /opt/py/bin/pip install -q -r program/uploads/requirements.txt
must bash program/uploads/get_references.sh "$store" have
must aws s3 cp --quiet "$store/worker/near" have/near; chmod +x have/near
if aws s3 ls "$mine/taxonomy.json" > /dev/null; then must aws s3 cp --quiet "$mine/taxonomy.json" have/references/taxonomy.json; fi
date=$(must python3 -c 'import json, os; print(json.load(open("have/about.json"))["references"] if os.path.exists("have/about.json") else "")') || exit 1
[ -n "$date" ] || { echo "the references have no date"; exit 1; }
pools=$(must python3 -c 'import json; print(*json.load(open("job.json"))["pools"], sep="\n")') || exit 1
for pool in $pools; do
  [[ "$pool" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "not an id: $pool"; exit 1; }
  # One that was removed meanwhile is passed over.
  if aws s3 ls "$store/uploads/$pool/report/report.json" > /dev/null; then must aws s3 cp --quiet "$store/uploads/$pool/report/report.json" "reports/$pool/report.json"; fi
done
[ -d reports ] || { echo '{}' > summary.json; say done; exit 0; }
must "$python" program/uploads/again.py reports have/references have/near new --references-of "$date"
must python3 -c 'import json, os
of = json.load(open("job.json"))["pools"]
json.dump({p: {"of": of[p], **json.load(open(f"new/{p}/summary.json"))} for p in sorted(os.listdir("new"))}, open("summary.json", "w"))'
for pool in $(ls new); do
  [ "$(python3 -c 'import json, sys; print(json.load(open("summary.json"))[sys.argv[1]]["changed"])' "$pool")" != 0 ] || continue
  for f in report.json:application/json report.html:text/html dm_numbers.tsv:text/tab-separated-values wells.tsv:text/tab-separated-values reads.tsv:text/tab-separated-values changed.tsv:text/tab-separated-values; do
    must aws s3 cp --quiet "new/$pool/${f%%:*}" "$store/uploads/$pool/report/next/${f%%:*}" --content-type "${f#*:}"
  done
done
kill "$ticker" 2>/dev/null; ticker=""; must say done
