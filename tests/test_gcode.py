"""Schnelltests ohne Hardware:  python3 -m pytest tests  (oder python3 tests/test_gcode.py)"""

import os
import sys
import tempfile

os.environ.setdefault("LASER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from laser_dashboard import gcode, render  # noqa: E402
from laser_dashboard.config import Config, Profiles  # noqa: E402


def _ws():
    return {"default_profile": "pappel-3-gravur", "elements": [
        {"type": "text", "text": "Test ÄÖÜ", "font": render.default_font(), "cx": 50, "cy": 30, "w": 40, "h": 10, "rot": 20},
        {"type": "shape", "shape": "rect", "filled": False, "stroke_mm": 0.5, "cx": 50, "cy": 70, "w": 40, "h": 20,
         "rot": 0, "profile": "pappel-3-schnitt"},
    ]}


def test_build_job():
    cfg = Config().get()
    lines, stats = gcode.build_job(_ws(), cfg, Profiles(), 1000)
    assert stats["lines"] > 100 and stats["estimate_s"] > 0
    assert any(l.startswith("M4") for l in lines)
    assert lines[-2].startswith("M5") or "M5 S0" in lines
    # Schnitt kommt nach der Gravur
    ops = [e["operation"] for e in stats["elements"]]
    assert ops == ["gravur", "schnitt"]
    for l in lines:
        for part in ("X", "Y"):
            if l.startswith(("G0", "G1")) and part in l:
                val = float(l.split(part)[1].split("S")[0].split("F")[0].split("Y")[0])
                assert -0.01 <= val <= 110.01


def test_out_of_bounds():
    cfg = Config().get()
    ws = _ws()
    ws["elements"][0]["cx"] = 200
    try:
        gcode.build_job(ws, cfg, Profiles(), 1000)
    except ValueError as e:
        assert "Außerhalb" in str(e)
    else:
        raise AssertionError("Fehler erwartet")


def test_profiles_valid():
    ps = Profiles().all()
    ids = [p["id"] for p in ps]
    assert len(ids) == len(set(ids))
    for p in ps:
        assert 0 < p["power"] <= 100 and p["speed"] > 0 and p["passes"] >= 1
    assert sum(1 for p in ps if p["kategorie"] == "3D-Druck (PLA)") >= 10


def test_job_builder_process():
    from laser_dashboard.jobs import JobBuilder
    b = JobBuilder()
    cfg = Config().get()
    plist = Profiles().all()
    lines, stats = b.build(_ws(), cfg, plist, 1000, "A")
    lines2, _ = b.build(_ws(), cfg, plist, 1000, "B")  # aus dem Zwischenspeicher
    assert len(lines) == len(lines2) and lines2[0].startswith("; B")
    b.shutdown()


def test_materialtest():
    from laser_dashboard import materialtest
    els, cells, meta = materialtest.build({"x_param": "power", "x_min": 10, "x_max": 50, "x_count": 5,
                                          "y_param": "speed", "y_min": 1000, "y_max": 4000, "y_count": 4,
                                          "title": "Test", "x": 5, "y": 5}, {}, render.default_font())
    assert len(cells) == 20 and meta["x_values"] == [10, 20, 30, 40, 50]
    assert cells[-1]["params"]["power"] == 50 and cells[-1]["params"]["speed"] == 4000
    lines, stats = gcode.build_job({"elements": els, "default_profile": ""}, Config().get(), Profiles(), 1000)
    assert stats["lines"] > 100
    assert materialtest.make_values("passes", 1, 4, 8) == [1, 2, 3, 4]
    rec = materialtest.add({"title": "T", "x_values": [1], "y_values": [2]})
    materialtest.update(rec["id"], {"best": [0, 0]})
    assert materialtest.history()[0]["best"] == [0, 0]


def test_qr():
    import cv2
    import numpy as np
    from laser_dashboard import qr
    det = cv2.QRCodeDetector()
    for text, ecl in (("https://example.com/werkstatt?id=4711", "M"), ("Grüße aus der Werkstatt", "Q"), ("1", "H")):
        m, ver = qr.encode(text, ecl)
        img = np.where(np.pad(m, 4, constant_values=False), 0, 255).astype(np.uint8)
        img = cv2.resize(img, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
        assert det.detectAndDecode(img)[0] == text
    el = {"type": "qr", "qr_mode": "wifi", "wifi_ssid": "Netz;1", "wifi_pw": "a:b", "wifi_enc": "WPA"}
    assert qr.payload(el) == "WIFI:T:WPA;S:Netz\\;1;P:a\\:b;;"
    el = {"type": "qr", "text": "Test", "w": 20, "h": 20, "cx": 50, "cy": 50, "rot": 0}
    lines, stats = gcode.build_job({"elements": [el], "default_profile": "pappel-3-gravur"}, Config().get(), Profiles(), 1000)
    assert stats["lines"] > 50
    try:
        qr.encode("x" * 3000, "H")
    except ValueError:
        pass
    else:
        raise AssertionError("Fehler bei zu langem Text erwartet")


if __name__ == "__main__":
    test_build_job()
    test_out_of_bounds()
    test_profiles_valid()
    test_job_builder_process()
    test_materialtest()
    test_qr()
    print("Alle Tests bestanden")
