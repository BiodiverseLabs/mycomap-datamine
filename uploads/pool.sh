#!/bin/bash
# What the machine of an upload runs: takes one pool from private storage, checks and counts it, and leaves its report beside it.
#
#   pool.sh BUCKET ID
#
# The site's server starts the machine (site/server/src/uploads.rs) and reads uploads/ID/status.json, which this writes:
#   {"run", "at", "state": "running" | "done" | "failed", "step", "message", "summary"}
# taxonomy.json, beside it, has the names MycoMap.org uses today (names.py).
# job.json is {"id", "run", "title", "joins", "replaces"}. A pool that joins leaves its counts at uploads/ID/report/counts.parquet, and is compared with those of the
# other pools that did (pools.py), before it is released. Any other pool stays by itself.
# worker/ in the same storage holds this file, uploads.tgz (this folder, sequences/ and chimeras/), near (search/src/bin/near.rs, built for the machine), references/
# (names.py; get_references.sh takes newer ones when there are any), listed/, edition/ and counted/ (listed.py and neighbours.py), and about.json, which says what data they are (report.py).
set -uo pipefail
export HOME="${HOME:-/root}" AWS_REGION="${AWS_REGION:-us-east-1}"
bucket="$1"; id="$2"; store="s3://$bucket"; mine="$store/uploads/$id"; work="${POOL_WORK:-/w}"; python="${POOL_PYTHON:-/opt/py/bin/python}"
[[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "not an id: $id" >&2; exit 64; }
umask 077; mkdir -p "$work"; cd "$work" || exit 1
shutdown -h +360 2>/dev/null             # whatever happens, the machine doesn't stay

run=""; step="Starting"; ticker=""
say() { # state, message
  python3 -c 'import json,sys,time,os
s = {"run": sys.argv[1], "at": int(time.time()), "state": sys.argv[2], "step": sys.argv[3], "message": sys.argv[4]}
if sys.argv[2] == "done": s["summary"] = json.load(open("pool/summary.json"))
json.dump(s, sys.stdout)' "$run" "$1" "$step" "${2:-}" > status.json && aws s3 cp --quiet status.json "$mine/status.json"
}
end() {
  local code=$?
  [ -n "$ticker" ] && kill "$ticker" 2>/dev/null
  # What went wrong with the person's own files is told as it is. Anything else is ours.
  if [ "$code" = 65 ]; then say failed "$(head -c 4000 problem.txt)"
  elif [ "$code" != 0 ]; then say failed "Something went wrong on our side while this ran: $step."; aws s3 cp --quiet log.txt "$store/logs/$id.txt"; fi
  shutdown -c 2>/dev/null; [ -n "${POOL_STAY:-}" ] || shutdown -h now
}
trap end EXIT
exec > log.txt 2>&1
must() { "$@" || { echo "failed: $*"; exit 1; }; }
now_at() { step="$1"; echo "$step" > step.txt; echo "== $(date -u +%T) $step"; say running; }

must aws s3 cp --quiet "$mine/job.json" job.json
run=$(must python3 -c 'import json; print(json.load(open("job.json"))["run"])') || exit 1
title=$(must python3 -c 'import json; print(json.load(open("job.json"))["title"])') || exit 1
joins=$(must python3 -c 'import json; print("yes" if json.load(open("job.json")).get("joins") is True else "")') || exit 1
replaces=$(must python3 -c 'import json; print(json.load(open("job.json")).get("replaces") or "")') || exit 1
now_at "Preparing"
( while sleep 300; do step=$(cat step.txt); say running; done ) & ticker=$!
if [ -z "${POOL_PYTHON:-}" ]; then
  must dnf install -y -q python3.13 python3.13-pip python3.13-devel gcc-c++ pigz; must python3.13 -m venv /opt/py
fi
must aws s3 cp --quiet "$store/worker/uploads.tgz" uploads.tgz; mkdir -p program; must tar xzf uploads.tgz -C program
[ -n "${POOL_PYTHON:-}" ] || must /opt/py/bin/pip install -q -r program/uploads/requirements.txt
aws configure set default.s3.max_concurrent_requests 40
# The large files come while the reads are cut.
( aws s3 sync --quiet "$store/worker/" have/ --exclude "*" --include "near" --include "about.json" --include "listed/*" --include "edition/*" --include "counted/*" &&
  bash program/uploads/get_references.sh "$store" have && touch have.done ) & fetch=$!

now_at "Reading your files"
must aws s3 cp --quiet "$mine/sheet.tsv" sheet.tsv; mkdir -p fastq pool; must aws s3 cp --quiet --recursive "$mine/fastq/" fastq/
find fastq -iname '*.gz' -print0 | xargs -0 -r -P "$(nproc)" -n 1 gzip -d || { echo "One of the .gz files is damaged or incomplete." > problem.txt; exit 65; }
flanks=$(ls program/sequences/flanks-*.tsv | sort | tail -1)
now_at "Cutting the reads"
"$python" program/uploads/process.py cut pool sheet.tsv fastq --flanks "$flanks" --check > problem.txt || { [ -s problem.txt ] && exit 65; exit 1; }
must "$python" program/uploads/process.py cut pool sheet.tsv fastq --flanks "$flanks"
gather() { # what the other private pools hold of this one
  must aws s3 sync --quiet "$store/uploads/" others/ --exclude "*" --include "*/report/counts.parquet"
  mkdir -p others; must "$python" program/uploads/pools.py gather pool "$id" others others.parquet --replaces="$replaces"
}
others=()
now_at "Looking up every sequence in DataMine"
wait "$fetch"; [ -f have.done ] || { echo "the references did not come"; exit 1; }
chmod +x have/near
# The names MycoMap.org uses today, which the site's server left beside the pool. Without them, those that came with the references.
if aws s3 ls "$mine/taxonomy.json" > /dev/null; then must aws s3 cp --quiet "$mine/taxonomy.json" have/references/taxonomy.json; fi
if [ -n "$joins" ]; then gather; others=(--others others.parquet); fi
must "$python" program/uploads/listed.py find pool have/listed known.parquet --to-name to_name.parquet --near to_near.parquet ${others[@]+"${others[@]}"}
now_at "Counting every read"
must "$python" program/uploads/process.py count pool --flanks "$flanks" --known known.parquet ${others[@]+"${others[@]}"}
if [ -n "$joins" ]; then
  must "$python" program/uploads/pools.py write pool "$id" counts.parquet --replaces="$replaces"
  must aws s3 cp --quiet counts.parquet "$mine/report/counts.parquet"
fi
now_at "Finding the closest references and neighbours"
"$python" program/uploads/names.py to_name.parquet have/references have/near names.parquet & naming=$!
must "$python" program/uploads/neighbours.py to_near.parquet have/edition have/near neighbours.parquet --counted have/counted
must wait "$naming"
now_at "Writing the report"
[ -z "$joins" ] || gather                # a pool that was checked meanwhile may have come
about=(); [ ! -f have/about.json ] || about=(--about have/about.json)
[ ! -f have/references/taxonomy.json ] || about+=(--taxonomy have/references/taxonomy.json)
must "$python" program/uploads/report.py pool known.parquet names.parquet neighbours.parquet --title "$title" ${about[@]+"${about[@]}"} ${others[@]+"${others[@]}"}
for f in report.json:application/json report.html:text/html dm_numbers.tsv:text/tab-separated-values wells.tsv:text/tab-separated-values reads.tsv:text/tab-separated-values dropped.tsv.gz:application/gzip; do
  must aws s3 cp --quiet "pool/report/${f%%:*}" "$mine/report/${f%%:*}" --content-type "${f#*:}"
done
kill "$ticker" 2>/dev/null; ticker=""; step="Finished"; must say done
