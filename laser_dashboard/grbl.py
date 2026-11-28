"""GRBL-Steuerung über USB-Seriell mit Zeichenzähl-Streaming (wie LaserGRBL/LightBurn)."""

import collections
import glob
import os
import threading
import time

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


class GrblController:
    RX_BUFFER = 120  # GRBL hat 128 Byte, etwas Reserve lassen

    def __init__(self, get_cfg):
        self.get_cfg = get_cfg
        self.ser = None
        self.port = None
        self.connected = False
        self.cv = threading.Condition(threading.RLock())
        self.write_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads = []
        self.console = collections.deque(maxlen=600)
        self.console_seq = 0
        self.settings = {}
        self.version = ""
        self.last_status_time = 0.0
        self.last_error = ""
        self.alarm = ""
        self.status = self._empty_status()
        self.manual_q = collections.deque()
        self.inflight = collections.deque()
        self.inflight_bytes = 0
        self.job_lines = []
        self.job = self._empty_job()

    # ------------------------------------------------------------ Hilfen
    @staticmethod
    def _empty_status():
        return {"state": "Getrennt", "state_text": "Getrennt", "mpos": [0, 0, 0], "wpos": [0, 0, 0],
                "wco": [0, 0, 0], "feed": 0, "spindle": 0, "ov": [100, 100, 100], "buffer": None, "pins": ""}

    @staticmethod
    def _empty_job():
        return {"active": False, "state": "keiner", "name": "", "total": 0, "sent": 0, "acked": 0,
                "paused": False, "start": None, "end": None, "estimate_s": 0, "errors": [], "message": ""}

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

    # ------------------------------------------------------------ Verbindung
    def connect(self, port=None):
        if serial is None:
            raise RuntimeError("pyserial ist nicht installiert")
        self.disconnect()
        cfg = self.get_cfg()["laser"]
        port = port or cfg.get("serial_port") or "auto"
        if port == "auto":
            port = auto_port()
            if not port:
                raise RuntimeError("Kein USB-Seriell-Gerät gefunden (Steuerkabel eingesteckt?)")
        self.ser = serial.Serial(port, int(cfg.get("baudrate", 115200)), timeout=0.1, write_timeout=2)
        self.port = port
        self._stop.clear()
        with self.cv:
            self.manual_q.clear()
            self.inflight.clear()
            self.inflight_bytes = 0
        self.connected = True
        self.status = self._empty_status()
        self.status["state"] = "Verbinde"
        self.status["state_text"] = "Verbinde …"
        self.alarm = ""
        self.log("sys", f"Verbunden mit {port}")
        self._threads = [threading.Thread(target=f, daemon=True, name=n) for f, n in
                         ((self._reader, "grbl-reader"), (self._sender, "grbl-sender"), (self._poller, "grbl-poller"))]
        for t in self._threads:
            t.start()
        # Manche Steuerungen setzen sich beim Öffnen nicht zurück -> Aufwecken und Einstellungen abfragen
        time.sleep(0.3)
        self._write(b"\r\n\r\n")
        threading.Timer(2.0, self._initial_query).start()
        return port

    def _initial_query(self):
        if self.connected and not self.settings:
            self.send("$$")
            self.send("$I")

    def disconnect(self):
        if self.job["active"]:
            self._finish_job("abgebrochen", "Verbindung getrennt")
        self._stop.set()
        self.connected = False
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        for t in self._threads:
            if t is not threading.current_thread():
                t.join(timeout=1)
        self._threads = []
        if self.ser is not None:
            self.log("sys", "Verbindung getrennt")
        self.ser = None
        self.status = self._empty_status()

    def _lost(self, why):
        self.log("err", f"Verbindung verloren: {why}")
        self.last_error = f"Verbindung verloren: {why}"
        threading.Thread(target=self.disconnect, daemon=True).start()

    # ------------------------------------------------------------ Threads
    def _write(self, data):
        ser = self.ser
        if ser is None:
            return
        with self.write_lock:
            try:
                ser.write(data)
            except Exception as e:  # noqa: BLE001
                self._lost(str(e))

    def _reader(self):
        buf = b""
        while not self._stop.is_set():
            try:
                data = self.ser.read(512)
            except Exception as e:  # noqa: BLE001
                if not self._stop.is_set():
                    self._lost(str(e))
                return
            if not data:
                continue
            buf += data
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    try:
                        self._handle(line)
                    except Exception as e:  # noqa: BLE001
                        self.log("err", f"Interner Fehler bei '{line}': {e}")

    def _poller(self):
        while not self._stop.is_set():
            interval = max(0.1, self.get_cfg()["laser"].get("status_interval_ms", 250) / 1000.0)
            self._write(b"?")
            if self.last_status_time and time.time() - self.last_status_time > 6:
                self.status["state"] = "Keine Antwort"
                self.status["state_text"] = "Keine Antwort"
            self._check_job_done()
            time.sleep(interval)

    def _next_line(self):
        if self.manual_q:
            return self.manual_q[0], "manual", -1
        j = self.job
        if j["active"] and not j["paused"] and j["sent"] < len(self.job_lines):
            return self.job_lines[j["sent"]], "job", j["sent"]
        return None, None, None

    def _sender(self):
        while not self._stop.is_set():
            with self.cv:
                line, src, idx = self._next_line()
                if line is None:
                    self.cv.wait(0.1)
                    continue
                n = len(line) + 1
                if self.inflight and self.inflight_bytes + n > self.RX_BUFFER:
                    self.cv.wait(0.1)
                    continue
                self.inflight.append((n, src, line, idx))
                self.inflight_bytes += n
                if src == "manual":
                    self.manual_q.popleft()
                else:
                    self.job["sent"] += 1
            if src == "manual":
                self.log("tx", line)
            self._write((line + "\n").encode("ascii", "replace"))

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
                self.cv.notify_all()
            if self.job["active"]:
                self._finish_job("abgebrochen", "Steuerung wurde zurückgesetzt")
            self.send("$$")
            return
        if line.startswith("$") and "=" in line:
            k, v = line.split("=", 1)
            self.settings[k.strip()] = v.split("(")[0].strip()
            self.log("rx", line)
            return
        if line.startswith("[VER:") and not self.version:
            self.version = "Grbl " + line[5:].strip("]").split(":")[0]
        if "[MSG:" in line and ("Unlocked" in line or "unlock" in line.lower()):
            self.alarm = ""
        self.log("rx", line)

    def _ack(self, err):
        with self.cv:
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
                    self.log("err", f"Job Zeile {idx + 1} '{text}': {err}")
            else:
                if err:
                    self.log("err", f"{text} → {err}")
                    self.last_error = f"{text} → {err}"
                else:
                    self.log("rx", "ok")
            self.cv.notify_all()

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
            raise RuntimeError("Laser ist nicht verbunden")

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
            self.job_lines = list(lines)
            self.job = self._empty_job()
            self.job.update({"active": True, "state": "läuft", "name": name, "total": len(self.job_lines),
                             "start": time.time(), "estimate_s": estimate_s})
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
        j = self.job
        if not j["active"]:
            return
        j["active"] = False
        j["paused"] = False
        j["state"] = state
        j["message"] = message
        j["end"] = time.time()
        self.job_lines = []
        self.log("sys" if state == "fertig" else "err", f"Auftrag {state}: {message}")

    def job_info(self):
        j = dict(self.job)
        j.pop("errors", None)
        j["errors"] = self.job["errors"][-10:]
        j["error_count"] = len(self.job["errors"])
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
