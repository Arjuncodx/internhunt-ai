#!/usr/bin/env bash
# Upload InternSearch to the cloud server and restart it. Run from the project folder (Git Bash):
#   bash deploy/push.sh <public-ip> [--with-data]
# Code + built website always. Your private files (.env, resume, saved answers) always, straight over SSH
# (never through GitHub). --with-data also copies data/ and vault/ (job history, applications) the first time.
set -euo pipefail
IP="${1:?usage: bash deploy/push.sh <public-ip> [--with-data]}"
KEY="$HOME/.ssh/internsearch_cloud"
USER_AT="${SSH_USER:-arjun}@$IP"
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"
APP=/opt/internsearch
cd "$(dirname "$0")/.."

[ -f web/dist/index.html ] || (cd web && npm install --no-audit --no-fund && npm run build)
STAGE=$(mktemp -d)
tar --exclude=web/node_modules --exclude=.git --exclude='__pycache__' --exclude=data --exclude=vault --exclude=out \
    --exclude=.claude -cf "$STAGE/app.tar" hunter web/dist profile config.yaml companies.yaml startups.txt requirements.txt \
    $( [ -f .env ] && echo .env ) $( [ "${2:-}" = "--with-data" ] && for d in data vault out; do [ -d $d ] && echo $d; done )
scp -i "$KEY" -o StrictHostKeyChecking=accept-new -q "$STAGE/app.tar" "$USER_AT:/tmp/internsearch_app.tar"
rm -rf "$STAGE"

$SSH "$USER_AT" "sudo bash -s" <<REMOTE
set -e
tar -xf /tmp/internsearch_app.tar -C $APP && rm /tmp/internsearch_app.tar
chown -R internsearch:internsearch $APP
chmod 600 $APP/.env 2>/dev/null || true
[ -d $APP/.venv ] || sudo -u internsearch python3 -m venv $APP/.venv
sudo -u internsearch $APP/.venv/bin/pip install -q --upgrade pip
sudo -u internsearch $APP/.venv/bin/pip install -q -r $APP/requirements.txt
systemctl restart internsearch
sleep 4
systemctl is-active internsearch
REMOTE
echo "Deployed. Open https://${IP//./-}.sslip.io"
