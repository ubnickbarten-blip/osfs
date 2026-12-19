#!/usr/bin/env bash
# =============================================================================================
#  Script  : setup-linux.sh
#  Author  : OSFS contributors
#  Purpose : Install / update OSFS on an Ubuntu server (e.g. Oracle Cloud Always Free) as a
#            systemd service, reachable privately via Tailscale (no public port needed).
#  Usage   : sudo bash setup-linux.sh [TAILSCALE_AUTH_KEY]
#            Run from the folder that contains app.py, serve.py, requirements.txt, config.env, static/
#            (deploy-oracle.ps1 does all of this for you from Windows).
#  Re-run  : safe to run again for updates; the auth key is only needed the first time.
# =============================================================================================
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP=/opt/osfs
SVC=osfs
TS_KEY="${1:-}"
export DEBIAN_FRONTEND=noninteractive

log() { echo -e "\n==> $*"; }

[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
for f in app.py serve.py requirements.txt config.env static/index.html; do
  [[ -e "$SRC/$f" ]] || { echo "Missing $SRC/$f"; exit 1; }
done

log "Installing packages"
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates >/dev/null

# small VMs (1 GB, e.g. VM.Standard.E2.1.Micro): add 2 GB swap so a full scan can't run out of memory
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if (( MEM_MB < 2000 )) && ! swapon --show | grep -q /swapfile; then
  log "Low memory (${MEM_MB} MB): creating 2 GB swap file"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "Creating service user and copying files to $APP"
id "$SVC" &>/dev/null || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin "$SVC"
mkdir -p "$APP/data" "$APP/static"
cp -f "$SRC/app.py" "$SRC/serve.py" "$SRC/requirements.txt" "$SRC/config.env" "$APP/"
cp -rf "$SRC/static/." "$APP/static/"
sed -i 's/\r$//' "$APP/config.env"          # Windows line endings -> Linux
chown -R "$SVC:$SVC" "$APP"

log "Python virtual environment + requirements"
[[ -x "$APP/.venv/bin/python" ]] || sudo -H -u "$SVC" python3 -m venv "$APP/.venv"
sudo -H -u "$SVC" "$APP/.venv/bin/pip" install --quiet --upgrade pip
sudo -H -u "$SVC" "$APP/.venv/bin/pip" install --quiet -r "$APP/requirements.txt"

log "systemd service"
cat > /etc/systemd/system/$SVC.service <<EOF
[Unit]
Description=OSFS - OSRS GE Flip Scanner
After=network-online.target
Wants=network-online.target

[Service]
User=$SVC
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python $APP/serve.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1
Environment=LOG_LEVEL=warning

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable "$SVC" >/dev/null 2>&1
systemctl restart "$SVC"

log "Tailscale"
if ! command -v tailscale >/dev/null; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
if [[ -n "$TS_KEY" ]]; then
  tailscale up --authkey "$TS_KEY" --hostname osfs
elif ! tailscale status >/dev/null 2>&1; then
  echo "Tailscale is installed but not logged in. Re-run with a Tailscale auth key:"
  echo "  sudo bash setup-linux.sh tskey-auth-XXXX"
fi

# Oracle's Ubuntu images block all inbound traffic except SSH in iptables: allow the Tailscale interface only
log "Firewall: allow traffic from Tailscale (tailscale0) only"
if command -v iptables >/dev/null; then
  iptables -C INPUT -i tailscale0 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i tailscale0 -j ACCEPT
  if command -v netfilter-persistent >/dev/null; then netfilter-persistent save >/dev/null 2>&1 || true; fi
fi

PORT=$(grep -E '^\s*PORT\s*=' "$APP/config.env" | head -1 | cut -d= -f2 | tr -d ' \r' || true)
PORT=${PORT:-8080}
sleep 3
log "Status"
systemctl --no-pager --lines=5 status "$SVC" || true
if curl -fs "http://127.0.0.1:$PORT/api/status" >/dev/null; then echo "OSFS is running on port $PORT"; else echo "OSFS not answering yet - check: journalctl -u $SVC -n 50"; fi
TSIP=$(tailscale ip -4 2>/dev/null | head -1 || true)
echo
echo "Open on your phone/PC (Tailscale on): http://osfs:$PORT   or   http://${TSIP:-<tailscale-ip>}:$PORT"
