#!/bin/bash
# Install an edition of the data, or switch between the ones on this server.
#
#   sudo /usr/local/lib/datamine/edition.sh install <file or https address> <sha256>
#   sudo /usr/local/lib/datamine/edition.sh use <name>
#   sudo /usr/local/lib/datamine/edition.sh list
#
# The file is a .tar.gz with one folder, named like the edition. An edition is checked in full (every checksum, row count and
# test question) before the site switches to it. If the site does not come back, the edition before it is switched on again.
set -euo pipefail

usage() { sed -n '4,6s/^# *//p' "$0" >&2; exit 64; }
. "$(dirname "$0")/lib.sh"
editions="$root/editions"
valid_name() { [[ "$1" =~ ^[0-9a-z][0-9a-z.-]*$ ]]; }

use() {
  valid_name "$1" && [ -d "$editions/$1" ] || { echo "there is no edition $1 in $editions" >&2; exit 1; }
  [ -e "$root/release" ] || { echo "deploy the program first: deploy.sh" >&2; exit 1; }
  before="$(readlink "$root/current" || true)"
  # Files it shares with the edition that is on now were read through when that one was switched on.
  DATAMINE_CHECKED="${before:+$root/current/}" runuser -u datamine -- "$root/release/datamine-server" check "$editions/$1"
  # Read the search files into memory first, so that the first searches after the switch don't wait for the disk.
  load_search_files "$editions/$1"
  switch "$root/current" "$editions/$1"
  if [ -n "$before" ] && [ "$(readlink -f "$before")" != "$(readlink -f "$editions/$1")" ]; then
    forget_search_files "$before" "$editions/$1"
    load_search_files "$editions/$1"
  fi
  echo "edition $1 is switched on"
}

case "${1:-}" in
  list)
    [ $# -eq 1 ] || usage
    live="$(basename "$(readlink "$root/current" || true)")"
    for folder in "$editions"/*/; do
      [ -d "$folder" ] || continue
      name="$(basename "$folder")"
      echo "$name$([ "$name" = "$live" ] && echo ' (switched on)' || true)"
    done
    ;;
  use)
    [ $# -eq 2 ] || usage
    if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo." >&2; exit 1; fi
    one_at_a_time
    use "$2"
    # Keep this edition, the one before it and the newest other one. Files they share are stored once.
    keep="$(basename "${before:-none}")"
    ls -1t "$editions" | { grep -vxF -e "$2" -e "$keep" || true; } | tail -n +2 | while read -r old; do rm -rf "${editions:?}/$old"; done
    ;;
  install)
    [ $# -eq 3 ] && [[ "$3" =~ ^[0-9a-f]{64}$ ]] || usage
    if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo." >&2; exit 1; fi
    one_at_a_time
    work="$(mktemp -d "$root/.install-XXXXXX")"
    trap 'rm -rf "$work"' EXIT
    mkdir "$work/out"
    # In one pass, because the disk is slow and an edition is large. Nothing leaves $work before the checksum is right.
    mkfifo "$work/copy"
    sha256sum < "$work/copy" > "$work/sum" &
    summing=$!
    case "$2" in
      https://*) curl -fsS "$2" ;;
      *) cat "$2" ;;
    esac | tee "$work/copy" | { tar -xz -C "$work/out" --no-same-owner --no-same-permissions && cat > /dev/null; } ||
      { echo "the file could not be read to its end or unpacked; nothing changed" >&2; exit 1; }
    wait "$summing"
    [ "$(cut -c1-64 "$work/sum")" = "$3" ] || { echo "the file does not match the checksum; nothing changed" >&2; exit 1; }
    name="$(ls "$work/out")"
    if ! valid_name "$name" || [ ! -f "$work/out/$name/manifest.json" ]; then echo "the file does not hold one edition; nothing changed" >&2; exit 1; fi
    if [ -e "$editions/$name" ]; then echo "edition $name is already here, and an edition never changes: edition.sh use $name" >&2; exit 1; fi
    chown -R datamine-data:datamine-data "$work/out/$name"
    chmod -R u=rwX,go=rX "$work/out/$name"
    mv "$work/out/$name" "$editions/$name"
    use "$name"
    ;;
  *) usage ;;
esac
