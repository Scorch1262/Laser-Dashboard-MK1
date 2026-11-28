#!/usr/bin/env bash
# Laser-Dashboard-MK1 aktualisieren (bei Installation per git clone)
# Aufruf: sudo bash update.sh
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -d .git ]]; then
  OWNER="$(stat -c '%U' "$APP_DIR")"
  sudo -u "$OWNER" git pull --ff-only
else
  echo "Kein git-Repository – neue ZIP einfach über diesen Ordner entpacken (data/ bleibt erhalten)."
fi
systemctl restart laser-dashboard
echo "Aktualisiert auf v$(cat VERSION) und neu gestartet."
