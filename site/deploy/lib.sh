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
  for _ in 1 2; do cat "$1"/*.seg > /dev/null || true; done
}

# Points a link at a new target in one step, so it never points nowhere.
point() { # link, target
  ln -sfn "$2" "$1.next"
  mv -T "$1.next" "$1"
}

# Restarts the site and waits until it answers with the edition that is switched on.
restart_site() {
  local edition; edition="$(basename "$(readlink "$root/current")")"
  systemctl restart datamine || return 1
  for _ in $(seq 1 "${DATAMINE_START_TRIES:-60}"); do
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
