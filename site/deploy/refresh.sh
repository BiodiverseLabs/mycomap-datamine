#!/bin/bash
# Bring one part of the data up to date. Does nothing when there is nothing newer. The new edition is checked before the site
# switches to it (edition.sh use).
#
#   refresh.sh             the study catalog, from the newest weekly release on GitHub (datamine-refresh.timer)
#   refresh.sh specimens   the specimens, from MycoMap.org's nightly files (datamine-specimens.timer)
#
# DATAMINE_RELEASES and DATAMINE_DOWNLOADS are other addresses for the two lists of files (tests).
set -euo pipefail
. "$(dirname "$0")/lib.sh"
case "${1:-catalog}" in
  catalog) script=refresh.py list="${DATAMINE_RELEASES:-}" ;;
  specimens) script=update_specimens.py list="${DATAMINE_DOWNLOADS:-}" ;;
  *) echo "usage: refresh.sh [catalog|specimens]" >&2; exit 64 ;;
esac
one_at_a_time
cd /
made="$(runuser -u datamine-data -- "$root/python/bin/python" -I "$root/release/edition/$script" "$root/current" "$root/editions" ${list:+"$list"})"
if [ -z "$made" ]; then echo "the ${1:-catalog} data is up to date"; exit 0; fi
"$(dirname "$0")/edition.sh" use "$(basename "$made")"
