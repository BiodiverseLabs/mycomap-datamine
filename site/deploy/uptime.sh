#!/bin/bash
# Is the site answering? Run every 5 minutes by datamine-uptime.timer. Fails only after 5 tries, 30 seconds apart: a deploy
# or a new edition restarts the site, and that is not an outage.
# DATAMINE_UPTIME_URL, DATAMINE_UPTIME_TRIES and DATAMINE_UPTIME_WAIT change the address, tries and seconds (tests).
set -uo pipefail

url="${DATAMINE_UPTIME_URL:-http://127.0.0.1:5200/healthz}"
tries="${DATAMINE_UPTIME_TRIES:-5}"
for i in $(seq 1 "$tries"); do
  if curl -fsS -o /dev/null -m 10 "$url" 2>/dev/null; then exit 0; fi
  if [ "$i" -lt "$tries" ]; then sleep "${DATAMINE_UPTIME_WAIT:-30}"; fi
done
echo "GET $url: no good answer in $tries tries" >&2
exit 1
