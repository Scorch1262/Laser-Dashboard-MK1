# Änderungen

## v1.4.1 – 2026-12-12
- Behoben: Verbindung zum Dashboard brach (vor allem auf iPad/Safari und als Home-Bildschirm-App) immer wieder ab
  und kam erst nach Neuladen der Seite zurück. Ursache: Der MJPEG-Dauerstream des Live-Bilds wurde von WebKit nach
  Aussetzern nicht freigegeben und belegte die wenigen erlaubten Verbindungen zum Server.
- Live-Bild (Arbeitsfläche und Materialtest) wird jetzt als Folge von Einzelbildern geholt (bis 8 Bilder/s, jedes mit
  Zeitlimit) – keine Dauerverbindung mehr; der Server wartet kurz auf das nächste Kamerabild, damit nichts doppelt übertragen wird
- Server schließt tote Verbindungen (Tablet im Ruhezustand, WLAN weg) nach 20 s, statt Abläufe dauerhaft zu blockieren
- Rückkehr aus dem Hintergrund/Ruhezustand: Status und Live-Bild werden sofort neu abgefragt; Statusabfragen mit kürzerem Zeitlimit
- Anzeige „Dashboard: verbinde neu …“ während eines Aussetzers; erfolgreiche Anfragen werden nicht mehr ins Protokoll geschrieben
- MJPEG-Stream (/camera/birdview.mjpg) bleibt für externe Programme erhalten, endet aber nach 10 Minuten und verbindet neu

## v1.4.0 – 2026-12-12
- Neues Element **QR-Code** unter „Elemente hinzufügen“: wird automatisch aus dem eingegebenen Text oder Link erzeugt
  und bei jeder Eingabe sofort neu berechnet
- Zusätzlich Modus **WLAN-Zugang** (Netzwerkname, Passwort, Verschlüsselung, verstecktes Netz) – Handy scannen und verbinden
- Einstellbar: Fehlerkorrektur L/M/Q/H, Ruhezone, Invertieren (für Schiefer, eloxiertes Alu, lackiertes Metall,
  dunkles Acryl – dort wird die Gravur hell), Spiegeln
- Anzeige von QR-Version, Modulanzahl und Modulgröße; Warnung, wenn die Module zum sicheren Scannen zu klein sind
- Module werden scharfkantig gerastert (kein Weichzeichnen) und bleiben quadratisch; Drehen, Verschieben, Skalieren wie bei
  allen Elementen, Gravur oder Schnitt über Profile
- Eigener QR-Erzeuger nach ISO/IEC 18004 (Byte-Modus/UTF-8, Versionen 1–40) – keine zusätzliche Installation nötig

## v1.3.2 – 2026-12-12
- App-Icon: Beim Speichern als Web-App („Zum Home-Bildschirm“ auf iPad/iPhone) erscheint jetzt das Laser-Dashboard-Logo
  (PNG-Icons 152/167/180 px für iPadOS/iOS, 192/512 px und maskierbare Variante für Android/Chrome)
- Web-App-Manifest (/manifest.webmanifest) mit Name „Laser MK1“, Vollbild-Modus und Farben
- Favicon zusätzlich als PNG

## v1.3.1 – 2026-12-12
- Materialtest: Vorschau zeigt jetzt das **Live-Bild** der Kamera statt eines Standbilds – auch während das Testmuster gelasert wird
- Materialtest-Auswertung: Ausschnitt des Testmusters wird laufend aus dem Live-Bild aktualisiert (Markierung „● LIVE“)
- Testmuster lässt sich direkt im Kamerabild **an den Ecken größer/kleiner ziehen** (Felder, Abstände und Schrift wachsen mit)
  und **per Ziehen verschieben**; es bleibt dabei innerhalb der Arbeitsfläche, Größe wird beim Ziehen angezeigt
- Eingefrorene Live-Bilder (Arbeitsfläche und Materialtest) werden im Browser erkannt und automatisch neu verbunden

## v1.3.0 – 2026-12-12
- Neuer Bereich **Kalibrierung → Materialtest**: Testmuster, das zwei Einstellungen gegeneinander durchprobiert
  (Spalten × Zeilen frei wählbar aus Leistung, Geschwindigkeit, Durchgänge, Linien/mm; bis 10 × 10 Felder)
- Werte werden aus dem gewählten Material-Profil sinnvoll vorgeschlagen (Gravur: Leistung × Geschwindigkeit,
  Schnitt: Durchgänge × Geschwindigkeit), feste Werte und Beschriftung einstellbar
- Vorschau des Testmusters auf dem Kamerabild mit Größe und Dauer, Platzieren per Klick ins Bild, „Mittig“ oder „Am Laserkopf“
- Rahmen abfahren, direkt lasern oder als Elemente auf die Arbeitsfläche legen
- Auswertung: Kamerabild des gelaserten Testmusters und Wertetabelle, bestes Feld per Klick wählen,
  merken, Notiz speichern und direkt als eigenes Profil speichern
- Verlauf aller Materialtests (data/materialtests.json), Einstellungen eines alten Tests wiederverwenden
- Der Knopf „Testraster“ auf der Arbeitsfläche öffnet jetzt den Materialtest

## v1.2.0 – 2026-12-12
- Neue Profilgruppe „3D-Druck (PLA)“: 15 Profile für PLA in Schwarz, Dunkelgrau, Braun/Holz, Rot, Orange, Gelb, Grün, Grau/Silber, Blau, Weiß, Natur/Transparent, Silk, Nachleuchtend, zweifarbig (Deckschicht abtragen) und Schnitt dünner schwarzer Teile
- Laser-Verbindung: automatisches Neuverbinden nach Abbruch (USB-Aussetzer, Kabel, Neustart der Steuerung), Erkennung einer nicht mehr antwortenden Steuerung, Wechsel des Anschlusses (ttyUSB0 → ttyUSB1) wird erkannt
- Laser: verlorene „ok“-Antworten werden erkannt, der Auftrag läuft weiter statt hängen zu bleiben
- Laser: Hintergrund-Abläufe können nicht mehr durch einzelne Fehler stehen bleiben, Schreib-Timeouts werden wiederholt
- Laser: Puffergröße wird aus der Steuerung gelesen
- Kamera: Überwachung erkennt hängende oder abgezogene Kamera und verbindet automatisch neu, auch wenn sie eine andere Gerätenummer bekommt
- Kamera-Livebild im Browser stellt sich nach Aussetzern selbst wieder her und pausiert in Hintergrund-Tabs (verhindert blockierte Verbindungen bei mehreren offenen Tabs)
- Kein Einfrieren mehr beim Start großer Aufträge: G-Code wird in einem eigenen Prozess berechnet, Start läuft im Hintergrund („Wird vorbereitet …“), Ergebnis von „Zeit schätzen“ wird beim Start wiederverwendet
- Alle Anfragen der Webseite haben ein Zeitlimit; Anzeige „verbinde neu …“ für Laser und Kamera
- Warnung bei Unterspannung/Drosselung des Raspberry Pi, Anzeige von Temperatur und Last
- install.sh schaltet den USB-Energiesparmodus ab (Neustart des Pi empfohlen)

## v1.1.0 – 2026-11-28
- Software-Update direkt über die Webseite (Einstellungen → Software-Update) aus dem GitHub-Repo
- Automatische Suche nach Updates alle 6 Stunden, Hinweis „Update“ in der Kopfzeile
- Automatische Sicherung vor jedem Update, frühere Versionen per Klick wiederherstellen (die letzten 3)
- Installation per git clone wird erkannt und dann per git pull aktualisiert
- Update wird vor dem Einspielen geprüft (Aufbau, Python-Syntax, Profile) – fehlerhafte Updates werden nicht installiert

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
