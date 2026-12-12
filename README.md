# Laser-Dashboard-MK1

Weboberfläche für den **Carverall A1 Pro (5 W)** und andere GRBL-Lasergravierer mit **BirdView-Kamera**.
Läuft auf einem Raspberry Pi, an dem der Gravierer mit zwei USB-Kabeln (Steuerung + Kamera) hängt.
Bedienung komplett über den Browser – PC, Tablet oder iPhone im selben Netzwerk.

![Oberfläche](docs/screenshot.png)

**Version:** 1.4.1

## Funktionen

- **Live-Kamerabild als Arbeitsfläche** – perspektivisch entzerrt und maßstabsgetreu (mm), nach einmaliger Kalibrierung
- **Texte, Bilder und Formen** direkt auf dem Kamerabild positionieren, skalieren und drehen (Maus oder Touch)
- **QR-Codes** automatisch aus Text, Link oder WLAN-Zugang erzeugen – mit Fehlerkorrektur, Ruhezone, Invertieren und Größenwarnung
- **Vorschau exakt wie gelasert** – der Server rendert jedes Element genau so, wie es später graviert wird
- **Gravur** (Schwellwert, Dithering für Fotos, Graustufen) und **Schnitt** (automatische Konturerkennung)
- **54 fertige Materialprofile** für 5-W-Diodenlaser: **PLA aus dem 3D-Drucker in allen gängigen Farben**, Holz, Sperrholz, MDF, Papier, Karton, Leder, Filz, Kork, Schiefer, Fliese, Glas, eloxiertes Alu, Edelstahl mit Markierspray, schwarzes Acryl, Lebensmittel …
- **Eigene Profile** anlegen, Vorlagen kopieren und anpassen, exportieren/importieren
- **Materialtest** in der Kalibrierung: Testmuster mit zwei frei wählbaren Einstellungen, Auswertung im Kamerabild, bestes Feld direkt als Profil speichern
- Jedes Element kann ein eigenes Profil oder eigene Werte haben (z. B. Text gravieren, Umriss ausschneiden)
- **Maschinensteuerung:** Verbinden, Status, Verfahren, Referenzfahrt, Nullpunkt, „Kopf hierhin“ per Klick, Rahmen abfahren
- **Aufträge:** Zeitschätzung, Start, Pause, Weiter, Not-Stopp, Fortschritt mit Restzeit, G-Code speichern/laden
- Projekte speichern und laden, Konsole für GRBL-Befehle
- Alle Einstellungen über die Webseite (Port, Anschluss, Arbeitsbereich, Kamera, Luftunterstützung …)
- Autostart per systemd, **automatisches Neuverbinden** von Laser und Kamera nach Aussetzern
- **Software-Update per Klick** direkt aus diesem GitHub-Repo, mit automatischer Sicherung und Wiederherstellung

## Installation auf dem Raspberry Pi

Voraussetzung: frisch installiertes **Raspberry Pi OS** (Bookworm oder neuer, Lite oder Desktop) mit Netzwerk.

1. ZIP auf den Pi kopieren (vom PC aus, `<benutzer>` und `<IP-des-Pi>` ersetzen):
   ```bash
   scp Laser-Dashboard-MK1-v1.4.1.zip <benutzer>@<IP-des-Pi>:~
   ```
2. Auf dem Pi anmelden und entpacken:
   ```bash
   ssh <benutzer>@<IP-des-Pi>
   unzip Laser-Dashboard-MK1-v1.4.1.zip
   cd Laser-Dashboard-MK1
   ```
3. Installieren:
   ```bash
   sudo bash install.sh
   ```
   Das Skript installiert alle Pakete, gibt dem Benutzer Zugriff auf USB-Seriell und Kamera, richtet den Autostart ein und zeigt am Ende die Adresse an.
4. Im Browser öffnen: **`http://<IP-des-Pi>:8095`**

Alternativ per Git: `git clone <repo-url> && cd Laser-Dashboard-MK1 && sudo bash install.sh`

### Als App auf dem iPad/iPhone

In Safari `http://<IP-des-Pi>:8095` öffnen → Teilen-Symbol → **Zum Home-Bildschirm**. Das Dashboard erscheint dann
mit eigenem Logo als App „Laser MK1“ und öffnet im Vollbild ohne Adressleiste.
War die Seite schon vorher auf dem Home-Bildschirm gespeichert, das alte Symbol löschen und neu hinzufügen –
iOS übernimmt das Logo nur beim Hinzufügen.

## Erste Schritte

1. **Einstellungen → Laser – Arbeitsbereich:** Breite/Höhe des Arbeitsbereichs eintragen.
   Tipp: Unter „GRBL-Einstellungen der Steuerung“ stehen bei `$130`/`$131` die Verfahrwege der Maschine.
2. **Verbinden** (rechts oben im Reiter Arbeitsfläche). Erscheint ein Hinweis „Laser-Modus ist aus“, auf **Aktivieren** klicken (`$32=1`).
3. **Lage des Nullpunkts prüfen:** Mit den Pfeiltasten verfahren. Fährt der Kopf bei ↑ nach hinten, ist „Vorne links“ richtig.
   Hat der Gravierer Endschalter, vor jedem Arbeiten **Referenzfahrt** ausführen.
4. **Kamera kalibrieren** (Reiter Kalibrierung):
   - Bild ggf. drehen/spiegeln, bis es der Draufsicht entspricht
   - Restholz oder Karton flach auflegen, Fokus einstellen → **Kalibriermarken lasern** (4 kleine Kreuze)
   - Material liegen lassen, **Bild aktualisieren** und die Kreuzmitten der Reihe nach anklicken (P1–P4)
   - **Kalibrierung speichern** → in der entzerrten Ansicht liegen die Kreuze jetzt an den richtigen mm-Positionen
5. **Lasern:** Werkstück einlegen, Text/Bild hinzufügen, auf dem Kamerabild platzieren, Profil wählen,
   **Rahmen** abfahren zur Kontrolle, dann **Lasern starten**.

> Die Kalibrierung bezieht sich auf den Nullpunkt der Maschine. Wird der Nullpunkt mit „Nullpunkt hier“ verschoben oder
> die Kamera bewegt, die Kalibrierung neu durchführen.

## Software-Update

Unter **Einstellungen → Software-Update** prüft das Programm, ob im GitHub-Repo eine neuere Version liegt
(Vergleich der Datei `VERSION`). Ist eine da, erscheint zusätzlich oben in der Kopfzeile der Hinweis **Update**.

1. **Nach Updates suchen** – zeigt die neue Versionsnummer und die Neuerungen aus `CHANGELOG.md`
2. **Update installieren** – sichert die laufende Version nach `data/backup/`, lädt das Repo, prüft es und startet neu
3. Bei Problemen: unter **Gesicherte Versionen** die vorherige Version **wiederherstellen**

- Einstellungen, eigene Profile, Projekte, Bilder (`data/`) und eigene Schriften (`fonts/`) bleiben immer erhalten.
- Wurde per `git clone` installiert, wird `git pull` verwendet, sonst das Repo als ZIP geladen.
- Während eines Laserauftrags ist kein Update möglich.
- Repo und Branch sind in den Einstellungen änderbar (Standard: `Scorch1262/Laser-Dashboard-MK1`, `main`).
- Ändert ein Update die `install.sh` (z. B. neue Pakete), weist die Seite darauf hin: dann einmal `sudo bash install.sh` ausführen.

**Neue Version veröffentlichen:** Nummer in `VERSION` erhöhen, Abschnitt in `CHANGELOG.md` ergänzen (`## v1.2.0 – Datum`), auf `main` pushen.

## QR-Codes

**Elemente hinzufügen → QR-Code** legt einen QR-Code auf die Arbeitsfläche. Text oder Link eingeben – der Code wird sofort
neu erzeugt. Im Modus **WLAN-Zugang** genügen Netzwerkname und Passwort; Gäste scannen den Code und sind verbunden.

- **Größe:** Unten im Eigenschaftenfeld steht die Modulgröße. Zum sicheren Scannen sollte ein Modul mindestens 0,5 mm groß sein,
  sonst erscheint eine Warnung. Längere Texte brauchen mehr Module, also einen größeren Code.
- **Fehlerkorrektur:** M ist ein guter Standard. Q oder H bleiben trotz Brandflecken, Maserung oder Kratzern lesbar, brauchen aber mehr Platz.
- **Invertieren:** Auf Material, das beim Lasern **hell** wird (Schiefer, eloxiertes Aluminium, lackiertes Metall, dunkles Acryl),
  muss der Code invertiert werden, sonst ist er nicht lesbar.
- **Ruhezone:** Der helle Rand um den Code (2–4 Module) gehört dazu – nichts anderes direkt daneben gravieren.
- Am besten mit **Schwellwert**-Profil gravieren (Standard bei QR-Codes) und vorher einmal den Materialtest machen,
  damit die dunklen Felder kräftig, aber nicht ausgefranst werden.

## Profile

Die mitgelieferten Profile sind **Richtwerte** für 5 W optische Leistung (455 nm) bei korrektem Fokus.
Holz, Leder usw. schwanken stark – deshalb:

1. **Kalibrierung → Materialtest** öffnen und das Material (Ausgangsprofil) wählen – die Testwerte werden passend vorgeschlagen
2. Festlegen, was durchprobiert wird: Spalten und Zeilen aus Leistung, Geschwindigkeit, Durchgänge oder Linien/mm
   (z. B. Gravur: Leistung × Geschwindigkeit, Schnitt: Durchgänge × Geschwindigkeit)
3. Reststück einlegen, Testmuster im Live-Bild platzieren (Klick ins Bild oder Muster ziehen), Größe an den **Ecken ziehen**,
   **Rahmen** prüfen, **Testmuster lasern** – das Live-Bild läuft währenddessen weiter
4. Unter **Ergebnis auswerten** das beste Feld im Kamerabild oder in der Tabelle anklicken → **Als eigenes Profil speichern**

Alle Tests bleiben im Verlauf (mit Notiz und „bestem Feld“) und lassen sich mit denselben Einstellungen wiederholen.

Eigene Profile liegen in `data/profile_eigene.json` und bleiben bei Updates erhalten.

### PLA aus dem 3D-Drucker

Wie gut sich PLA gravieren lässt, hängt vor allem von der **Farbe** ab: Der blaue Laser (455 nm) wird von dunklen
und warmen Farben aufgenommen und von hellen und blauen zurückgeworfen.

| Gut | Mittel | Schwierig |
|---|---|---|
| Schwarz, Dunkelgrau, Braun/Holz-PLA, Rot, Orange | Gelb, Grün, Grau/Silber, Silk, Nachleuchtend | Blau, Weiß, Natur/Transparent |

Tipps: PLA schmilzt früh – lieber schneller und schwächer anfangen. Für helle Teile entweder zweifarbig drucken
(dunkle Deckschicht, Profil „PLA zweifarbig“) oder die Oberfläche vorher mit Markierfarbe beschichten.
Die Werte sind Richtwerte, Filamente unterscheiden sich je nach Hersteller – der Materialtest hilft beim Feinjustieren.

**Nicht lasern:** PVC, Vinyl, Kunstleder, Polycarbonat, ABS-Folien und alles Chlorhaltige (giftige, ätzende Gase).
Klares Glas und transparentes Acryl lassen sich mit blauem Diodenlaser nicht direkt bearbeiten.

## Sicherheit

- Laser nie unbeaufsichtigt laufen lassen – Brandgefahr
- Schutzhaube geschlossen bzw. passende Laserschutzbrille tragen
- Für Absaugung/Lüftung sorgen
- **STOPP** hält den Vorschub sofort an und setzt die Steuerung zurück (Laser aus)

## Dateien und Ordner

```
Laser-Dashboard-MK1/
├── run.py                       Startpunkt
├── install.sh / update.sh / uninstall.sh
├── VERSION, CHANGELOG.md, LICENSE, requirements.txt
├── laser_dashboard/
│   ├── app.py                   Webserver und API
│   ├── grbl.py                  GRBL-Steuerung (Streaming, Status, Echtzeitbefehle)
│   ├── camera.py                BirdView-Kamera, Entzerrung
│   ├── render.py                Text/Bild/Form → Rasterbild, Vorschau, Konturen
│   ├── gcode.py                 G-Code (Gravur, Schnitt, Rahmen, Kalibriermarken)
│   ├── config.py                Einstellungen, Profile, Projekte
│   ├── updater.py               Software-Update aus dem GitHub-Repo
│   ├── jobs.py                  G-Code-Berechnung im eigenen Prozess
│   ├── materialtest.py          Testmuster und Verlauf der Materialtests
│   ├── qr.py                    QR-Code-Erzeugung (ISO/IEC 18004, ohne Zusatzpakete)
│   ├── sysinfo.py               Pi-Zustand (Unterspannung, Temperatur)
│   ├── profiles_builtin.json    Mitgelieferte Materialprofile
│   ├── templates/index.html
│   └── static/ (style.css, app.js, favicon.svg)
├── data/                        Einstellungen, eigene Profile, Uploads, Projekte (wird angelegt)
├── fonts/                       Eigene Schriftarten (.ttf/.otf) hier ablegen
├── tools/grbl_simulator.py      GRBL-Simulator zum Testen ohne Laser
├── tests/                       Tests ohne Hardware
└── .github/workflows/ci.yml     Prüfung und Release-ZIP bei Tags
```

Alle Einstellungen stehen menschenlesbar in `data/config.json`.

## Befehle

| Zweck | Befehl |
|---|---|
| Status | `systemctl status laser-dashboard` |
| Protokoll live | `journalctl -u laser-dashboard -f` |
| Neu starten | `sudo systemctl restart laser-dashboard` |
| Aktualisieren | auf der Webseite unter Einstellungen → Software-Update (oder `sudo bash update.sh`) |
| Entfernen | `sudo bash uninstall.sh` |
| Kameras anzeigen | `v4l2-ctl --list-devices` |
| Steuerungen anzeigen | `ls /dev/serial/by-id/` |

## Fehlerbehebung

- **Verbindung zu Laser oder Kamera bricht ab** – das Dashboard verbindet automatisch neu (Anzeige „verbinde neu …“).
  Häufigste Ursache ist **Unterspannung** des Pi: Erscheint oben **⚡ Unterspannung**, ein Original-Netzteil verwenden.
  Weitere Hilfen: Laser und Pi nicht an derselben Steckdosenleiste wie starke Verbraucher, kurze/geschirmte USB-Kabel,
  in den Einstellungen Anschluss und Kamera als „usb-…“ (by-id) wählen. Ein laufender Auftrag wird bei einem Abbruch
  sicher beendet – Werkstück liegen lassen, Position prüfen und neu starten.
- **„Dashboard: verbinde neu …“** – die Seite verbindet sich nach WLAN-Aussetzern, Ruhezustand des iPads oder einem
  Neustart des Programms selbst wieder; Neuladen ist nicht nötig. Bleibt die Anzeige dauerhaft, läuft das Programm auf dem
  Pi nicht (`systemctl status laser-dashboard`) oder der Pi ist nicht im Netz.
- **„Kein USB-Seriell-Gerät gefunden“** – Steuerkabel prüfen, `ls /dev/ttyUSB* /dev/ttyACM*`. Nach der Installation einmal neu anmelden bzw. den Pi neu starten (Gruppe `dialout`).
- **Verbindung klappt, aber keine Antwort** – andere Baudrate probieren (Einstellungen → Laser – Verbindung).
- **„Keine Kamera gefunden“** – `v4l2-ctl --list-devices` prüfen und in den Einstellungen die Kamera fest auswählen. Bei ruckeligem Bild Auflösung (z. B. 1280×720) oder „Auflösung Draufsicht“ verringern.
- **ALARM** – oben erscheint ein roter Balken: **Entsperren** oder **Referenzfahrt**.
- **Element „außerhalb der Arbeitsfläche“** – Elemente vollständig in die Fläche schieben; ausgeblendete Elemente (◌) werden nicht gelasert.
- **Test ohne Laser:** `python3 tools/grbl_simulator.py` starten und in den Einstellungen `/tmp/grbl-sim` als Anschluss eintragen.

## Lizenz

MIT
