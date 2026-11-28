"""G-Code-Erzeugung für GRBL-Laser (Laser-Modus $32=1, M4 dynamische Leistung)."""

import math
import time

import numpy as np

from . import __version__, render
from .config import DEFAULT_PARAMS, design_to_machine, normalize_params


def fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


class Emitter:
    """Sammelt G-Code-Zeilen und schätzt die Laufzeit."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lines = []
        self.x = 0.0
        self.y = 0.0
        self.time_s = 0.0
        self.rapid = float(cfg["laser"]["travel_speed"])
        self.feed = None
        self.max_speed = float(cfg["laser"]["max_speed"])

    def raw(self, line):
        self.lines.append(line)

    def _t(self, x, y, f):
        d = math.hypot(x - self.x, y - self.y)
        if d > 0 and f > 0:
            self.time_s += d / (f / 60.0) + 0.004  # kleiner Zuschlag für Beschleunigung
        self.x, self.y = x, y

    def g0(self, x, y):
        self.lines.append(f"G0X{fmt(x)}Y{fmt(y)}")
        self._t(x, y, self.rapid)

    def g1(self, x=None, y=None, s=None, f=None):
        parts = ["G1"]
        nx = self.x if x is None else x
        ny = self.y if y is None else y
        if x is not None:
            parts.append(f"X{fmt(x)}")
        if y is not None:
            parts.append(f"Y{fmt(y)}")
        if s is not None:
            parts.append(f"S{int(s)}")
        if f is not None and f != self.feed:
            f = min(f, self.max_speed)
            parts.append(f"F{int(f)}")
            self.feed = f
        self.lines.append("".join(parts))
        self._t(nx, ny, self.feed or self.rapid)


def resolve_params(el, ws, profiles):
    pid = el.get("profile") or ws.get("default_profile")
    base = dict(DEFAULT_PARAMS)
    prof = profiles.get(pid) if pid and pid != "eigen" else None
    if prof:
        base.update({k: prof[k] for k in DEFAULT_PARAMS if k in prof})
    if pid == "eigen" or el.get("override"):
        base.update(el.get("override") or {})
    if el.get("operation") in ("gravur", "schnitt"):
        base["operation"] = el["operation"]
    return normalize_params(base), (prof["name"] if prof else "Eigene Werte")


def element_bbox(el):
    w, h = float(el.get("w", 0)), float(el.get("h", 0))
    cx, cy = float(el.get("cx", 0)), float(el.get("cy", 0))
    a = math.radians(float(el.get("rot", 0)))
    ca, sa = abs(math.cos(a)), abs(math.sin(a))
    bw, bh = w * ca + h * sa, w * sa + h * ca
    return cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2


def check_bounds(elements, cfg, tol=0.5):
    W, H = cfg["laser"]["work_w_mm"], cfg["laser"]["work_h_mm"]
    bad = []
    for el in elements:
        x0, y0, x1, y1 = element_bbox(el)
        if x0 < -tol or y0 < -tol or x1 > W + tol or y1 > H + tol:
            bad.append(el.get("name") or el.get("type"))
    return bad


def _raster(em, el, params, cfg, s_max):
    res = float(params["lines_per_mm"])
    gray, x0, y0, res = render.render_gray(el, res, rotate=True)
    vals = render.burn_values(gray, params, el).astype(np.float32)
    pmax = s_max * params["power"] / 100.0
    pmin = s_max * params["power_min"] / 100.0 if params["dither"] == "graustufen" else 0.0
    svals = np.where(vals > 0, pmin + vals / 255.0 * (pmax - pmin), 0)
    svals = np.round(svals).astype(np.int32)
    W = cfg["laser"]["work_w_mm"]
    over = float(cfg["laser"].get("overscan_mm", 2.0))
    speed = params["speed"]
    rows = svals.shape[0]
    direction = 1
    for p in range(params["passes"]):
        em.raw(f"; Gravur Durchgang {p + 1}/{params['passes']}")
        for j in range(rows):
            row = svals[j]
            nz = np.flatnonzero(row)
            if nz.size == 0:
                continue
            a, b = int(nz[0]), int(nz[-1])
            seg = row[a:b + 1]
            cut = np.flatnonzero(np.diff(seg)) + 1
            starts = np.concatenate(([0], cut))
            ends = np.concatenate((cut, [len(seg)]))
            yd = y0 + (j + 0.5) / res
            _, my = design_to_machine(0, yd, cfg)
            xe = lambda i: x0 + i / res  # noqa: E731  Kante des Pixels i
            if direction > 0:
                xs, xend = xe(a), xe(b + 1)
                em.g0(max(0.0, xs - over), my)
                em.g1(x=xs, s=0, f=speed)
                for st, en in zip(starts, ends):
                    em.g1(x=xe(a + en), s=int(seg[st]))
                em.g1(x=min(W, xend + over), s=0)
            else:
                xs, xend = xe(b + 1), xe(a)
                em.g0(min(W, xs + over), my)
                em.g1(x=xs, s=0, f=speed)
                for st, en in zip(starts[::-1], ends[::-1]):
                    em.g1(x=xe(a + st), s=int(seg[st]))
                em.g1(x=max(0.0, xend - over), s=0)
            direction = -direction


def _vector(em, el, params, cfg, s_max):
    paths = render.contours(el)
    s = int(round(s_max * params["power"] / 100.0))
    for p in range(params["passes"]):
        em.raw(f"; Kontur Durchgang {p + 1}/{params['passes']}")
        for pts in paths:
            mpts = [design_to_machine(x, y, cfg) for x, y in pts]
            em.g0(*mpts[0])
            first = True
            for x, y in mpts[1:] + [mpts[0]]:
                em.g1(x=x, y=y, s=s if first else None, f=params["speed"])
                first = False
            em.g1(s=0)
    return len(paths)


def build_job(ws, cfg, profiles, s_max, name="Auftrag"):
    elements = [e for e in ws.get("elements", []) if e.get("visible", True) and not e.get("locked_out")]
    if not elements:
        raise ValueError("Keine (sichtbaren) Elemente auf der Arbeitsfläche")
    bad = check_bounds(elements, cfg)
    if bad:
        raise ValueError("Außerhalb der Arbeitsfläche: " + ", ".join(bad))
    resolved = [(el, *resolve_params(el, ws, profiles)) for el in elements]
    # Gravuren zuerst, Schnitte zuletzt (damit sich das Teil nicht vorher löst)
    resolved.sort(key=lambda r: 0 if r[1]["operation"] == "gravur" else 1)
    l = cfg["laser"]
    em = Emitter(cfg)
    em.raw(f"; {name} – erzeugt von Laser-Dashboard-MK1 v{__version__} am {time.strftime('%Y-%m-%d %H:%M')}")
    em.raw(f"; Arbeitsfläche {fmt(l['work_w_mm'])} x {fmt(l['work_h_mm'])} mm, S-Max {int(s_max)}")
    em.raw("G21")
    em.raw("G90")
    em.raw("M5")
    any_air = l.get("air_assist") and any(r[1]["air"] for r in resolved)
    summary = []
    for el, params, pname in resolved:
        label = el.get("name") or el.get("type")
        em.raw(f"; --- {label}: {pname} ({params['operation']}, {fmt(params['power'])} %, "
               f"{params['speed']} mm/min, {params['passes']}x)")
        if l.get("air_assist"):
            em.raw(l["air_on"] if params["air"] else l["air_off"])
        em.raw("M4 S0")
        t0 = em.time_s
        if params["operation"] == "schnitt":
            n = _vector(em, el, params, cfg, s_max)
            info = f"{n} Konturen"
        else:
            _raster(em, el, params, cfg, s_max)
            info = f"{fmt(params['lines_per_mm'])} Linien/mm"
        em.raw("M5")
        summary.append({"name": label, "profile": pname, "operation": params["operation"], "info": info,
                        "time_s": round(em.time_s - t0)})
    em.raw("M5 S0")
    if any_air:
        em.raw(l["air_off"])
    if l.get("return_to_origin"):
        em.g0(0, 0)
    em.raw("; Ende")
    return em.lines, {"lines": len(em.lines), "estimate_s": round(em.time_s), "elements": summary}


def frame_gcode(ws, cfg, s_max):
    elements = [e for e in ws.get("elements", []) if e.get("visible", True)]
    if not elements:
        raise ValueError("Keine Elemente auf der Arbeitsfläche")
    W, H = cfg["laser"]["work_w_mm"], cfg["laser"]["work_h_mm"]
    boxes = [element_bbox(e) for e in elements]
    x0 = max(0.0, min(b[0] for b in boxes))
    y0 = max(0.0, min(b[1] for b in boxes))
    x1 = min(W, max(b[2] for b in boxes))
    y1 = min(H, max(b[3] for b in boxes))
    l = cfg["laser"]
    f = l["frame_speed"]
    pts = [design_to_machine(x, y, cfg) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
    lines = ["G21", "G90", "M5"]
    lines.append(f"G0X{fmt(pts[0][0])}Y{fmt(pts[0][1])}")
    if l.get("frame_with_laser"):
        s = int(round(s_max * float(l["frame_power"]) / 100.0))
        lines.append(f"M4 S{s}")
        for x, y in pts[1:]:
            lines.append(f"G1X{fmt(x)}Y{fmt(y)}S{s}F{int(f)}")
    else:
        for x, y in pts[1:]:
            lines.append(f"G1X{fmt(x)}Y{fmt(y)}S0F{int(f)}")
    lines.append("M5 S0")
    return lines, [x0, y0, x1, y1]


def calibration_marks_gcode(cfg, s_max):
    """Vier Kreuze nahe der Ecken lasern – diese werden danach im Kamerabild angeklickt."""
    l = cfg["laser"]
    m = cfg["calibration_marks"]
    W, H = l["work_w_mm"], l["work_h_mm"]
    i = float(m["inset_mm"])
    half = float(m["size_mm"]) / 2
    s = int(round(s_max * float(m["power"]) / 100.0))
    pts = [(i, i), (W - i, i), (W - i, H - i), (i, H - i)]  # Maschinenkoordinaten
    lines = ["G21", "G90", "M5", "M4 S0"]
    for x, y in pts:
        lines += [f"G0X{fmt(x - half)}Y{fmt(y)}", f"G1X{fmt(x + half)}Y{fmt(y)}S{s}F{int(m['speed'])}", "G1S0",
                  f"G0X{fmt(x)}Y{fmt(y - half)}", f"G1X{fmt(x)}Y{fmt(y + half)}S{s}", "G1S0"]
    lines += ["M5 S0"]
    return lines, [list(p) for p in pts]


def testgrid_elements(p, font):
    """Material-Testraster als normale Elemente (Leistung in Spalten, Geschwindigkeit in Zeilen)."""
    powers = [float(x) for x in p.get("powers", [20, 40, 60, 80, 100])][:12]
    speeds = [int(x) for x in p.get("speeds", [500, 1000, 2000, 3000, 4000])][:12]
    cell = float(p.get("cell_mm", 5))
    gap = float(p.get("gap_mm", 2))
    x = float(p.get("x", 10))
    y = float(p.get("y", 10))
    op = p.get("operation", "gravur") if p.get("operation") in ("gravur", "schnitt") else "gravur"
    lpm = float(p.get("lines_per_mm", 10))
    passes = int(p.get("passes", 1))
    lab = {"operation": "gravur", "power": float(p.get("label_power", 40)), "speed": int(p.get("label_speed", 2000)),
           "passes": 1, "lines_per_mm": 10, "dither": "schwellwert"}
    th = float(p.get("label_h", 2.2))
    left = 12.0
    top = th + 2
    els = []
    gid = "testraster-" + str(int(time.time()))
    def text(t, cx, cy, h):
        els.append({"type": "text", "text": t, "font": font, "align": "center", "line_spacing": 1.0,
                    "cx": cx, "cy": cy, "h": h, "w": h * max(1, len(t)) * 0.62, "rot": 0, "profile": "eigen",
                    "override": lab, "name": f"Beschriftung {t}", "group": gid, "auto_width": True})
    text("F / %", x + left / 2, y + top / 2, th * 0.8)
    for ci, pw in enumerate(powers):
        cx = x + left + ci * (cell + gap) + cell / 2
        text(f"{pw:g}", cx, y + top / 2, th)
    for ri, sp in enumerate(speeds):
        cy = y + top + ri * (cell + gap) + cell / 2
        text(f"{sp}", x + left / 2, cy, th)
        for ci, pw in enumerate(powers):
            cx = x + left + ci * (cell + gap) + cell / 2
            els.append({"type": "shape", "shape": "rect", "filled": True, "stroke_mm": 0.3, "cx": cx, "cy": cy,
                        "w": cell, "h": cell, "rot": 0, "profile": "eigen", "name": f"Test {pw:g}% {sp}",
                        "override": {"operation": op, "power": pw, "speed": sp, "passes": passes,
                                     "lines_per_mm": lpm, "dither": "schwellwert"}, "group": gid})
    return els
