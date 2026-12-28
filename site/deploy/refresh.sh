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
# DATAMINE_RELEASES and DATAMINE_DOWNLOADS are other addresses for the two lists of files, and DATAMINE_MYCOMAP another MycoMap.org (tests).
set -euo pipefail
. "$(dirname "$0")/lib.sh"
if [ "${1:-}" = changes ]; then
  # The key goes to that one process and to an account that runs nothing else, never into a command line.
  DATAMINE_KEY="$(sed -n "s/^DATAMINE_MYCOBLAST_KEY=//p" /etc/datamine/datamine.env | tail -1 | tr -d "\"' ")"
  [ -n "$DATAMINE_KEY" ] || exit 0  # not switched on
  export DATAMINE_KEY
  cd /
  exec runuser -u datamine-changes -- "$root/python/bin/python" -I "$root/release/edition/follow_changes.py" "$root/current" "$root/changes" ${DATAMINE_MYCOMAP:+"$DATAMINE_MYCOMAP"}
fi
case "${1:-catalog}" in
  catalog) script=(refresh.py) list="${DATAMINE_RELEASES:-}" ;;
  specimens) script=(update_specimens.py) list="${DATAMINE_DOWNLOADS:-}" ;;
  genbank) script=(genbank_release.py update) list="${DATAMINE_RELEASES:-}" ;;
  *) echo "usage: refresh.sh [catalog|specimens|genbank|changes]" >&2; exit 64 ;;
esac
one_at_a_time
cd /
made="$(runuser -u datamine-data -- "$root/python/bin/python" -I "$root/release/edition/${script[0]}" "${script[@]:1}" "$root/current" "$root/editions" ${list:+"$list"})"
if [ -z "$made" ]; then echo "the ${1:-catalog} data is up to date"; exit 0; fi
"$(dirname "$0")/edition.sh" use "$(basename "$made")"
