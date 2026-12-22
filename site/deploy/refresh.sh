#!/bin/bash
# Bring the study catalog up to date from the newest weekly release on GitHub. Run daily by datamine-refresh.timer; does
# nothing when there is no newer catalog. The new edition is checked before the site switches to it (edition.sh use).
# DATAMINE_RELEASES is another address for the list of releases (tests).
set -euo pipefail
. "$(dirname "$0")/lib.sh"
one_at_a_time
cd /
made="$(runuser -u datamine-data -- "$root/python/bin/python" -I "$root/release/edition/refresh.py" "$root/current" "$root/editions" ${DATAMINE_RELEASES:+"$DATAMINE_RELEASES"})"
if [ -z "$made" ]; then echo "the catalog is up to date"; exit 0; fi
"$(dirname "$0")/edition.sh" use "$(basename "$made")"
