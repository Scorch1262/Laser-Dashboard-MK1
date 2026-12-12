"""Elemente (Text, Bild, Form) in Rasterbilder umwandeln – identisch für Vorschau und G-Code."""

import functools
import glob
import io
import os

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from . import qr
from .config import FONT_DIRS, UPLOAD_DIR

try:
    import cairosvg  # optional für SVG
except Exception:  # pragma: no cover
    cairosvg = None

MAX_PIXELS = 4500  # max. Kantenlänge eines gerenderten Elements
KONTUR_RES = 20.0  # px/mm für die Konturerkennung
Image.MAX_IMAGE_PIXELS = 120_000_000
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff") + ((".svg",) if cairosvg else ())


# ---------------------------------------------------------------- Schriften
@functools.lru_cache(maxsize=1)
def _font_index():
    fonts = {}
    for d in FONT_DIRS:
        for ext in ("ttf", "otf", "TTF", "OTF"):
            for p in glob.glob(os.path.join(d, "**", f"*.{ext}"), recursive=True):
                name = os.path.splitext(os.path.basename(p))[0]
                fonts.setdefault(name, p)
    return dict(sorted(fonts.items(), key=lambda kv: kv[0].lower()))


def list_fonts():
    return list(_font_index().keys())


def refresh_fonts():
    _font_index.cache_clear()


def default_font():
    idx = _font_index()
    for pref in ("DejaVuSans-Bold", "DejaVuSans", "LiberationSans-Bold", "LiberationSans", "FreeSansBold"):
        if pref in idx:
            return pref
    return next(iter(idx), None)


def _font_path(name):
    idx = _font_index()
    return idx.get(name) or idx.get(default_font() or "")


# ---------------------------------------------------------------- Quellen
@functools.lru_cache(maxsize=48)
def _text_image(text, font_name, align, spacing):
    path = _font_path(font_name)
    size = 200
    font = ImageFont.truetype(path, size) if path else ImageFont.load_default()
    text = text if text.strip() else " "
    probe = ImageDraw.Draw(Image.new("L", (10, 10)))
    sp = int(size * (float(spacing) - 1.0) + size * 0.15)
    bbox = [int(round(v)) for v in probe.multiline_textbbox((0, 0), text, font=font, spacing=sp, align=align)]
    pad = 4
    w = max(1, bbox[2] - bbox[0] + 2 * pad)
    h = max(1, bbox[3] - bbox[1] + 2 * pad)
    img = Image.new("L", (w, h), 255)
    ImageDraw.Draw(img).multiline_text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=0, spacing=sp, align=align)
    return img


@functools.lru_cache(maxsize=24)
def _file_image(path, mtime):
    if path.lower().endswith(".svg"):
        if cairosvg is None:
            raise ValueError("SVG wird nicht unterstützt (python3-cairosvg fehlt)")
        png = cairosvg.svg2png(url=path, output_width=2400, background_color="white")
        img = Image.open(io.BytesIO(png))
    else:
        img = Image.open(path)
        img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        bg.alpha_composite(img)
        img = bg
    img = img.convert("L")
    if max(img.size) > 3000:
        img.thumbnail((3000, 3000), Image.LANCZOS)
    return img


def upload_path(fname):
    p = os.path.realpath(os.path.join(UPLOAD_DIR, os.path.basename(fname or "")))
    if not p.startswith(os.path.realpath(UPLOAD_DIR)) or not os.path.isfile(p):
        raise FileNotFoundError(f"Bilddatei fehlt: {fname}")
    return p


def source_image(el):
    t = el.get("type")
    if t == "text":
        return _text_image(str(el.get("text", "")), str(el.get("font") or default_font() or ""),
                           el.get("align", "left") if el.get("align") in ("left", "center", "right") else "left",
                           float(el.get("line_spacing", 1.0)))
    if t == "image":
        p = upload_path(el.get("file"))
        return _file_image(p, os.path.getmtime(p))
    return None


@functools.lru_cache(maxsize=32)
def _qr_matrix(text, ecl):
    m, ver = qr.encode(text, ecl)
    return m, ver


def qr_image(el):
    """QR-Code als Bild mit 1 Pixel je Modul (schwarz = wird gelasert)."""
    m, _ = _qr_matrix(qr.payload(el), el.get("qr_ecl", "M"))
    border = max(0, min(10, int(el.get("qr_border", 2))))
    full = np.pad(m, border, constant_values=False)
    if el.get("invert"):
        full = ~full  # für Materialien, die beim Lasern hell werden (Schiefer, eloxiertes Alu …)
    return Image.fromarray(np.where(full, 0, 255).astype(np.uint8), "L")


def qr_info(el):
    m, ver = _qr_matrix(qr.payload(el), el.get("qr_ecl", "M"))
    border = max(0, min(10, int(el.get("qr_border", 2))))
    total = int(m.shape[0]) + 2 * border
    return {"version": ver, "modules": int(m.shape[0]), "total": total,
            "module_mm": round(float(el.get("w", 20)) / total, 3)}


def measure(el):
    """Natürliches Seitenverhältnis (Breite/Höhe) eines Elements."""
    if el.get("type") == "qr":
        qr_image(el)  # prüft den Inhalt (z. B. Text zu lang)
        return 1.0
    img = source_image(el)
    if img is None:
        return 1.0
    return img.width / max(1, img.height)


# ---------------------------------------------------------------- Rendern
def _shape_image(el, wpx, hpx, res, filled_override=None):
    img = Image.new("L", (wpx, hpx), 255)
    d = ImageDraw.Draw(img)
    filled = el.get("filled", False) if filled_override is None else filled_override
    stroke = max(1, int(round(float(el.get("stroke_mm", 0.5)) * res)))
    box = [0, 0, wpx - 1, hpx - 1]
    if el.get("shape") == "ellipse":
        d.ellipse(box, fill=0 if filled else None, outline=0, width=stroke)
    else:
        d.rectangle(box, fill=0 if filled else None, outline=0, width=stroke)
    return img


def _adjust(img, el):
    if el.get("type") != "image":
        return img
    b = float(el.get("brightness", 0))
    c = float(el.get("contrast", 0))
    if b:
        img = ImageEnhance.Brightness(img).enhance(max(0.0, 1.0 + b / 100.0))
    if c:
        img = ImageEnhance.Contrast(img).enhance(max(0.0, 1.0 + c / 100.0))
    if el.get("invert"):
        img = ImageOps.invert(img)
    return img


def render_gray(el, res, rotate=True, for_kontur=False):
    """Element als Graustufenbild (255 = weiß = kein Laser) mit res px/mm.
    Gibt (np.ndarray uint8, x0_mm, y0_mm) zurück – x0/y0 = linke obere Ecke in Arbeitsflächen-mm."""
    w_mm = max(0.1, float(el.get("w", 10)))
    h_mm = max(0.1, float(el.get("h", 10)))
    scale = min(1.0, MAX_PIXELS / max(w_mm * res, h_mm * res))
    res = res * scale
    wpx = max(1, int(round(w_mm * res)))
    hpx = max(1, int(round(h_mm * res)))
    if el.get("type") == "shape":
        img = _shape_image(el, wpx, hpx, res, filled_override=True if for_kontur else None)
    elif el.get("type") == "qr":
        # Module scharfkantig vergrößern (keine Weichzeichnung, sonst schlechter lesbar)
        src = qr_image(el)
        if el.get("mirror"):
            src = ImageOps.mirror(src)
        img = src.resize((wpx, hpx), Image.NEAREST)
    else:
        src = source_image(el)
        if el.get("mirror"):
            src = ImageOps.mirror(src)
        img = src.resize((wpx, hpx), Image.LANCZOS)
        img = _adjust(img, el)
    rot = float(el.get("rot", 0)) % 360
    if rotate and rot:
        img = img.rotate(-rot, resample=Image.BICUBIC, expand=True, fillcolor=255)
    arr = np.asarray(img, dtype=np.uint8)
    cx, cy = float(el.get("cx", 0)), float(el.get("cy", 0))
    x0 = cx - arr.shape[1] / (2 * res)
    y0 = cy - arr.shape[0] / (2 * res)
    return arr, x0, y0, res


def burn_values(gray, params, el=None):
    """Graustufen -> Laserintensität 0..255 je Pixel (255 = volle Profil-Leistung)."""
    mode = params.get("dither", "schwellwert")
    thr = int((el or {}).get("threshold", 128))
    if (el or {}).get("type") != "image":
        mode = "schwellwert"  # Text und Formen sind immer schwarz/weiß
    if mode == "dithering":
        bw = np.asarray(Image.fromarray(gray).convert("1"), dtype=np.uint8)  # Floyd-Steinberg
        return np.where(bw == 0, 255, 0).astype(np.uint8)
    if mode == "graustufen":
        v = 255 - gray.astype(np.int16)
        v[v < 6] = 0
        return v.astype(np.uint8)
    return np.where(gray < thr, 255, 0).astype(np.uint8)


def contours(el):
    """Konturen eines Elements als Liste von Punktlisten in Arbeitsflächen-mm."""
    gray, x0, y0, res = render_gray(el, KONTUR_RES, rotate=True, for_kontur=True)
    thr = int(el.get("threshold", 128)) if el.get("type") == "image" else 128
    mask = np.where(gray < thr, 255, 0).astype(np.uint8)
    mask = cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0)
    found, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    out = []
    for c in found:
        if cv2.contourArea(c) < 2.0 and len(c) < 6:
            continue
        c = cv2.approxPolyDP(c, 0.6, True).reshape(-1, 2)
        if len(c) < 2:
            continue
        pts = [(x0 + (px - 1 + 0.5) / res, y0 + (py - 1 + 0.5) / res) for px, py in c]
        area = abs(cv2.contourArea(c.astype(np.float32))) / (res * res)
        out.append((area, pts))
    out.sort(key=lambda a: a[0])  # kleine (innere) Konturen zuerst schneiden
    return [p for _, p in out]


# ---------------------------------------------------------------- Vorschau
AMBER = (255, 176, 0)
TEAL = (45, 212, 191)


def preview_png(el, params):
    """Vorschaubild (unrotiert, transparent) so wie der Laser es ausführt."""
    if params["operation"] == "schnitt":
        res = 10.0
        el2 = dict(el, rot=0, cx=float(el.get("w", 10)) / 2, cy=float(el.get("h", 10)) / 2)
        gray, x0, y0, res = render_gray(el2, res, rotate=False, for_kontur=True)
        thr = int(el.get("threshold", 128)) if el.get("type") == "image" else 128
        mask = np.where(gray < thr, 255, 0).astype(np.uint8)
        found, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        rgba = np.zeros((gray.shape[0], gray.shape[1], 4), np.uint8)
        cv2.drawContours(rgba, found, -1, (*TEAL, 255), max(1, int(res / 6)), cv2.LINE_AA)
    else:
        res = float(params.get("lines_per_mm", 10))
        long_mm = max(float(el.get("w", 10)), float(el.get("h", 10)))
        if params.get("dither") != "dithering" or el.get("type") != "image":
            res = max(res, 600.0 / long_mm)  # schärfere Anzeige, Ergebnis bleibt gleich
        long_edge = long_mm * res
        if long_edge > 1400:
            res = res * 1400 / long_edge
        gray, _, _, _ = render_gray(dict(el, rot=0), res, rotate=False)
        v = burn_values(gray, params, el)
        rgba = np.zeros((v.shape[0], v.shape[1], 4), np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = AMBER
        rgba[..., 3] = v
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=False, compress_level=3)
    return buf.getvalue()
