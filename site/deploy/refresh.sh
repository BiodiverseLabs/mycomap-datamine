#!/bin/bash
# Bring one part of the data up to date. Does nothing when there is nothing newer. The new edition is checked before the site
# switches to it (edition.sh use).
#
#   refresh.sh             the study catalog, from the newest weekly release on GitHub (datamine-refresh.timer)
#   refresh.sh specimens   the specimens, from MycoMap.org's nightly files (datamine-specimens.timer)
#   refresh.sh genbank     GenBank's records and sets, from the newest weekly release on GitHub (datamine-genbank.timer)
#   refresh.sh changes     the specimens that changed since then, from MycoMap.org's list (datamine-changes.timer). It makes no
#                          edition: the site puts them in front of the one it has, without a restart
#
#   refresh.sh runs        the reports of MycoMap.org's sequencing runs (datamine-runs.timer)
#   refresh.sh reads       cleans the reads of the next run that has them ready, for its report (datamine-reads.timer)
#
# DATAMINE_RELEASES and DATAMINE_DOWNLOADS are other addresses for the two lists of files, and DATAMINE_MYCOMAP another MycoMap.org (tests).
set -euo pipefail
. "$(dirname "$0")/lib.sh"
case "${1:-}" in changes | runs | reads)
  # The key goes to that one process and to an account that runs nothing else, never into a command line.
  DATAMINE_KEY="$(sed -n "s/^DATAMINE_MYCOBLAST_KEY=//p" /etc/datamine/datamine.env | tail -1 | tr -d "\"' ")"
  [ -n "$DATAMINE_KEY" ] || exit 0  # not switched on
  export DATAMINE_KEY
  cd /
  as="runuser -u datamine-changes --"
  case "$1" in
    changes) exec $as "$root/python/bin/python" -I "$root/release/edition/follow_changes.py" "$root/current" "$root/changes" ${DATAMINE_MYCOMAP:+"$DATAMINE_MYCOMAP"} ;;
    runs) exec $as "$root/python/bin/python" -I "$root/release/edition/run_reports.py" "$root/current" "$root/reports" --references "$root/references" ${DATAMINE_MYCOMAP:+--site "$DATAMINE_MYCOMAP"} ;;
    # Nothing to read unless some runs may be, before their list is there, or without the references to name what is found.
    reads) only="$(sed -n "s/^DATAMINE_READ_RUNS=//p" /etc/datamine/datamine.env | tail -1 | tr -d "\"' ")"
      [ -n "$only" ] || exit 0
      [ -e "$root/reports/reports.sqlite" ] && [ -e "$root/references/u.tsv.gz" ] || exit 0
      exec $as "$root/python-reads/bin/python" -I "$root/release/specimens/new_runs.py" "$root/current" "$root/reports" --flanks "$root/release/sequences/flanks-2026-12-27.tsv" \
        --only "$only" --references "$root/references" --near "$root/release/search/target/release/near" ${DATAMINE_MYCOMAP:+--site "$DATAMINE_MYCOMAP"} ;;
  esac ;;
esac
case "${1:-catalog}" in
  catalog) script=(refresh.py) list="${DATAMINE_RELEASES:-}" ;;
  specimens) script=(update_specimens.py) list="${DATAMINE_DOWNLOADS:-}" ;;
  genbank) script=(genbank_release.py update) list="${DATAMINE_RELEASES:-}" ;;
  *) echo "usage: refresh.sh [catalog|specimens|genbank|changes|runs|reads]" >&2; exit 64 ;;
esac
one_at_a_time
cd /
export DATAMINE_WELLS="$root/reports/wells"  # the cleaned reads of sequencing runs, for the specimens
made="$(runuser -u datamine-data -- "$root/python/bin/python" -I "$root/release/edition/${script[0]}" "${script[@]:1}" "$root/current" "$root/editions" ${list:+"$list"})"
if [ -z "$made" ]; then echo "the ${1:-catalog} data is up to date"; exit 0; fi
"$(dirname "$0")/edition.sh" use "$(basename "$made")"
