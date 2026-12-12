"""Materialtest: Testmuster, das zwei Einstellungen gegeneinander durchprobiert
(z. B. Leistung in den Spalten × Geschwindigkeit in den Zeilen), plus Verlauf der Tests."""

import json
import os
import threading
import time
import uuid

from . import render
from .config import DATA_DIR, DEFAULT_PARAMS, normalize_params

TESTS_PATH = os.path.join(DATA_DIR, "materialtests.json")
MAX_HISTORY = 60
_lock = threading.Lock()

PARAMS = {
    "power": {"label": "Leistung", "unit": "%", "min": 1, "max": 100, "round": 1},
    "speed": {"label": "Geschwindigkeit", "unit": "mm/min", "min": 10, "max": 100000, "round": 10},
    "passes": {"label": "Durchgänge", "unit": "×", "min": 1, "max": 50, "round": 1},
    "lines_per_mm": {"label": "Linien/mm", "unit": "L/mm", "min": 1, "max": 25, "round": 0.5},
}
MAX_STEPS = 10


def make_values(param, vmin, vmax, count):
    meta = PARAMS[param]
    count = max(1, min(MAX_STEPS, int(count)))
    vmin = max(meta["min"], min(meta["max"], float(vmin)))
    vmax = max(meta["min"], min(meta["max"], float(vmax)))
    out = []
    for i in range(count):
        v = vmin if count == 1 else vmin + (vmax - vmin) * i / (count - 1)
        r = meta["round"]
        v = round(round(v / r) * r, 2)
        if param in ("passes", "speed"):
            v = int(v)
        out.append(v)
    # doppelte Werte (z. B. bei Durchgängen) entfernen, Reihenfolge behalten
    seen, uniq = set(), []
    for v in out:
        if v not in seen:
            seen.add(v)
            uniq.append(v)
    return uniq


def fmt_value(param, v):
    if param == "passes":
        return f"{int(v)}×"
    if param == "lines_per_mm":
        return f"{v:g}"
    if param == "speed":
        return f"{int(v)}"
    return f"{v:g}"


def build(p, base_params, font):
    """Erzeugt die Elemente des Testmusters. Rückgabe: elements, cells, bbox (mm, Arbeitsfläche)."""
    xp, yp = p.get("x_param", "power"), p.get("y_param", "speed")
    if xp not in PARAMS or yp not in PARAMS or xp == yp:
        raise ValueError("Spalten und Zeilen müssen zwei verschiedene Einstellungen sein")
    xv = make_values(xp, p.get("x_min", 20), p.get("x_max", 100), p.get("x_count", 5))
    yv = make_values(yp, p.get("y_min", 500), p.get("y_max", 4000), p.get("y_count", 5))
    op = p.get("operation") if p.get("operation") in ("gravur", "schnitt") else base_params.get("operation", "gravur")
    fixed = dict(DEFAULT_PARAMS)
    fixed.update(base_params)
    for k in ("power", "speed", "passes", "lines_per_mm"):
        if p.get("fixed", {}).get(k) not in (None, ""):
            fixed[k] = p["fixed"][k]
    fixed["operation"] = op
    fixed["dither"] = "schwellwert"
    fixed = normalize_params(fixed)

    cell = max(2.0, min(40.0, float(p.get("cell_mm", 6))))
    gap = max(0.5, min(20.0, float(p.get("gap_mm", 2))))
    x0, y0 = float(p.get("x", 10)), float(p.get("y", 10))
    labels = bool(p.get("labels", True))
    th = max(1.2, min(8.0, float(p.get("label_h", 2.2))))
    lab_params = normalize_params({"operation": "gravur", "power": p.get("label_power", 40),
                                   "speed": p.get("label_speed", 2000), "passes": 1, "lines_per_mm": 10,
                                   "dither": "schwellwert", "air": fixed.get("air", False)})
    gid = "materialtest-" + uuid.uuid4().hex[:6]
    els = []

    def text(t, cx, cy, h, max_w=None, anchor="center"):
        el = {"type": "text", "text": t, "font": font, "align": "center", "line_spacing": 1.0, "cx": cx, "cy": cy,
              "h": h, "w": h, "rot": 0, "profile": "eigen", "override": lab_params, "group": gid,
              "name": f"Beschriftung {t}", "role": "label"}
        el["w"] = round(h * render.measure(el), 2)
        if max_w and el["w"] > max_w:
            f = max(max_w / el["w"], min(1.0, 1.6 / el["h"]))  # nie kleiner als 1,6 mm Schrifthöhe
            el["w"], el["h"] = round(el["w"] * f, 2), round(el["h"] * f, 2)
        if anchor == "left":
            el["cx"] = cx + el["w"] / 2
        els.append(el)
        return el

    ylabels = [fmt_value(yp, v) for v in yv]
    left = (max(len(s) for s in ylabels) * th * 0.62 + 2.0) if labels else 0.0
    grid_w = len(xv) * cell + (len(xv) - 1) * gap
    grid_h = len(yv) * cell + (len(yv) - 1) * gap
    title = str(p.get("title") or "").strip()
    title_h = (th + 1.5) if (labels and title) else 0.0
    head_h = (th + 1.5) if labels else 0.0
    gx, gy = x0 + left, y0 + title_h + head_h

    if labels:
        if title:
            text(f"{title}   → {PARAMS[xp]['unit']}   ↓ {PARAMS[yp]['unit']}", x0, y0 + th / 2, th,
                 max_w=left + grid_w, anchor="left")
        for ci, v in enumerate(xv):
            text(fmt_value(xp, v), gx + ci * (cell + gap) + cell / 2, y0 + title_h + th / 2, th, max_w=cell + gap * 0.8)
    cells = []
    for ri, yval in enumerate(yv):
        cy = gy + ri * (cell + gap) + cell / 2
        if labels:
            text(ylabels[ri], x0 + left / 2, cy, th, max_w=left - 0.5)
        for ci, xval in enumerate(xv):
            cx = gx + ci * (cell + gap) + cell / 2
            params = dict(fixed)
            params[xp] = xval
            params[yp] = yval
            params = normalize_params(params)
            els.append({"type": "shape", "shape": "rect", "filled": True, "stroke_mm": 0.3, "cx": round(cx, 3),
                        "cy": round(cy, 3), "w": cell, "h": cell, "rot": 0, "profile": "eigen", "override": params,
                        "group": gid, "role": "cell",
                        "name": f"Test {fmt_value(xp, xval)} / {fmt_value(yp, yval)}"})
            cells.append({"ci": ci, "ri": ri, "x": xval, "y": yval, "cx": cx, "cy": cy, "params": params})
    bbox = [x0, y0, gx + grid_w, gy + grid_h]
    meta = {"x_param": xp, "y_param": yp, "x_values": xv, "y_values": yv, "operation": op, "fixed": fixed,
            "cell_mm": cell, "gap_mm": gap, "bbox": [round(v, 2) for v in bbox],
            "size_mm": [round(bbox[2] - bbox[0], 1), round(bbox[3] - bbox[1], 1)]}
    return els, cells, meta


# ---------------------------------------------------------------- Verlauf
def _load():
    try:
        with open(TESTS_PATH, encoding="utf-8") as f:
            return json.load(f).get("tests", [])
    except (OSError, ValueError):
        return []


def _save(tests):
    tmp = TESTS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"tests": tests[-MAX_HISTORY:]}, f, indent=1, ensure_ascii=False)
    os.replace(tmp, TESTS_PATH)


def history():
    return list(reversed(_load()))


def add(record):
    with _lock:
        tests = _load()
        record = dict(record)
        record["id"] = uuid.uuid4().hex[:10]
        record["date"] = time.strftime("%Y-%m-%d %H:%M")
        record.setdefault("best", None)
        record.setdefault("note", "")
        tests.append(record)
        _save(tests)
        return record


def update(test_id, patch):
    with _lock:
        tests = _load()
        for t in tests:
            if t["id"] == test_id:
                for k in ("best", "note"):
                    if k in patch:
                        t[k] = patch[k]
                _save(tests)
                return t
    raise ValueError("Test nicht gefunden")


def delete(test_id):
    with _lock:
        _save([t for t in _load() if t["id"] != test_id])
