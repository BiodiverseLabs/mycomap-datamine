#!/bin/bash
# A speed test of DataMine on a rented server that holds nothing else. Not for the live server.
#
#   sudo bash test.sh setup|facts|fetch|edition|site|update|world|heavy [HOURS]|report
#
# One stage at a time, in this order. Everything goes in $D (/data). `fetch` reads $D/links.txt: file name, tab, address. The addresses open private
# data, so the file is deleted afterwards. The site listens on 127.0.0.1 only, with no settings and no keys.
set -euo pipefail
D="${D:-/data}"; HERE="$(cd "$(dirname "$0")" && pwd)"; STAGE="${1:-}"
CODE="${CODE:-2de46796ec6cde7f97f25649bce1fbe201ab9a1d}"
EDITION="${EDITION:-2026-12-27-full}"
SUM="${SUM:-}"                     # sha256 of the edition's file
COPIES="${COPIES:-5}"              # made-up copies of the search files, for the size of the world
MAKERS="${MAKERS:-5}"              # copies made at the same time, about 12 GB each
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
[ ! -e /etc/datamine/datamine.env ] || { echo "this is a live DataMine server" >&2; exit 1; }
mkdir -p "$D/log"; cd "$D"; R="$D/r"
exec > >(tee -a "$D/log/$STAGE.log") 2>&1
say() { echo "[$(date -u +%H:%M:%S)] $*"; }
timed() { local name="$1" t=$SECONDS; shift; "$@"; say "TOOK $((SECONDS - t)) s: $name"; }

serve() { # edition, what stays on disk, then systemd-run properties
  local folder="$1" on_disk="$2"; shift 2
  systemctl stop trysite 2>/dev/null || true; systemctl reset-failed trysite 2>/dev/null || true
  sync; echo 3 > /proc/sys/vm/drop_caches; rm -f "$D"/try-results.sqlite*; echo "DATAMINE_ON_DISK=$on_disk" > "$D/env"
  systemd-run --quiet --unit trysite "$@" --setenv=DATAMINE_ACCESS=open --setenv=DATAMINE_ON_DISK="$on_disk" --setenv=DATAMINE_RESULTS="$D/try-results.sqlite" --setenv=DATAMINE_ENV="$D/env" \
    bash -c ". $R/site/deploy/lib.sh; load_search_files $folder; exec $R/site/server/target/release/datamine-server serve $folder $R/site/web 127.0.0.1:8099"
  local t=$SECONDS
  until curl -sf -o /dev/null http://127.0.0.1:8099/healthz; do
    systemctl is-active --quiet trysite || { journalctl -u trysite -n 20 --no-pager; exit 1; }
    [ $((SECONDS - t)) -lt 1800 ] || { echo "the site did not start"; exit 1; }; sleep 1
  done
  say "site started in $((SECONDS - t)) s, files read into memory first"
}

hardware_errors() { # problems the machine reported since it started
  { dmesg | grep -iE "machine check|hardware error|mce:.*(error|bank)|segfault|general protection|soft lockup|thermal.*throttl" | grep -viE "mce: CPU[0-9]+ banks|using .* banks|ras: correctable errors collector" || true; } > "$D/log/kernel-errors.txt"
  echo "kernel: $(wc -l < "$D/log/kernel-errors.txt") lines about errors"; head -5 "$D/log/kernel-errors.txt"
  ras-mc-ctl --summary 2>/dev/null | grep -v '^$' || true
}

case "$STAGE" in
setup)
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq curl git build-essential rustc-1.97 cargo-1.97 python3-venv pigz xz-utils fio stress-ng rasdaemon lm-sensors sysstat ufw >/dev/null
  ufw allow OpenSSH >/dev/null; ufw --force enable >/dev/null
  systemctl enable --now rasdaemon >/dev/null 2>&1 || true
  systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true  # restarts would spoil the timings
  mkdir -p "$R"; curl -fsSL --retry 5 "https://codeload.github.com/BiodiverseLabs/mycomap-datamine/tar.gz/$CODE" | tar xz --strip-components=1 -C "$R"
  cp "$HERE/grow.rs" "$R/search/src/bin/grow.rs"
  python3 -m venv "$D/venv"; "$D/venv/bin/pip" install -q -r "$R/site/edition/requirements.txt"
  export PATH="/usr/lib/rust-1.97/bin:$PATH"
  timed "compile the search" bash -c "cd $R/search && cargo build --release --locked 2>&1 | tail -1"
  timed "compile the site" bash -c "cd $R/site/server && cargo build --release --locked 2>&1 | tail -1"
  ;;
facts)
  lscpu | grep -E "Model name|^CPU\(s\)|Thread|Core|MHz|L2|L3" || true
  echo "microcode $(grep -m1 microcode /proc/cpuinfo | awk '{print $3}'), BIOS $(cat /sys/class/dmi/id/bios_version 2>/dev/null) $(cat /sys/class/dmi/id/bios_date 2>/dev/null)"
  free -g | head -2; lsblk -o NAME,SIZE,TYPE,MODEL,MOUNTPOINT; cat /proc/mdstat 2>/dev/null || true; df -h "$D"
  dmidecode -t memory 2>/dev/null | grep -E "^\s(Speed|Configured Memory Speed|Error Correction Type|Size):" | sort | uniq -c || true
  for job in "read 1M 8 one-file read" "randread 4k 32 random reads"; do
    set -- $job
    fio --name=t --filename="$D/fio.tmp" --size="${FIO:-20G}" --rw="$1" --bs="$2" --iodepth="$3" --ioengine=libaio --direct=1 --runtime=30 --time_based --output-format=json |
      python3 -c "import json,sys; r=json.load(sys.stdin)['jobs'][0]['read']; print('disk $1 $2:', round(r['bw']/1e3), 'MB/s,', round(r['iops']), 'reads a second')"
  done; rm -f "$D/fio.tmp"
  ;;
fetch)
  mkdir -p in/add
  timed "download" bash -c 'while IFS=$'"'\t'"' read -r name url; do printf "url = \"%s\"\noutput = \"in/%s\"\n" "$url" "$name"; done < links.txt | curl -fsS --parallel --parallel-max 6 --retry 5 -K -'
  rm -f links.txt; du -sh in
  ( cd in/add && timed "checksums of the new search files" sha256sum -c --quiet ../add.sha256 )
  ;;
edition)
  [ -n "$SUM" ] || { echo "set SUM"; exit 64; }
  timed "unpack and checksum" bash -c "set -o pipefail; tee >(sha256sum > tar.sha) < in/$EDITION.tar.gz | pigz -d | tar x -C $D"
  sleep 2; grep -q "^$SUM" tar.sha || { echo "WRONG checksum"; exit 1; }
  export PATH="$D/venv/bin:$PATH"
  timed "add the one-sample sequences" python -I "$R/site/edition/one_sample.py" add "$D/$EDITION" "$D/in/add" "$D/one"
  timed "split the search files, 4 at a time (19 min 23 s on AWS with 32 cores)" python -I "$R/site/edition/shelves.py" "$D/one" "$D/shelved" --jobs 4
  # The same files were made on AWS. The manifest holds a name, so it can differ.
  grep -v manifest.json in/shelved.sha256 > want.sha256; timed "compare with the files made on AWS" sha256sum -c --quiet want.sha256 && say "SAME files as on AWS: $(wc -l < want.sha256)"
  timed "full check of the edition (9 min 49 s on AWS)" "$R/site/server/target/release/datamine-server" check "$D/shelved"
  du -sh shelved
  ;;
site)
  if [ ! -s queries.json ]; then
    each="${EACH:-24}"
    for f in ${PICK:-samples.ITS1.seg samples.ITS2.seg samples.ITS1.11.seg samples.ITS2.9.seg}; do "$R/search/target/release/grow" pick "one/$f" "$each" 7; done | shuf --random-source=<(yes) |
      python3 -c "import json,sys; json.dump(list(dict.fromkeys(l.strip() for l in sys.stdin)), open('queries.json','w'))"
  fi
  run() { python3 -I "$HERE/site.py" queries.json "$@" || say "PROBLEM in $1"; }
  disk="$(findmnt -no SOURCE -T "$D" | sed 's/\[.*//')"
  # As small as the live server: compare with DISK-31 of 26 December (1.4 s alone, 54 a minute with 15 people)
  serve "$D/shelved" likely_errors,loci -p MemoryMax=31G -p MemorySwapMax=0 -p "AllowedCPUs=${LIVE_CPUS:-0-3}" -p "IOReadIOPSMax=$disk 3000" -p "IOReadBandwidthMax=$disk 125M"
  run "LIKE THE LIVE SERVER"
  serve "$D/shelved" likely_errors,loci; run "WHOLE SERVER" save answers.json
  serve "$D/shelved" none; run "WHOLE SERVER, ALL IN MEMORY"
  run "ALSO LIKELY ERRORS" show
  systemctl stop trysite; hardware_errors
  ;;
update)
  # The daily specimen update beside a site that people search. It reads MycoMap.org's public nightly files, as the live server does.
  serve "$D/shelved" likely_errors,loci
  export PATH="$D/venv/bin:$PATH"; mkdir -p editions; [ -e editions/shelved ] || cp -al shelved editions/shelved
  ( python3 -I "$HERE/site.py" queries.json "SEARCHES DURING THE UPDATE" ) & searching=$!
  timed "daily update" /usr/bin/time -f "most memory in one program %M kB" python -I "$R/site/edition/update_specimens.py" "$D/editions/shelved" "$D/editions" | tee made.txt || say "PROBLEM: the update failed"
  new="$(grep -o "$D/editions/[^ ]*" made.txt | tail -1 || true)"
  if [ -n "$new" ]; then timed "check of the new edition" env DATAMINE_CHECKED="$D/editions/shelved/" "$R/site/server/target/release/datamine-server" check "$new"; else say "no newer specimens, so no new edition"; fi
  wait $searching || say "PROBLEM in the searches"; systemctl stop trysite
  ;;
world)
  # Real files plus made-up copies: one with 1 to 4% of the bases changed, the rest with 4 to 12%. It measures the search itself, not the pages or the database.
  mkdir -p world; ls shelved/samples.ITS*.main.seg > real.txt
  python3 -c "import json; print('\n'.join(json.load(open('queries.json'))))" > queries.txt
  make_copy() { local n="$1" f="$2" out="world/$1.$(basename "$2")"; [ -s "$out" ] || "$R/search/target/release/grow" copy "$f" "$out" "$n$(cksum <<< "$f" | cut -c1-6)" $([ "$n" = 1 ] && echo 1 4 || echo 4 12); }
  export -f make_copy; export R
  timed "make $COPIES copies" bash -c "for n in \$(seq $COPIES); do sed \"s/^/\$n /\" real.txt; done | xargs -P $MAKERS -L1 bash -c 'make_copy \$0 \$1'"
  # Atlas and Library would take about this much of the same server.
  if [ "${OTHERS_GB:-8}" -gt 0 ]; then
    systemctl stop tryothers 2>/dev/null || true; systemd-run --quiet --unit tryothers python3 -c "import time; b=bytearray(b'x')*(${OTHERS_GB:-8}*10**9); time.sleep(10**6)"; sleep 10
  fi
  for n in $(seq 0 "$COPIES"); do
    files=($(cat real.txt) $(for k in $(seq "$n"); do ls world/$k.*; done))
    cat "${files[@]}" > /dev/null; cat "${files[@]}" > /dev/null
    for percent in 3 10; do for users in 1 15; do
      threads=$(nproc); [ "$users" = 1 ] || threads=2
      echo "SIZE $((n + 1))x $(MOST=1000 "$R/search/target/release/load" queries.txt $percent $users $threads batch "${files[@]}")"
    done; done
    awk '/^(MemAvailable|Cached|SwapFree)/{printf "%s %.0f GB  ", $1, $2/1e6} END{print ""}' /proc/meminfo
  done
  systemctl stop tryothers 2>/dev/null || true; hardware_errors
  ;;
heavy)
  # Every core at full load, with results that are checked. A day without errors does not prove that a processor is sound.
  hours="${2:-6}"; end=$((SECONDS + $(python3 -c "print(int($hours * 3600))"))); round=0; bad=0
  export PATH="/usr/lib/rust-1.97/bin:$PATH"
  echo "microcode $(grep -m1 microcode /proc/cpuinfo | awk '{print $3}')"
  sample="$(ls -S shelved/samples.ITS*.main.seg | head -1)"; want="$(sha256sum < "$sample")"; first=""
  while [ $SECONDS -lt $end ]; do
    round=$((round + 1)); say "round $round"
    for kind in "--cpu 0 --cpu-method all" "--matrix 0" "--vm $(nproc) --vm-bytes 60%"; do
      stress-ng $kind --verify --timeout "${BURST:-300}s" --metrics-brief > stress.txt 2>&1 || { bad=$((bad + 1)); say "PROBLEM: stress-ng $kind"; grep -iE "fail|error" stress.txt | head -5; }
    done
    for _ in 1 2 3; do [ "$(pigz -c -6 "$sample" | pigz -dc | sha256sum)" = "$want" ] || { bad=$((bad + 1)); say "PROBLEM: compressing and unpacking gave another file"; }; done
    ( cd "$R/search" && rm -rf "$D/again" && CARGO_TARGET_DIR="$D/again" cargo build --release --locked >/dev/null 2>&1 ) || { bad=$((bad + 1)); say "PROBLEM: compiling failed"; }
    made="$(sha256sum < "$D/again/release/its-search" || true)"; first="${first:-$made}"; [ "$made" = "$first" ] || { bad=$((bad + 1)); say "PROBLEM: compiling gave another program"; }
    serve "$D/shelved" likely_errors,loci; python3 -I "$HERE/site.py" queries.json "HEAVY $round" same answers.json || { bad=$((bad + 1)); say "PROBLEM: search answers"; }
    systemctl stop trysite; sensors 2>/dev/null | grep -E "Package|Tctl|Composite" || true; hardware_errors
  done
  say "ENDED after $round rounds with $bad problems"
  ;;
report)
  cd log; for f in facts edition site update world heavy; do [ -s $f.log ] && { echo "=== $f"; grep -vE "^\s*$" $f.log | tail -80; }; done; true
  ;;
*) sed -n '4p' "$0"; exit 64 ;;
esac
say "STAGE $STAGE DONE"
