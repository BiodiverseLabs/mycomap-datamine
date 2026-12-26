# Shared by deploy.sh, edition.sh and refresh.sh.
root=/srv/datamine
address=http://127.0.0.1:5200

# One deploy, edition switch or refresh at a time. A script that calls another holds the lock already.
one_at_a_time() {
  if [ -z "${DATAMINE_LOCKED:-}" ]; then
    exec 9> /run/datamine-change.lock
    flock --nonblock 9 || { echo "another deploy, edition switch or refresh is running" >&2; exit 75; }
    export DATAMINE_LOCKED=1
  fi
}

# Reads an edition's search files into memory, so that searches don't wait for the disk. Linux gives up a file that was read once before one
# that was read again, and a compile, a check or the site's start reads far more than fits. So: twice.
load_search_files() { # edition folder
  local files; mapfile -t files < <(search_files "$1")
  for _ in 1 2; do cat "${files[@]}" > /dev/null || true; done
}

# The same for the live edition, every 5 minutes (datamine-uptime.service). Not during a deploy, edition switch or refresh: those load the files
# themselves, and a new program or edition should not have to share the disk while it starts.
keep_search_files() {
  flock --nonblock --shared "${DATAMINE_LOCK:-/run/datamine-change.lock}" true || return 0
  load_search_files "$root/current"
}

# Lets go of the memory that search files of an edition no longer in use still hold. Linux keeps files that were read often over newly read
# ones, so the live edition's could stay on the disk for hours. Files that the two editions share stay in memory.
forget_search_files() { # edition folder, the edition in use
  local file shared
  shared=" $(stat -Lc %i "$2"/*.seg 2>/dev/null | tr '\n' ' ')"
  for file in "$1"/*.seg; do
    [ -f "$file" ] || continue
    [[ "$shared" != *" $(stat -Lc %i "$file") "* ]] || continue
    dd if="$file" iflag=nocache count=0 status=none || true  # copies nothing
  done
}

# The search files that belong in memory: all but what DATAMINE_ON_DISK leaves on the disk. It names shelves (site/edition/shelves.py) and "loci",
# which is 18S and 28S. The program reads the same setting and has the same default (ON_DISK in site/server/src/edition.rs).
search_files() { # edition folder
  local file name on_disk; on_disk="$(sed -n 's/^DATAMINE_ON_DISK=//p' "${DATAMINE_ENV:-/etc/datamine/datamine.env}" 2>/dev/null | tail -1 | tr -d "\"' ")"
  on_disk=",${on_disk:-likely_errors,other,loci},"
  for file in "$1"/*.seg; do
    name="${file##*/}"; name="${name%.seg}"
    case "$name" in samples.18S_*|samples.28S_*) [[ "$on_disk" != *,loci,* ]] || continue ;; esac
    [[ "$on_disk" != *",${name##*.},"* ]] || continue
    printf '%s\n' "$file"
  done
}

# Points a link at a new target in one step, so it never points nowhere.
point() { # link, target
  ln -sfn "$2" "$1.next"
  mv -T "$1.next" "$1"
}

# Restarts the site and waits until it answers with the edition that is switched on. It starts in about 15 seconds, or 47 when the disk was busy.
restart_site() {
  local edition; edition="$(basename "$(readlink "$root/current")")"
  systemctl restart datamine || return 1
  for _ in $(seq 1 "${DATAMINE_START_TRIES:-120}"); do
    if curl -fsS -m 5 "$address/healthz" 2>/dev/null | grep -qF "\"edition\":\"$edition\""; then return 0; fi
    sleep 1
  done
  echo "the site did not answer with edition $edition: journalctl -u datamine" >&2
  return 1
}

# Switches a link and restarts. If the site does not come back, switches back.
switch() { # link, target
  local before; before="$(readlink "$1" || true)"
  point "$1" "$2"
  if [ ! -e "$root/release" ] || [ ! -e "$root/current" ]; then return 0; fi  # first setup: the other half is still missing
  if restart_site; then return 0; fi
  if [ -n "$before" ] && [ "$before" != "$2" ]; then
    echo "going back to $before" >&2
    point "$1" "$before"
    restart_site || echo "the site does not answer with $before either" >&2
  fi
  return 1
}
