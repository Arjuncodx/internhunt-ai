#!/usr/bin/env bash
# One-time setup of the InternSearch cloud server (Ubuntu 22.04/24.04, e.g. Google Cloud e2-micro).
# Run as:  sudo bash setup_server.sh <public-ip>
# Installs Python + Caddy (automatic HTTPS), creates the 'internsearch' service user, a systemd service that
# keeps the app running 24/7 (restarts on crash and after reboot), and a 1 GB swap file for the small VM.
set -euo pipefail
IP="${1:?usage: sudo bash setup_server.sh <public-ip>}"
HOST="${IP//./-}.sslip.io"          # free hostname that points at the IP, so HTTPS works without buying a domain
APP=/opt/internsearch

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 python3-venv python3-pip caddy rsync

if ! swapon --show | grep -q /swapfile; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

id internsearch >/dev/null 2>&1 || useradd --system --create-home --home-dir "$APP" --shell /usr/sbin/nologin internsearch
mkdir -p "$APP"
chown -R internsearch:internsearch "$APP"
chmod 750 "$APP"
timedatectl set-timezone Asia/Kolkata || true

cat > /etc/systemd/system/internsearch.service <<UNIT
[Unit]
Description=InternSearch (hourly job search, website on 127.0.0.1:8000)
After=network-online.target
Wants=network-online.target

[Service]
User=internsearch
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python -m hunter web
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/caddy/Caddyfile <<CADDY
$HOST {
    encode gzip
    reverse_proxy 127.0.0.1:8000
    header {
        Strict-Transport-Security "max-age=31536000"
        X-Content-Type-Options nosniff
        X-Frame-Options DENY
        Referrer-Policy no-referrer
    }
}
CADDY

systemctl daemon-reload
systemctl enable internsearch >/dev/null
systemctl restart caddy
echo "SERVER READY: https://$HOST"
