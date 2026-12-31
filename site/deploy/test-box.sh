#!/bin/bash
# Sets up a whole DataMine server in a container and uses it: setup, deploy, editions, refresh, checks and nginx.
#
#   bash site/deploy/test-box.sh EDITION_FOLDER CATALOG_TABLES_FOLDER [BASE_IMAGE]
#
# Needs Docker and the committed state of this repository. EDITION_FOLDER is an edition made by site/edition/build.py;
# CATALOG_TABLES_FOLDER holds runs.parquet, studies.parquet, sample_units.parquet and sample_terms.parquet of a later date. NIGHT=<folder> also
# tests the daily specimens: it holds list.json, like https://mycomap.org/api/downloads, with the addresses file:///test/night/<file>. systemd runs for real;
# only swap and sysctl are left out, because a container shares them with the machine it runs on. BASE_IMAGE replaces
# ubuntu:24.04, for a network that needs its own certificates or proxy.
set -uo pipefail

edition="$(realpath "$1")"; tables="$(realpath "$2")"; base="${3:-ubuntu:24.04}"
here="$(cd "$(dirname "$0")" && pwd)"
repository="$(git -C "$here" rev-parse --show-toplevel)"
sha="$(git -C "$repository" rev-parse HEAD)"
name="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["edition"])' "$edition/manifest.json")"
box="datamine-box-$$"
failures=0
trap '[ -n "${KEEP:-}" ] || docker rm -f "$box" >/dev/null 2>&1' EXIT  # KEEP=1 leaves it, to look around
run() { docker exec "$box" bash -lc "$1"; }
check() { # what should be true, command
  if out="$(run "$2" 2>&1)"; then echo "ok   $1"; else echo "FAIL $1"; tail -5 <<<"$out" | sed 's/^/       /'; failures=$((failures + 1)); fi
}

echo "== a fresh Ubuntu 24.04"
docker build -q -t datamine-box - >/dev/null <<DOCKERFILE || exit 1
FROM $base
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq systemd systemd-sysv dbus sudo curl git openssl ca-certificates >/dev/null
RUN for t in swapon sysctl fallocate mkswap; do printf '#!/bin/sh\\nexit 0\\n' > /usr/local/sbin/\$t; chmod 755 /usr/local/sbin/\$t; done; touch /swapfile
RUN systemctl mask systemd-networkd systemd-resolved systemd-timesyncd getty.target console-getty.service unattended-upgrades apt-daily.timer apt-daily-upgrade.timer
CMD ["/sbin/init"]
DOCKERFILE
docker run -d --name "$box" --privileged --network host --cgroupns private --tmpfs /run --tmpfs /tmp "datamine-box" >/dev/null || exit 1
for _ in $(seq 30); do run 'systemctl is-system-running' 2>/dev/null | grep -qE 'running|degraded' && break; sleep 1; done
run 'mkdir -p /test/tables'
git -C "$repository" archive --prefix=checkout/ HEAD | docker cp - "$box:/test/"
git clone -q --bare "$repository" "/tmp/$box.git" && docker cp -q "/tmp/$box.git" "$box:/test/repository.git"; rm -rf "/tmp/$box.git"
tar -czf - -C "$(dirname "$edition")" --transform "s|^$(basename "$edition")|$name|" "$(basename "$edition")" | docker exec -i "$box" bash -c 'cat > /test/edition.tar.gz'
for t in runs studies sample_units sample_terms; do docker cp -q "$tables/$t.parquet" "$box:/test/tables/"; done
run 'chmod -R a+rX /test; git config --system --add safe.directory "*"'

echo "== setup"
check "setup-box.sh runs to the end" 'bash /test/checkout/site/deploy/setup-box.sh'
[ "$failures" = 0 ] || exit 1  # nothing after this would mean anything
run 'sha256sum /etc/datamine/datamine.env > /test/env'
check "and runs again, keeping the settings" 'bash /test/checkout/site/deploy/setup-box.sh --claude-key="ssh-ed25519 AAAA test" && sha256sum -c /test/env'
check "only root and the site read the settings" '[ "$(stat -c %U:%G:%a /etc/datamine/datamine.env)" = root:datamine:640 ] && ! runuser -u datamine-data -- cat /etc/datamine/datamine.env && ! runuser -u datamine-build -- cat /etc/datamine/datamine.env && ! runuser -u claude -- cat /etc/datamine/datamine.env'
check "a session secret was made" 'grep -qE "^DATAMINE_SESSION_SECRET=[0-9a-f]{64}$" /etc/datamine/datamine.env'
check "the uptime check waits until there is a site" 'systemctl start datamine-uptime && [ -z "$(/usr/local/lib/datamine/alert.sh --summary)" ]'
run 'openssl genpkey -algorithm ed25519 2>/dev/null | openssl pkey -pubout > /test/key.pem
     key="$(sed ":a;N;\$!ba;s/\n/\\\\\\\\n/g" /test/key.pem)"; sed -i "s|^DATAMINE_BRIDGE_PUBLIC_KEY=.*|DATAMINE_BRIDGE_PUBLIC_KEY='"'"'$key'"'"'|" /etc/datamine/datamine.env
     openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=datamine.mycomap.org -keyout /etc/ssl/datamine/origin.key -out /etc/ssl/datamine/origin.pem 2>/dev/null
     [ -e /proc/net/if_inet6 ] || sed -i /\\[::\\]/d /etc/nginx/sites-available/datamine  # a container may have no IPv6
     systemctl restart nginx'

echo "== deploy and editions"
tools=/usr/local/lib/datamine
check "deploy.sh refuses a short commit" "! $tools/deploy.sh ${sha:0:7}"
check "an edition waits for the program" "! $tools/edition.sh install /test/edition.tar.gz \$(sha256sum /test/edition.tar.gz | cut -c1-64)"
run 'rm -rf /srv/datamine/editions/*'
check "deploy.sh compiles and installs the commit" "DATAMINE_REPOSITORY=/test/repository.git $tools/deploy.sh $sha"
check "the units are valid" 'cd /etc/systemd/system && systemd-analyze verify datamine.service datamine-refresh.service datamine-refresh.timer datamine-specimens.service datamine-specimens.timer datamine-genbank.service datamine-genbank.timer datamine-changes.service datamine-changes.timer datamine-runs.service datamine-runs.timer datamine-reads.service datamine-reads.timer datamine-library.service datamine-library.timer datamine-uptime.service datamine-uptime.timer datamine-backup.service datamine-backup.timer datamine-offsite.service datamine-offsite.timer datamine-originals.service datamine-originals.timer datamine-alert@x.service'
check "an edition with another checksum is refused" "! $tools/edition.sh install /test/edition.tar.gz $(printf '0%.0s' $(seq 64)) && [ ! -e /srv/datamine/editions/$name ]"
check "edition.sh installs the edition and the site starts" "$tools/edition.sh install /test/edition.tar.gz \$(sha256sum /test/edition.tar.gz | cut -c1-64)"
check "the site answers with it" "curl -fsS http://127.0.0.1:5200/healthz | grep -qF '$name'"
check "the settings are complete" '! journalctl -u datamine | grep CONFIG-ALERT | grep -v DATAMINE_MYCOBLAST_KEY'
check "the site cannot change its data" 'pid=$(systemctl show -p MainPID --value datamine); [ "$(stat -c %U /proc/$pid)" = datamine ] && ! nsenter -t $pid -m runuser -u datamine -- touch /srv/datamine/editions/x'
check "keys and jobs have a folder only the site can open" '[ "$(stat -c %U:%a /var/lib/datamine-account)" = datamine:700 ] && [ -f /var/lib/datamine-account/account.sqlite ]'
check "feedback is saved in a folder only the site can open" 'curl -fsS -H "content-type: application/json" -d "{\"kind\":\"idea\",\"message\":\"test\"}" http://127.0.0.1:5200/api/v1/feedback | grep -qF true && [ "$(stat -c %U:%a /var/lib/datamine-feedback)" = datamine:700 ]'
check "saved searches, cited results, keys and feedback are copied, where only the site's account can read" 'systemctl start datamine-backup && [ "$(stat -c %U:%a /var/lib/datamine-backups)" = datamine:700 ] && [ "$(/usr/local/lib/datamine/backup.py list | wc -l)" = 4 ] && ! runuser -u datamine-data -- ls /var/lib/datamine-backups'
check "the site can't touch the copies" 'pid=$(systemctl show -p MainPID --value datamine); [ "$pid" -gt 0 ] && ! nsenter -t $pid -m runuser -u datamine -- touch /var/lib/datamine-backups/x'
check "without its settings nothing is sent, and that is no failure" 'systemctl start datamine-offsite && [ -z "$(/usr/local/lib/datamine/alert.sh --summary)" ]'
run 'printf "DATAMINE_OFFSITE_BUCKET=x.invalid\nDATAMINE_OFFSITE_REGION=us-east-1\nDATAMINE_OFFSITE_KEY=k\nDATAMINE_OFFSITE_SECRET=qqqqqqqqqq\n" | sh -c "umask 077; cat > /etc/datamine/offsite.env"'
check "a copy that can't be sent is in the login banner, and the site's account can't read the key" '! systemctl start datamine-offsite; sleep 1; /usr/local/lib/datamine/alert.sh --summary | grep "datamine-offsite failing" && journalctl -u datamine-offsite | grep "not sent" && ! journalctl | grep -qF qqqqqqqqqq && ! runuser -u datamine -- cat /etc/datamine/offsite.env'
run 'rm /etc/datamine/offsite.env /var/lib/datamine/health/datamine-offsite.json'
check "a copy can be put back" 'systemctl stop datamine && rm /var/lib/datamine-feedback/feedback.sqlite* && /usr/local/lib/datamine/backup.py restore feedback "$(date -u +%F)" && systemctl start datamine && sleep 3 && [ "$(stat -c %U /var/lib/datamine-feedback/feedback.sqlite)" = datamine ] && curl -fsS -H "content-type: application/json" -d "{\"kind\":\"idea\",\"message\":\"after\"}" http://127.0.0.1:5200/api/v1/feedback | grep -qF true && /srv/datamine/python/bin/python -c "import sqlite3; assert sqlite3.connect(\"/var/lib/datamine-feedback/feedback.sqlite\").execute(\"select count(*) from message\").fetchone()[0] == 2"'
check "deploying the same commit again compiles nothing and works" "$tools/deploy.sh $sha"

echo "== a release or an edition that does not work"
run "cp -r /srv/datamine/editions/$name /srv/datamine/editions/broken && rm /srv/datamine/editions/broken/flanks.tsv"
check "a damaged edition is refused and the site stays up" "! $tools/edition.sh use broken && curl -fsS http://127.0.0.1:5200/healthz | grep -qF '$name'"
run 'rm -rf /srv/datamine/editions/broken'
bad=0000000000000000000000000000000000000bad
run "cp -r /srv/datamine/releases/$sha /srv/datamine/releases/$bad && rm /srv/datamine/releases/$bad/web/layout.html"
check "a release that does not start is taken back" "! DATAMINE_START_TRIES=5 $tools/deploy.sh $bad && [ \"\$(readlink /srv/datamine/release)\" = /srv/datamine/releases/$sha ] && curl -fsS http://127.0.0.1:5200/healthz"

echo "== weekly refresh"
run "python3 - <<'PY'
import hashlib, json
assets = [{'name': f'{t}.parquet', 'browser_download_url': f'file:///test/tables/{t}.parquet', 'digest': 'sha256:' + hashlib.file_digest(open(f'/test/tables/{t}.parquet', 'rb'), 'sha256').hexdigest()} for t in ('runs', 'studies', 'sample_units', 'sample_terms')]
json.dump([{'tag_name': 'catalog-2099-01-05', 'draft': False, 'assets': assets}], open('/test/releases.json', 'w'))
json.dump([], open('/test/none.json', 'w'))
PY
mkdir -p /run/systemd/system/datamine-refresh.service.d; printf '[Service]\nEnvironment=DATAMINE_RELEASES=file:///test/none.json\n' > /run/systemd/system/datamine-refresh.service.d/test.conf; systemctl daemon-reload"
check "nothing happens without a newer catalog" "systemctl start datamine-refresh && curl -fsS http://127.0.0.1:5200/healthz | grep -qF '$name'"
run "sed -i 's/none.json/releases.json/' /run/systemd/system/datamine-refresh.service.d/test.conf; systemctl daemon-reload"
check "an edition without GenBank stays without" "systemctl start datamine-genbank && journalctl -u datamine-genbank | grep 'is up to date'"
check "a newer catalog becomes a new edition" "systemctl start datamine-refresh && curl -fsS http://127.0.0.1:5200/healthz | grep -qF 2099-01-05"
check "the edition before it is kept, and sharing files takes little room" "[ -d /srv/datamine/editions/$name ] && [ \"\$(stat -c %h /srv/datamine/editions/$name/datamine.sqlite)\" = 2 ]"
check "going back is one command" "$tools/edition.sh use $name && curl -fsS http://127.0.0.1:5200/healthz | grep -qF '$name'"
check "a refresh that fails is in the login banner" "! systemctl start datamine-refresh; sleep 1; run-parts /etc/update-motd.d 2>/dev/null | grep 'DATAMINE: datamine-refresh failing' && curl -fsS http://127.0.0.1:5200/healthz"

if [ -n "${NIGHT:-}" ]; then
  echo "== daily specimens"
  docker cp -q -L "$NIGHT" "$box:/test/night"
  run "python3 -c \"import json; p = '/test/night/list.json'; x = json.load(open(p)); x['latest']['sequenceChanges'] = {'after': '5'}; json.dump(x, open(p, 'w'))\""
  # It also asks MycoMap.org which observations are linked, through this network's proxy if BASE_IMAGE names one.
  run "chmod -R a+rX /test/night; mkdir -p /run/systemd/system/datamine-specimens.service.d
       printf '[Service]\nEnvironment=DATAMINE_DOWNLOADS=file:///test/night/list.json\n' > /run/systemd/system/datamine-specimens.service.d/test.conf
       env | grep -iE '^(https_proxy|ssl_cert_file)=' | sed 's/^/Environment=/' >> /run/systemd/system/datamine-specimens.service.d/test.conf; systemctl daemon-reload"
  check "newer specimens become a new edition" "systemctl start datamine-specimens && curl -fsS http://127.0.0.1:5200/healthz | grep -qF -- -specimens && ! ls -A /srv/datamine/editions | grep '^[.]'"
  check "and the same files are not used twice" "systemctl start datamine-specimens && journalctl -u datamine-specimens | grep 'is up to date'"

  echo "== specimens that changed since the edition was made"
  # A MycoMap.org that lists one new specimen to whoever has the key.
  run "cat > /test/changes.py <<'PY'
import http.server, json
class MycoMap(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        known, first = self.headers.get('X-DataMine-Key') == 'k' * 40, 'after=5&' in self.path
        x = {'id': 99999999, 'removed': False, 'changed_at': '2099-01-01T00:00:00Z', 'name': 'Testus novus', 'genus': 'Testus', 'family': None, 'order': None, 'flags': [], 'genbank_accession': None,
             'observation': 'inat:1', 'record_number': None, 'validation': 'verified', 'on_validated_record': True, 'in_reference_set': True, 'in_blast_db': True, 'scientific_name': 'Testus novus', 'state': 'Ohio',
             'country': 'US', 'latitude': 40.0, 'longitude': -83.0, 'coordinates_obscured': False, 'observed_on': '2026-01-01', 'fungarium_specimen': False, 'bases': open('/test/bases').read().strip()}
        self.send_response(200 if known else 401); self.end_headers()
        if '/api/runs/changes' in self.path:
            well = {'plate': 1, 'well': 'A01', 'number': 1, 'kind': 'specimen', 'observation': 'inat:1', 'sequences': [int(open('/test/mm').read())]}
            run = {'id': 9, 'name': 'Run999', 'removed': False, 'version': 1, 'changed_at': '2020-01-01T00:00:00Z', 'reads_status': 'none', 'wells': [well]}
            return self.wfile.write(json.dumps({'runs': [run] if 'after=0' in self.path else [], 'next': '1', 'more': False}).encode())
        self.wfile.write(json.dumps({'changes': [x] if first else [], 'next': '6', 'more': False}).encode())
    def log_message(self, *a): pass
http.server.HTTPServer(('127.0.0.1', 5298), MycoMap).serve_forever()
PY
/srv/datamine/python/bin/python -c \"import duckdb; print(duckdb.sql(\\\"select sequence from '/srv/datamine/editions/$name/vouchers/voucher_sequences.parquet' where region = 'full ITS' limit 1\\\").fetchall()[0][0])\" > /test/bases
/srv/datamine/python/bin/python -c \"import duckdb; print(duckdb.sql(\\\"select substr(mm_id, 3) from '/srv/datamine/editions/$name/vouchers/voucher_sequences.parquet' where mm_id like 'MM%' limit 1\\\").fetchall()[0][0])\" > /test/mm
systemctl stop datamine-changes.timer datamine-runs.timer datamine-reads.timer; systemd-run --unit=test-changes python3 /test/changes.py; sleep 1
mkdir -p /run/systemd/system/datamine-changes.service.d; printf '[Service]\nEnvironment=DATAMINE_MYCOMAP=http://127.0.0.1:5298\n' > /run/systemd/system/datamine-changes.service.d/test.conf
mkdir -p /run/systemd/system/datamine-runs.service.d; cp /run/systemd/system/datamine-changes.service.d/test.conf /run/systemd/system/datamine-runs.service.d/; systemctl daemon-reload"
  check "without a key nothing is asked" 'systemctl start datamine-changes && [ ! -e /srv/datamine/changes/state.sqlite ]'
  run "sed -i 's/^DATAMINE_MYCOBLAST_KEY=.*/DATAMINE_MYCOBLAST_KEY=wrong/' /etc/datamine/datamine.env"
  check "a key that MycoMap.org refuses is in the login banner" '! systemctl start datamine-changes; sleep 1; /usr/local/lib/datamine/alert.sh --summary | grep "datamine-changes failing"'
  run "sed -i 's/^DATAMINE_MYCOBLAST_KEY=.*/DATAMINE_MYCOBLAST_KEY=$(printf 'k%.0s' $(seq 40))/' /etc/datamine/datamine.env"
  check "a new specimen is on the site without a restart" 'pid=$(systemctl show -p MainPID --value datamine); systemctl start datamine-changes && sleep 12 && curl -fsS http://127.0.0.1:5200/healthz | grep -q "specimens_read\":\"20" && runuser -u datamine -- grep -qa "Testus novus" /srv/datamine/changes/current/news.sqlite && [ "$(systemctl show -p MainPID --value datamine)" = "$pid" ] && ! /usr/local/lib/datamine/alert.sh --summary | grep changes'
  run "sed -i 's/^DATAMINE_REPORTS_KEY=.*/DATAMINE_REPORTS_KEY=$(printf reports | sha256sum | cut -c1-64)/' /etc/datamine/datamine.env; systemctl restart datamine; sleep 5"
  check "a sequencing run gets its report, which only its key opens" 'systemctl start datamine-runs && curl -fsS -H "Authorization: Bearer reports" "http://127.0.0.1:5200/api/v1/runs/reports?after=0" | grep -qF Run999 && ! curl -fsS "http://127.0.0.1:5200/api/v1/runs/reports?after=0"'
  check "there are no reads to clean, and that is no failure" 'echo DATAMINE_READ_RUNS=all >> /etc/datamine/datamine.env; touch /srv/datamine/references/u.tsv.gz && systemctl start datamine-reads && [ ! -e /srv/datamine/reports/wells ]; rm /srv/datamine/references/u.tsv.gz; ! /usr/local/lib/datamine/alert.sh --summary | grep -E "runs|reads"'
  check "the key is in no log and no file of that account" '! journalctl | grep -qF kkkkkkkkkkkkkkkkkkkk && ! grep -rqF kkkkkkkkkkkkkkkkkkkk /srv/datamine/changes /srv/datamine/reports'
  check "going back is one command" "$tools/edition.sh use $name && curl -fsS http://127.0.0.1:5200/healthz | grep -qF '$name'"
fi

echo "== papers in MycoMap Library"
run "cat > /test/library.py <<'PY'
import http.server, json
class Library(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        ids = json.loads(self.rfile.read(int(self.headers['Content-Length'])))['ids']
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({'works': {doi: n + 1 for n, doi in enumerate(ids)}}).encode())
http.server.HTTPServer(('127.0.0.1', 5299), Library).serve_forever()
PY
systemd-run --unit=test-library python3 /test/library.py; sleep 1
mkdir -p /run/systemd/system/datamine-library.service.d
(echo '[Service]'; echo ExecStart=; sed -n 's|^ExecStart=.*|& http://127.0.0.1:5299|p' /etc/systemd/system/datamine-library.service) > /run/systemd/system/datamine-library.service.d/test.conf; systemctl daemon-reload"
check "the answers are saved where the site reads them" 'systemctl start datamine-library && runuser -u datamine -- grep -q "\"10\." /srv/datamine/library/works.json && systemctl show -p Environment datamine | grep -qF DATAMINE_LIBRARY=/srv/datamine/library/works.json'
check "Library can read which studies are behind its papers, without signing in" 'curl -fsS http://127.0.0.1:5200/data/library-studies.json | grep -q "\"works\""'
check "without Library the answers stay, and the login banner says so" 'before="$(sha256sum /srv/datamine/library/works.json)"; systemctl stop test-library; ! systemctl start datamine-library; sleep 1; /usr/local/lib/datamine/alert.sh --summary | grep "datamine-library failing" && [ "$(sha256sum /srv/datamine/library/works.json)" = "$before" ]'

echo "== nginx"
web="curl -sk --noproxy '*' --resolve datamine.mycomap.org:443:127.0.0.1 --resolve datamine.mycomap.org:80:127.0.0.1"
check "plain http is sent to https" "$web -o /dev/null -w '%{http_code} %{redirect_url}' http://datamine.mycomap.org/places | grep -qx '301 https://datamine.mycomap.org/places'"
check "a visitor who has not signed in gets the sign-in page" "$web -o /dev/null -w '%{redirect_url}' https://datamine.mycomap.org/ | grep -q /signin && $web https://datamine.mycomap.org/signin | grep -qi 'sign in'"
check "signing in leads to MycoMap.org" "$web -o /dev/null -w '%{redirect_url}' https://datamine.mycomap.org/auth/dev-bridge/start | grep -q '^https://mycomap.org/auth/dev-bridge/authorize'"
check "the data stays closed" "$web -o /dev/null -w '%{http_code}' https://datamine.mycomap.org/api/v1/studies | grep -qx 401"
check "a request over 1 MB is refused" "head -c 1200000 /dev/zero | $web -o /dev/null -w '%{http_code}' --data-binary @- https://datamine.mycomap.org/api/v1/search | grep -qx 413"
check "a crawler gets a few pages, then is told to wait" "for i in \$(seq 9); do $web -A 'Mozilla/5.0 (compatible; GPTBot/1.2)' -o /dev/null -w '%{http_code} ' https://datamine.mycomap.org/robots.txt; done | grep -q '200 200 .*429'"
check "a rush from one visitor is slowed, then refused" "seq 300 | xargs -P 100 -I{} $web -o /dev/null -w '%{http_code}\n' https://datamine.mycomap.org/robots.txt | sort | uniq -c | tee /test/rush; grep -q 200 /test/rush && grep -q 429 /test/rush"

echo "== uptime"
check "the uptime check passes" 'systemctl start datamine-uptime'
run 'systemctl stop datamine; mkdir -p /run/systemd/system/datamine-uptime.service.d; printf "[Service]\nEnvironment=DATAMINE_UPTIME_TRIES=1\n" > /run/systemd/system/datamine-uptime.service.d/test.conf; systemctl daemon-reload'
check "a site that is down is in the login banner, until it is back" '! systemctl start datamine-uptime; sleep 1; /usr/local/lib/datamine/alert.sh --summary | grep uptime && systemctl start datamine && sleep 3 && systemctl start datamine-uptime && ! /usr/local/lib/datamine/alert.sh --summary | grep uptime'

echo
if [ "$failures" = 0 ]; then echo "all checks passed"; else echo "$failures checks failed"; fi
exit "$failures"
