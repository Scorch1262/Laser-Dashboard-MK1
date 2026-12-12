"""BirdView-Kamera: USB-Kamera (UVC) lesen, drehen/spiegeln und per Perspektiv-Entzerrung
auf die Arbeitsfläche (Draufsicht, maßstabsgetreu in mm) abbilden."""

import glob
import os
import threading
import time

import cv2
import numpy as np

from .config import design_to_machine


def list_video_devices():
    out, seen = [], set()
    for p in sorted(glob.glob("/dev/v4l/by-id/*")):
        real = os.path.realpath(p)
        if p.endswith("index0"):
            seen.add(real)
            out.append({"device": p, "label": f"{os.path.basename(p)}  ({real})"})
    for p in sorted(glob.glob("/dev/video*"), key=lambda s: int("".join(c for c in s if c.isdigit()) or 0)):
        num = int("".join(c for c in p if c.isdigit()) or 0)
        if num >= 10 or p in seen:   # /dev/video10+ sind beim Raspberry Pi interne Codec-/ISP-Geräte
            continue
        out.append({"device": p, "label": p})
    return out


def _placeholder(text, w=960, h=540):
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (22, 17, 12)
    for x in range(0, w, 40):
        cv2.line(img, (x, 0), (x, h), (40, 34, 28), 1)
    for y in range(0, h, 40):
        cv2.line(img, (0, y), (w, y), (40, 34, 28), 1)
    cv2.putText(img, text, (40, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 176, 255), 2, cv2.LINE_AA)
    return img


class _StillCapture:
    def __init__(self, img):
        self.img = img

    def read(self):
        return True, self.img.copy()

    def release(self):
        pass


class Camera:
    def __init__(self, get_cfg):
        self.get_cfg = get_cfg
        self.cap = None
        self.device = None
        self.frame = None
        self.frame_id = 0
        self.frame_time = 0.0
        self.error = ""
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._cache = {}
        self._matrix = None
        self._matrix_key = None
        self.gen = 0
        self.restarts = 0
        self.log = lambda kind, msg: None   # wird von der App gesetzt (Konsole)
        self._last_ok_dev = None
        self._kick_time = 0.0

    # ------------------------------------------------------------ Start / Watchdog
    def start(self):
        self._spawn("Start")
        threading.Thread(target=self._watchdog, daemon=True, name="camera-watchdog").start()

    def _spawn(self, why):
        with self.lock:
            self.gen += 1
            gen = self.gen
        threading.Thread(target=self._guarded_loop, args=(gen,), daemon=True, name=f"camera-{gen}").start()
        if why != "Start":
            self.restarts += 1
            self.log("sys", f"Kamera: {why} – Aufnahme wird neu gestartet")

    def _watchdog(self):
        """Erkennt hängende Aufnahme (z. B. USB-Störung) und startet einen frischen Aufnahme-Thread."""
        while not self._stop.is_set():
            time.sleep(2)
            try:
                now = time.time()
                ref = max(self.frame_time, self._kick_time)
                if self.frame_time and self.cap_open and now - ref > 8:
                    self._kick_time = now  # frühestens nach weiteren 8 s erneut auslösen
                    self._spawn("kein Bild seit %d s" % int(now - self.frame_time))
            except Exception:  # noqa: BLE001
                pass

    def stop(self):
        self._stop.set()
        with self.lock:
            self.gen += 1  # laufende Threads beenden sich und geben die Kamera frei
        time.sleep(0.3)

    def reconfigure(self):
        self._spawn("Einstellungen geändert")

    # ------------------------------------------------------------ Aufnahme
    def _resolve_device(self, wanted):
        if wanted and wanted != "auto":
            if os.path.exists(wanted):
                return wanted
            self.log("sys", f"Kamera {wanted} nicht vorhanden – suche automatisch")
        # zuletzt funktionierendes Gerät zuerst probieren
        cands = [d["device"] for d in list_video_devices()]
        if self._last_ok_dev in cands:
            cands.remove(self._last_ok_dev)
            cands.insert(0, self._last_ok_dev)
        for dev in cands:
            cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
            try:
                ok = cap.isOpened() and cap.read()[0]
            finally:
                cap.release()
            if ok:
                return dev
        return None

    def _open(self):
        c = self.get_cfg()["camera"]
        fake = os.environ.get("LASER_FAKE_CAMERA")  # Testbild statt Kamera (Entwicklung/Simulator)
        if fake:
            img = cv2.imread(fake)
            if img is None:
                self.error = f"Testbild {fake} nicht lesbar"
                return None
            self.device = "Testbild"
            self.error = ""
            return _StillCapture(img)
        dev = self._resolve_device(c.get("device", "auto"))
        if not dev:
            self.error = "Keine Kamera gefunden – Kamerakabel prüfen"
            return None
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        if not cap.isOpened():
            self.error = f"Kamera {dev} lässt sich nicht öffnen"
            cap.release()
            return None
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(c.get("width", 1280)))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(c.get("height", 720)))
        cap.set(cv2.CAP_PROP_FPS, int(c.get("fps", 15)))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.device = dev
        self._last_ok_dev = dev
        self.error = ""
        return cap

    cap_open = False

    def _guarded_loop(self, gen):
        cap = None
        fails = 0
        announced = False
        try:
            while not self._stop.is_set() and gen == self.gen:
                try:
                    if cap is None:
                        cap = self._open()
                        if cap is None:
                            self.cap_open = False
                            if not announced:
                                self.log("sys", f"Kamera: {self.error} – neuer Versuch alle 3 s")
                                announced = True
                            time.sleep(3)
                            continue
                        if announced or self.restarts:
                            self.log("sys", f"Kamera verbunden: {self.device}")
                        announced = False
                        self.cap_open = True
                        self._kick_time = time.time()
                    ok, frame = cap.read()
                    if gen != self.gen:
                        break
                    if not ok or frame is None:
                        fails += 1
                        if fails >= 3:
                            self.error = "Kamera liefert kein Bild – verbinde neu"
                            self.log("sys", "Kamera liefert kein Bild – verbinde neu")
                            cap.release()
                            cap = None
                            fails = 0
                            time.sleep(1.5)
                        else:
                            time.sleep(0.2)
                        continue
                    fails = 0
                    frame = self._orient(frame)
                    with self.lock:
                        self.frame = frame
                        self.frame_id += 1
                        self.frame_time = time.time()
                    fps = max(1, int(self.get_cfg()["camera"].get("fps", 15)))
                    time.sleep(max(0.0, 1.0 / fps - 0.01))
                except Exception as e:  # noqa: BLE001
                    self.error = f"Kamerafehler: {e}"
                    self.log("err", f"Kamerafehler: {e}")
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:  # noqa: BLE001
                            pass
                    cap = None
                    time.sleep(2)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:  # noqa: BLE001
                    pass

    def _orient(self, frame):
        c = self.get_cfg()["camera"]
        rot = int(c.get("rotate", 0)) % 360
        if rot == 90:
            frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        elif rot == 180:
            frame = cv2.rotate(frame, cv2.ROTATE_180)
        elif rot == 270:
            frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if c.get("flip_h"):
            frame = cv2.flip(frame, 1)
        if c.get("flip_v"):
            frame = cv2.flip(frame, 0)
        return frame

    # ------------------------------------------------------------ Entzerrung
    def _homography(self, cfg):
        cal = cfg["camera"]["calibration"]
        if not cal.get("valid") or len(cal.get("img_points", [])) != 4:
            return None
        s = float(cfg["camera"].get("birdview_px_per_mm", 5))
        key = (str(cal), s, cfg["laser"]["work_w_mm"], cfg["laser"]["work_h_mm"], cfg["laser"]["origin"])
        if key != self._matrix_key:
            src = np.float32(cal["img_points"])
            dst = []
            for mx, my in cal["machine_points"]:
                dx, dy = design_to_machine(float(mx), float(my), cfg)  # Spiegelung ist symmetrisch
                dst.append([dx * s, dy * s])
            self._matrix = cv2.getPerspectiveTransform(src, np.float32(dst))
            self._matrix_key = key
        return self._matrix

    def birdview(self, frame, cfg):
        s = float(cfg["camera"].get("birdview_px_per_mm", 5))
        w = int(round(cfg["laser"]["work_w_mm"] * s))
        h = int(round(cfg["laser"]["work_h_mm"] * s))
        m = self._homography(cfg)
        if m is None:
            # Unkalibriert: Bild nur auf Arbeitsfläche einpassen (nicht maßstabsgetreu)
            return cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        return cv2.warpPerspective(frame, m, (w, h), flags=cv2.INTER_LINEAR, borderValue=(20, 16, 12))

    # ------------------------------------------------------------ Ausgabe
    def jpeg(self, kind="birdview"):
        cfg = self.get_cfg()
        q = int(cfg["camera"].get("jpeg_quality", 80))
        with self.lock:
            frame, fid = self.frame, self.frame_id
        stale = frame is None or time.time() - self.frame_time > 5
        if stale:
            key = ("ph", kind, self.error)
            if key not in self._cache:
                img = _placeholder(self.error or "Warte auf Kamera ...")
                if kind == "birdview":
                    img = self.birdview(img, {**cfg, "camera": {**cfg["camera"], "calibration": {"valid": False}}})
                self._cache[key] = cv2.imencode(".jpg", img)[1].tobytes()
            return self._cache[key], 0
        key = (kind, fid)
        cached = self._cache.get(kind)
        if cached and cached[0] == key:
            return cached[1], fid
        img = self.birdview(frame, cfg) if kind == "birdview" else frame
        data = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()
        self._cache[kind] = (key, data)
        return data, fid

    def mjpeg(self, kind, max_seconds=600):
        last = -1
        end = time.time() + max_seconds   # Stream endet regelmäßig, Client verbindet neu
        while time.time() < end:
            data, fid = self.jpeg(kind)
            if fid != last or fid == 0:
                last = fid
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            time.sleep(0.07 if fid else 1.0)

    def info(self):
        with self.lock:
            shape = None if self.frame is None else [int(self.frame.shape[1]), int(self.frame.shape[0])]
        live = self.frame is not None and time.time() - self.frame_time < 5
        return {"device": self.device, "error": "" if live else self.error, "size": shape,
                "live": live, "restarts": self.restarts}
