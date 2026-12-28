#!/bin/bash
# Deploy one commit of this repository to the server.
#
#   sudo /usr/local/lib/datamine/deploy.sh <full commit sha>
#
# Compiles the program here, puts it and the pages in /srv/datamine/releases/<sha>, checks that it can read the edition in
# use, then restarts the site. If the site does not come back, the release before it is switched on again.
# Roll back by deploying the earlier commit: a release still on the disk is not compiled again.
set -euo pipefail

sha="${1:-}"
if ! [[ "$sha" =~ ^[0-9a-f]{40}$ ]]; then echo "usage: deploy.sh <full 40-character commit sha>" >&2; exit 64; fi
if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo." >&2; exit 1; fi
. "$(dirname "$0")/lib.sh"
one_at_a_time
repository="${DATAMINE_REPOSITORY:-https://github.com/BiodiverseLabs/mycomap-datamine.git}"
source="$root/source/repository"
release="$root/releases/$sha"
build() { runuser -u datamine-build -- "$@"; }

if [ ! -d "$release" ]; then
  echo "== fetching $sha"
  cd "$root/source"
  [ -d "$source" ] || build git clone -q --no-checkout "$repository" "$source"
  build git -C "$source" fetch -q origin
  build git -C "$source" checkout -q --force --detach "$sha"
  echo "== compiling (several minutes the first time)"
  # In the program's own folder, because its .cargo/config.toml says how SQLite is built.
  build env -C "$source/site/server" RUSTC=rustc-1.97 cargo-1.97 build --release --locked --quiet
  build env RUSTC=rustc-1.97 cargo-1.97 build --release --locked --quiet --manifest-path "$source/search/Cargo.toml"
  rm -rf "$release.next"
  install -d -m 755 "$release.next"
  install -m 755 "$source/site/server/target/release/datamine-server" "$release.next/"
  cp -r "$source/site/web" "$source/site/edition" "$release.next/"
  # What the daily update of the specimens makes their search files with.
  install -D -m 755 "$source/search/target/release/its-search" "$release.next/search/target/release/its-search"
  install -m 644 "$source/search/prepare_vouchers.py" "$release.next/search/"
  # What cleans the reads of MycoMap.org's sequencing runs and makes their reports.
  install -m 755 "$source/search/target/release/near" "$release.next/search/target/release/near"
  cp -r "$source/specimens" "$source/uploads" "$source/sequences" "$source/chimeras" "$release.next/"
  chown -R root:root "$release.next"
  chmod -R u=rwX,go=rX "$release.next"
  mv "$release.next" "$release"
fi

if [ -e "$root/current" ]; then
  echo "== checking it reads the edition in use"
  # Its files were read through when it was switched on. A setting, not an argument, because an older program may be the one going in.
  DATAMINE_CHECKED="$root/current/" runuser -u datamine -- "$release/datamine-server" check "$root/current/"
  # The compile and the check pushed some of them out of memory.
  load_search_files "$root/current"
fi
before="$(readlink "$root/release" || true)"
switch "$root/release" "$release"
echo "release $sha is switched on"
[ -e "$root/current" ] || echo "no edition is installed yet: run edition.sh install next"

# Keep this release and the one before it.
for old in "$root"/releases/*; do
  [ "$old" = "$release" ] || [ "$old" = "$before" ] || rm -rf "$old"
done
