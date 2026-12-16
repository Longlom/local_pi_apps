#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVICE_USER="${SUDO_USER:-$(id -un)}"
UNITS=(avn-updates-web.service avn-updates-collect.service avn-updates-collect.timer)

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Re-run with sudo: sudo $0" >&2
  exit 1
fi

chmod +x "$APP_DIR/run-web.sh" "$APP_DIR/run-collect.sh" "$APP_DIR/login.sh"

if command -v apt-get >/dev/null 2>&1; then
  apt-get update -y
  DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv
fi

if [[ ! -f "$APP_DIR/config.env" ]]; then
  cp "$APP_DIR/config.env.example" "$APP_DIR/config.env"
fi

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

mkdir -p "$APP_DIR/data"
chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR"

for unit in "${UNITS[@]}"; do
  awk -v user="$SERVICE_USER" -v app="$APP_DIR" '
    { gsub(/@APP_DIR@/, app) }
    /^\[Service\]$/ { print; print "User=" user; print "Group=" user; next }
    { print }
  ' "$APP_DIR/$unit" > "/etc/systemd/system/$unit"
done

systemctl daemon-reload
systemctl enable --now avn-updates-web.service avn-updates-collect.timer
systemctl restart avn-updates-web.service

echo
echo "avn-updates web is running on port ${PORT:-8091}."
echo "Collector runs hourly via avn-updates-collect.timer."
echo "First time: run ./login.sh on the Pi desktop and log in to VK."
echo "Logs: journalctl -u avn-updates-web -f ; journalctl -u avn-updates-collect"
