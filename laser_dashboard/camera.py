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
        self._reopen = threading.Event()
        self._stop = threading.Event()
        self._cache = {}
        self._matrix = None
        self._matrix_key = None
        self.thread = threading.Thread(target=self._loop, daemon=True, name="camera")

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()
        self.thread.join(timeout=2)
        self._release()

    def reconfigure(self):
        self._reopen.set()

    # ------------------------------------------------------------ Aufnahme
    def _release(self):
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
        self.cap = None

    def _pick_device(self, wanted):
        if wanted and wanted != "auto":
            return wanted
        for d in list_video_devices():
            cap = cv2.VideoCapture(d["device"], cv2.CAP_V4L2)
            ok = cap.isOpened() and cap.read()[0]
            cap.release()
            if ok:
                return d["device"]
        return None

    def _open(self):
        c = self.get_cfg()["camera"]
        fake = os.environ.get("LASER_FAKE_CAMERA")  # Testbild statt Kamera (Entwicklung/Simulator)
        if fake:
            img = cv2.imread(fake)
            if img is None:
                self.error = f"Testbild {fake} nicht lesbar"
                return False
            self.cap = _StillCapture(img)
            self.device = "Testbild"
            self.error = ""
            return True
        dev = self._pick_device(c.get("device", "auto"))
        if not dev:
            self.error = "Keine Kamera gefunden"
            return False
        cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        if not cap.isOpened():
            self.error = f"Kamera {dev} lässt sich nicht öffnen"
            return False
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(c.get("width", 1280)))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(c.get("height", 720)))
        cap.set(cv2.CAP_PROP_FPS, int(c.get("fps", 15)))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.cap = cap
        self.device = dev
        self.error = ""
        return True

    def _loop(self):
        while not self._stop.is_set():
            if self._reopen.is_set():
                self._reopen.clear()
                self._release()
            if self.cap is None:
                if not self._open():
                    time.sleep(3)
                    continue
            ok, frame = self.cap.read()
            if not ok or frame is None:
                self.error = "Kamera liefert kein Bild"
                self._release()
                time.sleep(2)
                continue
            frame = self._orient(frame)
            with self.lock:
                self.frame = frame
                self.frame_id += 1
                self.frame_time = time.time()
            fps = max(1, int(self.get_cfg()["camera"].get("fps", 15)))
            time.sleep(max(0.0, 1.0 / fps - 0.01))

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

    def mjpeg(self, kind):
        last = -1
        while True:
            data, fid = self.jpeg(kind)
            if fid != last or fid == 0:
                last = fid
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n")
            time.sleep(0.07 if fid else 1.0)

    def info(self):
        with self.lock:
            shape = None if self.frame is None else [int(self.frame.shape[1]), int(self.frame.shape[0])]
        return {"device": self.device, "error": self.error, "size": shape,
                "live": self.frame is not None and time.time() - self.frame_time < 5}
