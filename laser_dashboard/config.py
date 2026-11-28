"""Konfiguration, Profile, Arbeitsfläche und Projekte (alles als lesbare JSON-Dateien in data/)."""

import copy
import json
import os
import re
import threading
import time
import uuid

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("LASER_DATA_DIR", os.path.join(BASE_DIR, "data"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
PROJECT_DIR = os.path.join(DATA_DIR, "projekte")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
USER_PROFILES_PATH = os.path.join(DATA_DIR, "profile_eigene.json")
WORKSPACE_PATH = os.path.join(DATA_DIR, "arbeitsflaeche.json")
BUILTIN_PROFILES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profiles_builtin.json")
FONT_DIRS = [os.path.join(BASE_DIR, "fonts"), "/usr/share/fonts", "/usr/local/share/fonts",
             os.path.expanduser("~/.fonts"), os.path.expanduser("~/.local/share/fonts")]

DEFAULT_CONFIG = {
    "web": {"host": "0.0.0.0", "port": 8095},
    "laser": {
        "serial_port": "auto",
        "baudrate": 115200,
        "auto_connect": True,
        "work_w_mm": 110.0,
        "work_h_mm": 110.0,
        "origin": "unten_links",          # unten_links | oben_links
        "s_max": 1000,
        "s_max_auto": True,               # $30 aus der Steuerung übernehmen
        "max_speed": 12000,
        "travel_speed": 6000,
        "jog_speed": 3000,
        "frame_speed": 3000,
        "frame_with_laser": False,
        "frame_power": 1.0,
        "air_assist": False,
        "air_on": "M8",
        "air_off": "M9",
        "overscan_mm": 2.0,
        "status_interval_ms": 250,
        "return_to_origin": False,
    },
    "camera": {
        "device": "auto",
        "width": 1280,
        "height": 720,
        "fps": 15,
        "rotate": 0,
        "flip_h": False,
        "flip_v": False,
        "birdview_px_per_mm": 5,
        "jpeg_quality": 80,
        "calibration": {"img_points": [], "machine_points": [], "valid": False, "image_size": None},
    },
    "update": {"repo": "Scorch1262/Laser-Dashboard-MK1", "branch": "main", "auto_check": True},
    "calibration_marks": {"power": 30.0, "speed": 1000, "size_mm": 4.0, "inset_mm": 10.0},
}

# Standardwerte für alle Laserparameter (Profile ergänzen/überschreiben diese)
DEFAULT_PARAMS = {
    "operation": "gravur",       # gravur | schnitt
    "power": 50.0,               # %
    "power_min": 0.0,            # % (nur Graustufen)
    "speed": 2000,               # mm/min
    "passes": 1,
    "lines_per_mm": 10.0,
    "dither": "schwellwert",     # schwellwert | dithering | graustufen
    "air": False,
}

_lock = threading.RLock()


def ensure_dirs():
    for d in (DATA_DIR, UPLOAD_DIR, PROJECT_DIR):
        os.makedirs(d, exist_ok=True)


def _deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(default)


class Config:
    def __init__(self):
        ensure_dirs()
        self.data = _deep_merge(DEFAULT_CONFIG, _read_json(CONFIG_PATH, {}))
        self.save()

    def get(self):
        with _lock:
            return copy.deepcopy(self.data)

    def update(self, patch):
        with _lock:
            self.data = _deep_merge(self.data, patch)
            self._sanitize()
            self.save()
            return copy.deepcopy(self.data)

    def _sanitize(self):
        l = self.data["laser"]
        l["work_w_mm"] = max(10.0, min(2000.0, float(l["work_w_mm"])))
        l["work_h_mm"] = max(10.0, min(2000.0, float(l["work_h_mm"])))
        l["origin"] = l["origin"] if l["origin"] in ("unten_links", "oben_links") else "unten_links"
        for k in ("max_speed", "travel_speed", "jog_speed", "frame_speed"):
            l[k] = max(10, int(float(l[k])))
        l["frame_power"] = max(0.0, min(5.0, float(l["frame_power"])))
        p = int(self.data["web"]["port"])
        self.data["web"]["port"] = p if 1 <= p <= 65535 else 8095

    def save(self):
        with _lock:
            _write_json(CONFIG_PATH, self.data)


# ---------------------------------------------------------------- Koordinaten

def design_to_machine(x, y, cfg):
    """Arbeitsflächen-Koordinaten (x nach rechts, y nach unten, 0/0 oben links) -> Maschine."""
    l = cfg["laser"]
    if l["origin"] == "oben_links":
        return x, y
    return x, l["work_h_mm"] - y


def machine_to_design(x, y, cfg):
    return design_to_machine(x, y, cfg)  # Spiegelung ist ihre eigene Umkehrung


# ---------------------------------------------------------------- Profile

_slug_re = re.compile(r"[^a-z0-9]+")


def _slug(text):
    t = text.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return _slug_re.sub("-", t).strip("-")[:40] or "profil"


class Profiles:
    def __init__(self):
        self.builtin = _read_json(BUILTIN_PROFILES_PATH, {"profiles": []})["profiles"]
        for p in self.builtin:
            p["builtin"] = True

    def user(self):
        return _read_json(USER_PROFILES_PATH, {"profiles": []}).get("profiles", [])

    def all(self):
        out = [dict(p) for p in self.builtin]
        for p in self.user():
            p = dict(p)
            p["builtin"] = False
            out.append(p)
        return out

    def get(self, pid):
        for p in self.all():
            if p["id"] == pid:
                return p
        return None

    def save_user(self, prof):
        with _lock:
            users = self.user()
            prof = {k: v for k, v in prof.items() if k != "builtin"}
            clean = dict(DEFAULT_PARAMS)
            clean.update({
                "name": str(prof.get("name") or "Neues Profil")[:80],
                "material": str(prof.get("material") or "")[:80],
                "kategorie": str(prof.get("kategorie") or "Eigene Profile")[:40],
                "dicke_mm": prof.get("dicke_mm"),
                "hinweis": str(prof.get("hinweis") or "")[:500],
            })
            for k in DEFAULT_PARAMS:
                if k in prof:
                    clean[k] = prof[k]
            clean = normalize_params(clean, keep_meta=True)
            pid = prof.get("id")
            if not pid or any(b["id"] == pid for b in self.builtin):
                pid = "eigen-" + _slug(clean["name"]) + "-" + uuid.uuid4().hex[:5]
            clean["id"] = pid
            clean["geaendert"] = time.strftime("%Y-%m-%d %H:%M")
            users = [u for u in users if u["id"] != pid] + [clean]
            _write_json(USER_PROFILES_PATH, {"profiles": users})
            return clean

    def delete_user(self, pid):
        with _lock:
            users = [u for u in self.user() if u["id"] != pid]
            _write_json(USER_PROFILES_PATH, {"profiles": users})

    def import_user(self, profiles):
        n = 0
        for p in profiles:
            if isinstance(p, dict) and p.get("name"):
                p = dict(p)
                p.pop("id", None)
                self.save_user(p)
                n += 1
        return n


def normalize_params(p, keep_meta=False):
    out = dict(p) if keep_meta else {}
    def num(key, lo, hi, typ=float):
        try:
            v = typ(float(p.get(key, DEFAULT_PARAMS[key])))
        except (TypeError, ValueError):
            v = DEFAULT_PARAMS[key]
        return max(lo, min(hi, v))
    out["operation"] = p.get("operation") if p.get("operation") in ("gravur", "schnitt") else "gravur"
    out["power"] = num("power", 0.0, 100.0)
    out["power_min"] = num("power_min", 0.0, 100.0)
    out["speed"] = num("speed", 10, 100000, int)
    out["passes"] = num("passes", 1, 50, int)
    out["lines_per_mm"] = num("lines_per_mm", 1.0, 25.0)
    out["dither"] = p.get("dither") if p.get("dither") in ("schwellwert", "dithering", "graustufen") else "schwellwert"
    out["air"] = bool(p.get("air", False))
    return out


# ---------------------------------------------------------------- Arbeitsfläche / Projekte

def load_workspace():
    return _read_json(WORKSPACE_PATH, {"elements": [], "default_profile": "pappel-3-gravur"})


def save_workspace(ws):
    with _lock:
        _write_json(WORKSPACE_PATH, ws)


def _project_path(name):
    safe = re.sub(r"[^\w\- äöüÄÖÜß]", "_", name).strip()[:60] or "projekt"
    return os.path.join(PROJECT_DIR, safe + ".json"), safe


def list_projects():
    out = []
    for fn in sorted(os.listdir(PROJECT_DIR)):
        if fn.endswith(".json"):
            st = os.stat(os.path.join(PROJECT_DIR, fn))
            out.append({"name": fn[:-5], "geaendert": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    return out


def save_project(name, ws):
    path, safe = _project_path(name)
    _write_json(path, ws)
    return safe


def load_project(name):
    path, _ = _project_path(name)
    if not os.path.exists(path):
        return None
    return _read_json(path, None)


def delete_project(name):
    path, _ = _project_path(name)
    if os.path.exists(path):
        os.remove(path)
