#!/usr/bin/env bash
# Laser-Dashboard-MK1 – Installation auf einem frischen Raspberry Pi OS (Bookworm/Trixie)
# Aufruf im entpackten Ordner:  sudo bash install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE=laser-dashboard
RUN_USER="${SUDO_USER:-}"
VERSION="$(cat "$APP_DIR/VERSION" 2>/dev/null || echo '?')"

c_amber='\033[1;33m'; c_teal='\033[1;36m'; c_red='\033[1;31m'; c_off='\033[0m'
say()  { echo -e "${c_teal}==>${c_off} $*"; }
warn() { echo -e "${c_amber}!! ${c_off} $*"; }

if [[ $EUID -ne 0 ]]; then
  echo -e "${c_red}Bitte mit sudo starten:${c_off} sudo bash install.sh"; exit 1
fi
if [[ -z "$RUN_USER" || "$RUN_USER" == "root" ]]; then
  RUN_USER="$(stat -c '%U' "$APP_DIR")"
fi
[[ "$RUN_USER" == "root" ]] && warn "Dienst läuft als root (Ordner gehört root)."

echo -e "${c_amber}Laser-Dashboard-MK1 v${VERSION}${c_off} – Installation nach ${APP_DIR} (Benutzer: ${RUN_USER})"

say "Paketlisten aktualisieren …"
apt-get update -qq

say "Pakete installieren (Python, Flask, OpenCV, Seriell, Schriften) …"
PKGS=(python3 python3-flask python3-serial python3-opencv python3-numpy python3-pil v4l-utils fonts-dejavu-core)
apt-get install -y --no-install-recommends "${PKGS[@]}"
# optionale Pakete einzeln (Namen unterscheiden sich je nach Version)
for p in fonts-liberation2 fonts-liberation fonts-freefont-ttf python3-cairosvg; do
  apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1 && echo "   + $p" || true
done

# brltty (Braillezeilen-Dienst) belegt CH340/CH341-USB-Seriell-Adapter vieler Gravierer
if dpkg -s brltty >/dev/null 2>&1; then
  warn "brltty gefunden – wird entfernt, da es USB-Seriell-Adapter (CH340) blockiert."
  apt-get remove -y brltty >/dev/null || true
fi
if systemctl is-active --quiet ModemManager 2>/dev/null; then
  warn "ModemManager läuft – wird deaktiviert, da er serielle Geräte beim Einstecken abfragt."
  systemctl disable --now ModemManager >/dev/null 2>&1 || true
fi

say "USB-Energiesparmodus abschalten (verhindert Aussetzer von Laser-Steuerung und Kamera) …"
REBOOT_HINT=0
echo -1 > /sys/module/usbcore/parameters/autosuspend 2>/dev/null || true
CMDLINE=/boot/firmware/cmdline.txt; [[ -f "$CMDLINE" ]] || CMDLINE=/boot/cmdline.txt
if [[ -f "$CMDLINE" ]] && ! grep -q "usbcore.autosuspend=-1" "$CMDLINE"; then
  cp "$CMDLINE" "${CMDLINE}.vor-laser-dashboard"
  sed -i '1 s/$/ usbcore.autosuspend=-1/' "$CMDLINE"
  REBOOT_HINT=1
fi

say "Benutzer ${RUN_USER} in die Gruppen dialout (Seriell) und video (Kamera) aufnehmen …"
usermod -aG dialout,video "$RUN_USER" || true

say "Datenordner anlegen …"
mkdir -p "$APP_DIR/data/uploads" "$APP_DIR/data/projekte" "$APP_DIR/fonts"
chown -R "$RUN_USER":"$RUN_USER" "$APP_DIR"
chmod +x "$APP_DIR/run.py" "$APP_DIR/update.sh" "$APP_DIR/uninstall.sh" 2>/dev/null || true

say "Python-Module prüfen …"
sudo -u "$RUN_USER" python3 -c "import flask, serial, cv2, numpy, PIL; print('   Flask', flask.__version__ if hasattr(flask,'__version__') else '', '| OpenCV', cv2.__version__, '| Pillow', PIL.__version__)" 2>/dev/null \
  || { echo -e "${c_red}Python-Module fehlen – Installation abgebrochen.${c_off}"; exit 1; }

say "Autostart (systemd-Dienst ${SERVICE}) einrichten …"
cat > /etc/systemd/system/${SERVICE}.service <<EOF
[Unit]
Description=Laser-Dashboard-MK1 (Lasergravierer mit BirdView-Kamera)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
SupplementaryGroups=dialout video
WorkingDirectory=${APP_DIR}
ExecStart=/usr/bin/python3 ${APP_DIR}/run.py
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable ${SERVICE} >/dev/null
systemctl restart ${SERVICE}
sleep 3

PORT="$(python3 -c "import json;print(json.load(open('$APP_DIR/data/config.json'))['web']['port'])" 2>/dev/null || echo 8095)"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
if systemctl is-active --quiet ${SERVICE}; then
  echo -e "${c_teal}Fertig!${c_off} Laser-Dashboard läuft:  ${c_amber}http://${IP:-<IP-des-Pi>}:${PORT}${c_off}"
else
  echo -e "${c_red}Dienst läuft nicht.${c_off} Fehler anzeigen mit: journalctl -u ${SERVICE} -n 50"
fi
echo "Status:    systemctl status ${SERVICE}"
echo "Protokoll: journalctl -u ${SERVICE} -f"
if command -v vcgencmd >/dev/null 2>&1; then
  T="$(vcgencmd get_throttled 2>/dev/null | cut -d= -f2)"
  if [[ -n "$T" && "$T" != "0x0" ]]; then
    warn "Der Pi meldet Unterspannung/Drosselung ($T) – Ursache Nr. 1 für USB-Abbrüche. Original-Netzteil verwenden!"
  fi
fi
[[ "$REBOOT_HINT" == "1" ]] && warn "Bitte den Pi einmal neu starten (sudo reboot), damit die USB-Einstellung dauerhaft gilt."
echo "Gefundene Kameras:";  ls /dev/v4l/by-id/ 2>/dev/null | sed 's/^/   /' || echo "   keine"
echo "Gefundene Steuerungen:"; ls /dev/serial/by-id/ 2>/dev/null | sed 's/^/   /' || echo "   keine"
