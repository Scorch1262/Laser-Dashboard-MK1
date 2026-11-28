#!/usr/bin/env bash
# Laser-Dashboard-MK1 entfernen (Autostart). Programmordner und data/ bleiben erhalten.
# Aufruf: sudo bash uninstall.sh
set -euo pipefail
systemctl disable --now laser-dashboard 2>/dev/null || true
rm -f /etc/systemd/system/laser-dashboard.service
systemctl daemon-reload
echo "Dienst entfernt. Der Ordner $(cd "$(dirname "$0")" && pwd) kann jetzt gelöscht werden."
