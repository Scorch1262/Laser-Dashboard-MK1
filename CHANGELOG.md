# Änderungen

## v1.0.0 – 2026-11-28
- Erste Version
- Weboberfläche im Netzwerk (Port 8095) im Dashboard-Design
- BirdView-Kamera live, perspektivisch entzerrt und maßstabsgetreu (Kalibrierung mit 4 gelaserten Marken)
- Texte, Bilder (PNG/JPG/BMP/GIF/WEBP/TIFF, SVG optional), Rechtecke und Kreise auf dem Kamerabild positionieren, skalieren, drehen
- Gravur (Schwellwert, Dithering, Graustufen) und Schnitt (Konturerkennung), Vorschau exakt wie gelasert
- 39 Materialprofile für 5-W-Diodenlaser, eigene Profile anlegen/kopieren/exportieren/importieren
- Material-Testraster (Leistung × Geschwindigkeit)
- GRBL-Steuerung: Verbinden, Status, Verfahren, Referenzfahrt, Nullpunkt, Rahmen, Start/Pause/Weiter/Stopp, Konsole
- Zeitschätzung, G-Code speichern/laden, Projekte speichern
- Installer mit Autostart (systemd) für Raspberry Pi OS, GRBL-Simulator zum Testen
