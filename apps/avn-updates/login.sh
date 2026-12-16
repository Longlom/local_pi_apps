#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Do not run as root; run as the desktop user." >&2
  exit 1
fi

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

export WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000

if [[ ! -f "$APP_DIR/config.env" ]]; then
  cp "$APP_DIR/config.env.example" "$APP_DIR/config.env"
fi
set -a
# shellcheck disable=SC1091
source "$APP_DIR/config.env"
set +a

exec "$APP_DIR/.venv/bin/python" login.py
