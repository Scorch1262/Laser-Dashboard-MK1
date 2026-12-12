"""GRBL-Steuerung über USB-Seriell mit Zeichenzähl-Streaming (wie LaserGRBL/LightBurn).

Robustheit:
- alle Hintergrund-Threads fangen Fehler ab und laufen weiter
- Watchdog verbindet automatisch neu (Kabel ab/an, USB-Reset durch Störungen, Neustart der Steuerung)
- verlorene 'ok'-Antworten werden erkannt (Steuerung idle, Puffer leer) und der Auftrag läuft weiter
- Schreib-Timeouts führen nicht sofort zum Verbindungsabbruch
"""

import collections
import glob
import os
import threading
import time
import traceback

try:
    import serial
    import serial.tools.list_ports
except ImportError:  # pragma: no cover
    serial = None


def list_serial_ports():
    ports, seen = [], set()
    for b in sorted(glob.glob("/dev/serial/by-id/*")):
        real = os.path.realpath(b)
        seen.add(real)
        ports.append({"device": b, "label": f"{os.path.basename(b)}  ({real})"})
    if serial is not None:
        for p in serial.tools.list_ports.comports():
            if p.device.startswith(("/dev/ttyAMA", "/dev/ttyS")) or p.device in seen:
                continue
            ports.append({"device": p.device, "label": f"{p.device} – {p.description}"})
    return ports


def auto_port():
    for pat in ("/dev/serial/by-id/*", "/dev/ttyUSB*", "/dev/ttyACM*"):
        found = sorted(glob.glob(pat))
        if found:
            return found[0]
    return None


ALARM_TEXT = {
    "1": "Endschalter ausgelöst – Position verloren, bitte neu referenzieren",
    "2": "Ziel liegt außerhalb des Arbeitsbereichs (Soft-Limit)",
    "3": "Reset während der Bewegung – Position evtl. verloren",
    "4": "Sonde nicht im erwarteten Zustand",
    "5": "Sonde hat nicht ausgelöst",
    "6": "Referenzfahrt abgebrochen (Reset)",
    "7": "Referenzfahrt fehlgeschlagen (Tür offen)",
    "8": "Referenzfahrt fehlgeschlagen (Endschalter nicht freigefahren)",
    "9": "Referenzfahrt fehlgeschlagen (Endschalter nicht gefunden)",
}

STATE_TEXT = {
    "Idle": "Bereit", "Run": "Läuft", "Hold": "Pausiert", "Jog": "Verfahren", "Alarm": "Alarm",
    "Door": "Tür offen", "Check": "Prüfmodus", "Home": "Referenzfahrt", "Sleep": "Ruhezustand",
}

STATUS_TIMEOUT = 10.0     # s ohne Statusantwort -> Verbindung gilt als tot
ACK_STALL = 1.5           # s ohne "ok" bei untätiger Steuerung -> verlorene Antworten
RECONNECT_EVERY = 4.0     # s zwischen Wiederverbindungsversuchen


class GrblController:
    def __init__(self, get_cfg):
        self.get_cfg = get_cfg
        self.ser = None
        self.port = None
        self.connected = False
        self.cv = threading.Condition(threading.RLock())
        self.write_lock = threading.Lock()
        self.connect_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads = []
        self.console = collections.deque(maxlen=800)
        self.console_seq = 0
        self.settings = {}
        self.version = ""
        self.rx_buffer = 120          # GRBL hat 128 Byte, etwas Reserve lassen
        self.last_status_time = 0.0
        self.last_ack_time = 0.0
        self.connect_time = 0.0
        self.last_error = ""
        self.alarm = ""
        self.user_disconnected = False
        self.reconnecting = False
        self.reconnect_count = 0
        self.status = self._empty_status()
        self.manual_q = collections.deque()
        self.inflight = collections.deque()
        self.inflight_bytes = 0
        self.job_lines = []
        self.job = self._empty_job()
        self._watchdog = None

    # ------------------------------------------------------------ Hilfen
    @staticmethod
    def _empty_status():
        return {"state": "Getrennt", "state_text": "Getrennt", "mpos": [0, 0, 0], "wpos": [0, 0, 0],
                "wco": [0, 0, 0], "feed": 0, "spindle": 0, "ov": [100, 100, 100], "buffer": None, "pins": ""}

    @staticmethod
    def _empty_job():
        return {"active": False, "state": "keiner", "name": "", "total": 0, "sent": 0, "acked": 0,
                "paused": False, "start": None, "end": None, "estimate_s": 0, "errors": [], "message": "",
                "resyncs": 0}

    def log(self, kind, text):
        with self.cv:
            self.console_seq += 1
            self.console.append({"n": self.console_seq, "t": time.strftime("%H:%M:%S"), "k": kind, "m": text})

    def console_since(self, n):
        with self.cv:
            return [c for c in self.console if c["n"] > n]

    def s_max(self):
        cfg = self.get_cfg()["laser"]
        if cfg.get("s_max_auto") and "$30" in self.settings:
            try:
                return max(1.0, float(self.settings["$30"]))
            except ValueError:
                pass
        return float(cfg.get("s_max") or 1000)

    # ------------------------------------------------------------ Watchdog / Wiederverbinden
    def start_watchdog(self):
        if self._watchdog is None:
            self._watchdog = threading.Thread(target=self._watchdog_loop, daemon=True, name="grbl-watchdog")
            self._watchdog.start()

    def _watchdog_loop(self):
        last_try = 0.0
        quiet = False
        while True:
            time.sleep(1.0)
            try:
                cfg = self.get_cfg()["laser"]
                if self.connected:
                    quiet = False
                    # keine Statusantworten mehr -> Verbindung tot (z. B. Steuerung hängt / USB-Reset)
                    ref = max(self.last_status_time, self.connect_time)
                    if time.time() - ref > STATUS_TIMEOUT:
                        self._lost("Steuerung antwortet seit %d s nicht mehr" % int(time.time() - ref))
                    else:
                        self._check_ack_stall()
                    continue
                if self.user_disconnected or not cfg.get("auto_connect", True):
                    self.reconnecting = False
                    continue
                if time.time() - last_try < RECONNECT_EVERY:
                    continue
                last_try = time.time()
                self.reconnecting = True
                try:
                    self.connect(auto=True)
                    self.reconnect_count += 1
                    quiet = False
                except Exception as e:  # noqa: BLE001
                    if not quiet:
                        self.log("sys", f"Wiederverbinden fehlgeschlagen: {e} – neuer Versuch alle {int(RECONNECT_EVERY)} s")
                        quiet = True
            except Exception as e:  # noqa: BLE001
                self.log("err", f"Watchdog-Fehler: {e}")

    def _check_ack_stall(self):
        """Steuerung ist untätig und ihr Puffer leer, wir warten aber noch auf 'ok' -> Antworten verloren."""
        n = 0
        with self.cv:
            if not self.inflight:
                return
            idle = self.status["state"].startswith(("Idle", "Hold"))
            buf = self.status.get("buffer")
            rx_empty = buf is not None and len(buf) > 1 and buf[1] >= self.rx_buffer
            if (idle or rx_empty) and time.time() - self.last_ack_time > ACK_STALL \
                    and time.time() - self.last_status_time < 2:
                n = len(self.inflight)
                for (_, src, _, _) in self.inflight:
                    if src == "job":
                        self.job["acked"] += 1
                self.inflight.clear()
                self.inflight_bytes = 0
                self.last_ack_time = time.time()
                if self.job["active"]:
                    self.job["resyncs"] += 1
                self.cv.notify_all()
        if n:
            self.log("sys", f"{n} fehlende Antwort(en) der Steuerung erkannt – Übertragung läuft weiter")

    # ------------------------------------------------------------ Verbindung
    def _resolve_port(self, port):
        cfg = self.get_cfg()["laser"]
        port = port or cfg.get("serial_port") or "auto"
        if port != "auto" and not os.path.exists(port):
            alt = auto_port()
            if alt:
                self.log("sys", f"{port} nicht vorhanden – verwende {alt}")
                return alt
            raise RuntimeError(f"Anschluss {port} nicht vorhanden (Steuerkabel eingesteckt?)")
        if port == "auto":
            port = auto_port()
            if not port:
                raise RuntimeError("Kein USB-Seriell-Gerät gefunden (Steuerkabel eingesteckt?)")
        return port

    def connect(self, port=None, auto=False):
        if serial is None:
            raise RuntimeError("pyserial ist nicht installiert")
        with self.connect_lock:
            if not auto:
                self.user_disconnected = False
            self._close()
            cfg = self.get_cfg()["laser"]
            port = self._resolve_port(port)
            ser = serial.Serial(port, int(cfg.get("baudrate", 115200)), timeout=0.1, write_timeout=3)
            self.ser = ser
            self.port = port
            self._stop = threading.Event()
            with self.cv:
                self.manual_q.clear()
                self.inflight.clear()
                self.inflight_bytes = 0
            self.status = self._empty_status()
            self.status["state"] = "Verbinde"
            self.status["state_text"] = "Verbinde …"
            self.alarm = ""
            self.connect_time = time.time()
            self.last_status_time = 0.0
            self.last_ack_time = time.time()
            self.connected = True
            self.reconnecting = False
            self.last_error = ""
            self.log("sys", f"Verbunden mit {port}" + (" (automatisch)" if auto else ""))
            stop = self._stop
            self._threads = [threading.Thread(target=self._guard, args=(f, stop, n), daemon=True, name=n) for f, n in
                             ((self._reader, "grbl-reader"), (self._sender, "grbl-sender"), (self._poller, "grbl-poller"))]
            for t in self._threads:
                t.start()
        # Manche Steuerungen setzen sich beim Öffnen nicht zurück -> Aufwecken und Einstellungen abfragen
        time.sleep(0.3)
        self._write(b"\r\n\r\n")
        threading.Timer(2.0, self._initial_query).start()
        self.start_watchdog()
        return port

    def _initial_query(self):
        try:
            if self.connected and not self.settings:
                self.send("$$")
                self.send("$I")
        except Exception:  # noqa: BLE001
            pass

    def _close(self):
        """Verbindung schließen ohne auf Threads zu warten (sicher aus jedem Thread aufrufbar)."""
        self._stop.set()
        self.connected = False
        ser, self.ser = self.ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001
                pass
        with self.cv:
            self.inflight.clear()
            self.inflight_bytes = 0
            self.manual_q.clear()
            self.cv.notify_all()
        self.status = self._empty_status()

    def disconnect(self):
        """Vom Benutzer getrennt – kein automatisches Wiederverbinden bis zum nächsten 'Verbinden'."""
        self.user_disconnected = True
        if self.job["active"]:
            self._finish_job("abgebrochen", "Verbindung getrennt")
        was = self.ser is not None
        self._close()
        if was:
            self.log("sys", "Verbindung getrennt")

    def _lost(self, why):
        if not self.connected:
            return
        self.last_error = f"Verbindung verloren: {why}"
        self.log("err", self.last_error + " – verbinde automatisch neu")
        if self.job["active"]:
            self._finish_job("abgebrochen", "Verbindung zur Steuerung verloren – Werkstück nicht verschieben, "
                                            "Position prüfen und Auftrag neu starten")
        self._close()

    # ------------------------------------------------------------ Threads
    def _guard(self, fn, stop, name):
        """Hält einen Hintergrund-Thread am Leben, solange die Verbindung besteht."""
        while not stop.is_set():
            try:
                fn(stop)
                return
            except Exception as e:  # noqa: BLE001
                if stop.is_set():
                    return
                self.log("err", f"Interner Fehler in {name}: {e}")
                print(traceback.format_exc(), flush=True)
                time.sleep(0.5)

    def _write(self, data):
        ser = self.ser
        if ser is None:
            return False
        with self.write_lock:
            for attempt in range(2):
                try:
                    ser.write(data)
                    return True
                except serial.SerialTimeoutException:
                    if attempt == 0:
                        self.log("sys", "Schreib-Timeout – wiederhole")
                        continue
                    self._lost("Schreib-Timeout")
                    return False
                except Exception as e:  # noqa: BLE001
                    self._lost(str(e))
                    return False
        return False

    def _reader(self, stop):
        buf = b""
        ser = self.ser
        while not stop.is_set() and ser is not None and self.ser is ser:
            try:
                data = ser.read(512)
            except Exception as e:  # noqa: BLE001
                if not stop.is_set():
                    self._lost(f"Lesefehler ({e})")
                return
            if not data:
                continue
            buf += data
            if len(buf) > 8192 and b"\n" not in buf:
                buf = b""  # Datenmüll (falsche Baudrate?)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    try:
                        self._handle(line)
                    except Exception as e:  # noqa: BLE001
                        self.log("err", f"Interner Fehler bei '{line}': {e}")

    def _poller(self, stop):
        while not stop.is_set():
            interval = max(0.1, self.get_cfg()["laser"].get("status_interval_ms", 250) / 1000.0)
            self._write(b"?")
            if self.last_status_time and time.time() - self.last_status_time > 3:
                self.status["state"] = "Keine Antwort"
                self.status["state_text"] = "Keine Antwort"
            self._check_job_done()
            stop.wait(interval)

    def _next_line(self):
        if self.manual_q:
            return self.manual_q[0], "manual", -1
        j = self.job
        lines = self.job_lines
        if j["active"] and not j["paused"] and j["sent"] < len(lines):
            return lines[j["sent"]], "job", j["sent"]
        return None, None, None

    def _sender(self, stop):
        while not stop.is_set():
            with self.cv:
                line, src, idx = self._next_line()
                if line is None:
                    self.cv.wait(0.1)
                    continue
                n = len(line) + 1
                if self.inflight and self.inflight_bytes + n > self.rx_buffer:
                    self.cv.wait(0.1)
                    continue
                if not self.inflight:
                    self.last_ack_time = time.time()
                self.inflight.append((n, src, line, idx))
                self.inflight_bytes += n
                if src == "manual":
                    self.manual_q.popleft()
                else:
                    self.job["sent"] += 1
            if src == "manual":
                self.log("tx", line)
            if not self._write((line + "\n").encode("ascii", "replace")):
                return

    # ------------------------------------------------------------ Antworten
    def _handle(self, line):
        if line.startswith("<") and line.endswith(">"):
            self._parse_status(line[1:-1])
            return
        if line == "ok" or line.startswith("error:"):
            self._ack(None if line == "ok" else line)
            return
        if line.startswith("ALARM:"):
            code = line.split(":", 1)[1]
            self.alarm = f"ALARM {code}: {ALARM_TEXT.get(code, 'Unbekannter Alarm')}"
            self.log("err", self.alarm)
            if self.job["active"]:
                self._abort_queue()
                self._finish_job("abgebrochen", self.alarm)
            return
        low = line.lower()
        if low.startswith("grbl") or low.startswith("grblhal"):
            self.version = line
            self.log("rx", line)
            with self.cv:  # Steuerung wurde zurückgesetzt -> Puffer ist leer
                self.inflight.clear()
                self.inflight_bytes = 0
                self.manual_q.clear()
                self.cv.notify_all()
            if self.job["active"]:
                self._finish_job("abgebrochen", "Steuerung wurde zurückgesetzt (Stromversorgung/USB prüfen)")
            self.send("$$")
            return
        if line.startswith("$") and "=" in line:
            k, v = line.split("=", 1)
            self.settings[k.strip()] = v.split("(")[0].strip()
            self.log("rx", line)
            return
        if line.startswith("[VER:") and not self.version:
            self.version = "Grbl " + line[5:].strip("]").split(":")[0]
        if line.startswith("[OPT:"):
            parts = line[5:].strip("]").split(",")
            if len(parts) >= 3 and parts[2].strip().isdigit():
                rx = int(parts[2])
                if 64 <= rx <= 4096:
                    self.rx_buffer = rx - 8
        if "[MSG:" in line and ("Unlocked" in line or "unlock" in line.lower()):
            self.alarm = ""
        self.log("rx", line)

    def _ack(self, err):
        with self.cv:
            self.last_ack_time = time.time()
            if not self.inflight:
                if err:
                    self.log("err", err)
                return
            n, src, text, idx = self.inflight.popleft()
            self.inflight_bytes -= n
            if src == "job":
                self.job["acked"] += 1
                if err:
                    self.job["errors"].append(f"Zeile {idx + 1} '{text}': {err}")
            self.cv.notify_all()
        if src == "job" and err:
            self.log("err", f"Job Zeile {idx + 1} '{text}': {err}")
        elif src != "job":
            if err:
                self.log("err", f"{text} → {err}")
                self.last_error = f"{text} → {err}"
            else:
                self.log("rx", "ok")

    def _parse_status(self, body):
        parts = body.split("|")
        st = self.status
        state = parts[0]
        st["state"] = state
        base = state.split(":")[0]
        st["state_text"] = STATE_TEXT.get(base, state)
        if base != "Alarm" and self.alarm and base in ("Idle", "Run", "Jog", "Home"):
            self.alarm = ""
        mpos = wpos = None
        for p in parts[1:]:
            k, _, v = p.partition(":")
            try:
                if k in ("MPos", "WPos", "WCO"):
                    vals = [float(x) for x in v.split(",")]
                    vals = (vals + [0, 0, 0])[:3]
                    if k == "MPos":
                        mpos = vals
                    elif k == "WPos":
                        wpos = vals
                    else:
                        st["wco"] = vals
                elif k == "FS":
                    f = v.split(",")
                    st["feed"] = float(f[0])
                    st["spindle"] = float(f[1]) if len(f) > 1 else 0
                elif k == "F":
                    st["feed"] = float(v)
                elif k == "Ov":
                    st["ov"] = [int(x) for x in v.split(",")]
                elif k == "Bf":
                    st["buffer"] = [int(x) for x in v.split(",")]
                elif k == "Pn":
                    st["pins"] = v
            except ValueError:
                pass
        wco = st["wco"]
        if mpos is not None:
            st["mpos"] = mpos
            st["wpos"] = [round(mpos[i] - wco[i], 3) for i in range(3)]
        elif wpos is not None:
            st["wpos"] = wpos
            st["mpos"] = [round(wpos[i] + wco[i], 3) for i in range(3)]
        self.last_status_time = time.time()

    # ------------------------------------------------------------ Befehle
    def require(self):
        if not self.connected:
            raise RuntimeError("Laser ist nicht verbunden" + (" – Verbindung wird wiederhergestellt …"
                                                               if self.reconnecting else ""))

    def send(self, cmd):
        self.require()
        with self.cv:
            for line in str(cmd).replace("\r", "").split("\n"):
                line = line.strip()
                if line:
                    self.manual_q.append(line)
            self.cv.notify_all()

    def realtime(self, byte):
        self.require()
        self._write(byte)

    def busy(self):
        return self.job["active"]

    def idle(self):
        return self.status["state"].startswith("Idle")

    def jog(self, dx, dy, feed):
        self.require()
        if self.busy():
            raise RuntimeError("Während eines Auftrags nicht möglich")
        self.send(f"$J=G91 G21 X{dx:.3f} Y{dy:.3f} F{int(feed)}")

    def jog_to(self, x, y, feed):
        self.require()
        if self.busy():
            raise RuntimeError("Während eines Auftrags nicht möglich")
        self.send(f"$J=G90 G21 X{x:.3f} Y{y:.3f} F{int(feed)}")

    def jog_cancel(self):
        self.realtime(b"\x85")

    def pause(self):
        self.realtime(b"!")
        if self.job["active"]:
            self.job["paused"] = True
            self.job["state"] = "pausiert"

    def resume(self):
        self.realtime(b"~")
        if self.job["active"]:
            self.job["paused"] = False
            self.job["state"] = "läuft"
            with self.cv:
                self.cv.notify_all()

    def _abort_queue(self):
        with self.cv:
            self.manual_q.clear()
            if self.job["active"]:
                self.job["sent"] = len(self.job_lines)
            self.cv.notify_all()

    def stop(self):
        """Sofort-Stopp: Vorschub anhalten, dann Soft-Reset (Laser aus, Puffer leer)."""
        self.require()
        was_job = self.job["active"]
        self._abort_queue()
        self._write(b"!")
        t0 = time.time()
        while time.time() - t0 < 1.5:
            s = self.status["state"]
            if s.startswith("Hold:0") or s.startswith("Idle"):
                break
            time.sleep(0.05)
        self._write(b"\x18")
        with self.cv:
            self.inflight.clear()
            self.inflight_bytes = 0
            self.manual_q.clear()
            self.cv.notify_all()
        if was_job:
            self._finish_job("gestoppt", "Vom Benutzer gestoppt")
        self.log("sys", "STOPP – Soft-Reset gesendet, Laser aus")

    # ------------------------------------------------------------ Aufträge
    def start_job(self, lines, name, estimate_s=0):
        self.require()
        if self.job["active"]:
            raise RuntimeError("Es läuft bereits ein Auftrag")
        st = self.status["state"]
        if st.startswith("Alarm"):
            raise RuntimeError("Steuerung im Alarm-Zustand – erst entsperren ($X) oder referenzieren ($H)")
        if not (st.startswith("Idle") or st.startswith("Verbinde")):
            raise RuntimeError(f"Steuerung nicht bereit (Zustand: {self.status['state_text']})")
        with self.cv:
            self.job_lines = lines if isinstance(lines, list) else list(lines)
            self.job = self._empty_job()
            self.job.update({"active": True, "state": "läuft", "name": name, "total": len(self.job_lines),
                             "start": time.time(), "estimate_s": estimate_s})
            self.last_ack_time = time.time()
            self.cv.notify_all()
        self.log("sys", f"Auftrag gestartet: {name} ({len(self.job_lines)} Zeilen)")

    def _check_job_done(self):
        j = self.job
        if not j["active"]:
            return
        if j["acked"] >= j["total"] and j["sent"] >= j["total"] and self.idle():
            if time.time() - j["start"] > 0.5:
                self._finish_job("fertig", "Auftrag abgeschlossen")

    def _finish_job(self, state, message):
        with self.cv:
            j = self.job
            if not j["active"]:
                return
            j["active"] = False
            j["paused"] = False
            j["state"] = state
            j["message"] = message
            j["end"] = time.time()
            self.job_lines = []
            self.cv.notify_all()
        self.log("sys" if state == "fertig" else "err", f"Auftrag {state}: {message}")

    def job_info(self):
        with self.cv:
            j = dict(self.job)
            errs = self.job["errors"]
        j["errors"] = errs[-10:]
        j["error_count"] = len(errs)
        now = j["end"] or time.time()
        j["elapsed_s"] = round(now - j["start"], 1) if j["start"] else 0
        j["progress"] = round(100.0 * j["acked"] / j["total"], 1) if j["total"] else 0
        if j["active"] and j["progress"] > 1:
            j["remaining_s"] = round(j["elapsed_s"] * (100 - j["progress"]) / j["progress"])
        elif j["active"]:
            j["remaining_s"] = j["estimate_s"]
        else:
            j["remaining_s"] = 0
        return j

    def info(self):
        return {
            "connected": self.connected,
            "reconnecting": self.reconnecting and not self.connected,
            "reconnect_count": self.reconnect_count,
            "user_disconnected": self.user_disconnected,
            "port": self.port,
            "status": self.status,
            "version": self.version,
            "alarm": self.alarm,
            "last_error": self.last_error,
            "laser_mode": self.settings.get("$32"),
            "s_max": self.s_max(),
            "homing_enabled": self.settings.get("$22") not in (None, "0"),
            "job": self.job_info(),
        }
