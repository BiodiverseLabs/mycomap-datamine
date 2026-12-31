#!/bin/bash
# One-time setup of the DataMine server: Ubuntu 24.04 on an 8 GB Lightsail box.
#
#   sudo bash site/deploy/setup-box.sh [--claude-key='<public key>']
#
# Run from a checkout of this repository on the box. It is safe to run again: settings are kept. It sets up:
#   - 4 GB of swap, nginx, the Rust compiler and Python with DuckDB;
#   - four accounts that cannot sign in: datamine runs the site and can only read the data, datamine-data makes the refreshed
#     editions and cannot read the site's settings, datamine-changes asks MycoMap.org which specimens changed and what is in its sequencing runs, and is
#     given one key for it, datamine-build compiles the program and can read neither;
#   - /etc/datamine/datamine.env, with a session secret made here, readable only by root and datamine;
#   - nginx's site, the systemd units and the scripts they run;
#   - checks: a failed refresh or request to Library, or a site that stops answering, is in the journal and in the login banner (alert.sh);
#   - a daily copy of saved searches, keys and feedback, kept two weeks on this disk (backup.py), and sent to private storage once that is set up (offsite.py);
#   - optionally, a login for Claude that can read the logs and nothing else.
# It does not start the site. README.md has the next steps.
set -euo pipefail

CLAUDE_KEY=""
for arg in "$@"; do
  case "$arg" in
    --claude-key=*) CLAUDE_KEY="${arg#*=}" ;;
    *) echo "unknown argument: $arg" >&2; exit 64 ;;
  esac
done
if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo." >&2; exit 1; fi
here="$(cd "$(dirname "$0")" && pwd)"

echo "== swap"
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
  fallocate -l 4G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
echo 'vm.swappiness=10' > /etc/sysctl.d/90-datamine-swap.conf
sysctl -q -p /etc/sysctl.d/90-datamine-swap.conf

echo "== packages"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx curl git build-essential rustc-1.97 cargo-1.97 python3-venv \
  unattended-upgrades >/dev/null

echo "== accounts and directories"
for account in datamine datamine-data datamine-changes datamine-build; do
  id "$account" >/dev/null 2>&1 || useradd --system --create-home --home-dir "/var/lib/$account" --shell /usr/sbin/nologin "$account"
done
install -d -m 755 /srv/datamine /srv/datamine/releases /usr/local/lib/datamine
install -d -o datamine-data -g datamine-data -m 755 /srv/datamine/editions /srv/datamine/library
install -d -o datamine-changes -g datamine-changes -m 755 /srv/datamine/changes
install -d -o datamine-changes -g datamine-changes -m 755 /srv/datamine/reports
install -d -m 755 /srv/datamine/references
install -d -o datamine-data -g datamine -m 750 /srv/datamine/naming
install -d -o datamine-build -g datamine-build -m 755 /srv/datamine/source
install -d -m 755 /var/lib/datamine /var/lib/datamine/health
install -d -o root -g datamine -m 750 /etc/datamine

if [ ! -f /etc/datamine/datamine.env ]; then
  install -o root -g datamine -m 640 /dev/null /etc/datamine/datamine.env
  sed "s|^DATAMINE_SESSION_SECRET=.*|DATAMINE_SESSION_SECRET=$(openssl rand -hex 32)|" "$here/datamine.env.example" > /etc/datamine/datamine.env
fi

echo "== Python for the refreshes"
[ -x /srv/datamine/python/bin/python ] || python3 -m venv /srv/datamine/python
/srv/datamine/python/bin/pip install -q -r "$here/../edition/requirements.txt"

# Cleaning reads needs more than the site does, so it has its own.
[ -x /srv/datamine/python-reads/bin/python ] || python3 -m venv /srv/datamine/python-reads
/srv/datamine/python-reads/bin/pip install -q -r "$here/../../uploads/requirements.txt"

echo "== nginx"
install -m 644 "$here/nginx/cloudflare-real-ip.conf" /etc/nginx/snippets/cloudflare-real-ip.conf
install -m 644 "$here/nginx/datamine-proxy.conf" /etc/nginx/snippets/datamine-proxy.conf
install -m 644 "$here/nginx/datamine.conf" /etc/nginx/sites-available/datamine
ln -sf /etc/nginx/sites-available/datamine /etc/nginx/sites-enabled/datamine
rm -f /etc/nginx/sites-enabled/default
install -d -m 700 /etc/ssl/datamine

echo "== scripts, units and checks"
for script in lib.sh deploy.sh edition.sh refresh.sh alert.sh uptime.sh backup.py offsite.py originals.py; do
  install -m 755 "$here/$script" "/usr/local/lib/datamine/$script"
done
for unit in datamine.service datamine-refresh.service datamine-refresh.timer datamine-specimens.service datamine-specimens.timer datamine-genbank.service datamine-genbank.timer datamine-naming.service datamine-naming.timer datamine-changes.service datamine-changes.timer datamine-runs.service datamine-runs.timer datamine-reads.service datamine-reads.timer datamine-library.service datamine-library.timer \
  datamine-uptime.service datamine-uptime.timer datamine-backup.service datamine-backup.timer datamine-offsite.service datamine-offsite.timer datamine-originals.service datamine-originals.timer datamine-alert@.service; do
  install -m 644 "$here/systemd/$unit" "/etc/systemd/system/$unit"
done
printf '#!/bin/sh\nexec /usr/local/lib/datamine/alert.sh --summary\n' > /etc/update-motd.d/90-datamine-health
chmod 755 /etc/update-motd.d/90-datamine-health
systemctl daemon-reload
systemctl enable datamine.service >/dev/null
systemctl enable --now datamine-refresh.timer datamine-specimens.timer datamine-genbank.timer datamine-naming.timer datamine-changes.timer datamine-runs.timer datamine-reads.timer datamine-library.timer datamine-uptime.timer datamine-backup.timer datamine-offsite.timer datamine-originals.timer >/dev/null

if [ -n "$CLAUDE_KEY" ]; then
  echo "== login for Claude, logs only"
  id claude >/dev/null 2>&1 || useradd --create-home --shell /bin/bash claude
  usermod -G systemd-journal,adm claude
  install -d -o claude -g claude -m 700 /home/claude/.ssh
  printf 'no-port-forwarding,no-agent-forwarding,no-X11-forwarding %s\n' "$CLAUDE_KEY" > /home/claude/.ssh/authorized_keys
  chown claude:claude /home/claude/.ssh/authorized_keys
  chmod 600 /home/claude/.ssh/authorized_keys
fi

echo
echo "Done. Next (README.md): the certificate, the sign-in key, then deploy.sh and edition.sh."
