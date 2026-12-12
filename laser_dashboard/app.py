"""Flask-Webserver: Weboberfläche, REST-API und Kamera-Streams."""

import io
import json
import os
import sys
import threading
import time
import uuid

from flask import Flask, Response, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.serving import WSGIRequestHandler

from . import APP_NAME, __version__, gcode, materialtest, render
from .camera import Camera, list_video_devices
from .config import (DEFAULT_PARAMS, UPLOAD_DIR, Config, Profiles, delete_project, design_to_machine, list_projects,
                     load_project, load_workspace, machine_to_design, save_project, save_workspace)
from .grbl import GrblController, list_serial_ports
from .jobs import JobBuilder
from .sysinfo import SysMonitor
from .updater import Updater

app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024 * 1024
app.json.ensure_ascii = False

CFG = Config()
PROFILES = Profiles()
LASER = GrblController(CFG.get)
CAMERA = Camera(CFG.get)
BUILDER = JobBuilder()
SYSMON = SysMonitor(LASER.log)
CAMERA.log = LASER.log
PREP = {"active": False, "name": "", "since": 0, "error": "", "cancel": False}


class ApiError(Exception):
    pass


@app.errorhandler(ApiError)
@app.errorhandler(RuntimeError)
@app.errorhandler(ValueError)
@app.errorhandler(FileNotFoundError)
def _api_error(e):
    return jsonify({"ok": False, "error": str(e)}), 400


@app.errorhandler(Exception)
def _unexpected(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    app.logger.exception("Unerwarteter Fehler")
    return jsonify({"ok": False, "error": f"Interner Fehler: {type(e).__name__}: {e}"}), 500


def body():
    return request.get_json(silent=True) or {}


def ok(**kw):
    return jsonify({"ok": True, **kw})


# ---------------------------------------------------------------- Seiten
@app.route("/")
def index():
    return render_template("index.html", version=__version__, app_name=APP_NAME)


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(app.static_folder, "favicon.svg", mimetype="image/svg+xml")


# iOS fragt diese Adressen beim "Zum Home-Bildschirm" teils direkt ab
@app.route("/apple-touch-icon.png")
@app.route("/apple-touch-icon-precomposed.png")
@app.route("/apple-touch-icon-180x180.png")
@app.route("/apple-touch-icon-180x180-precomposed.png")
def apple_touch_icon():
    return send_from_directory(os.path.join(app.static_folder, "icons"), "apple-touch-icon.png", mimetype="image/png")


@app.route("/manifest.webmanifest")
def manifest():
    v = __version__
    data = {
        "name": "Laser-Dashboard MK1", "short_name": "Laser MK1", "id": "/", "start_url": "/", "scope": "/",
        "display": "standalone", "background_color": "#070a0d", "theme_color": "#0a0f13", "lang": "de",
        "description": "Lasergravierer mit BirdView-Kamera steuern",
        "icons": [
            {"src": f"/static/icons/icon-192.png?v={v}", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": f"/static/icons/icon-512.png?v={v}", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": f"/static/icons/icon-maskable-512.png?v={v}", "sizes": "512x512", "type": "image/png",
             "purpose": "maskable"},
            {"src": f"/static/icons/apple-touch-icon.png?v={v}", "sizes": "180x180", "type": "image/png"},
        ],
    }
    return Response(json.dumps(data, ensure_ascii=False), mimetype="application/manifest+json")


# ---------------------------------------------------------------- Status / Konfiguration
@app.route("/api/state")
def api_state():
    cfg = CFG.get()
    li = LASER.info()
    w = li["status"]["wpos"]
    li["head_design"] = list(machine_to_design(w[0], w[1], cfg))
    return jsonify({"version": __version__, "laser": li, "camera": CAMERA.info(),
                    "calibrated": bool(cfg["camera"]["calibration"].get("valid")),
                    "console_seq": LASER.console_seq, "time": time.time(),
                    "update_available": UPDATER.is_available(), "update_latest": UPDATER.latest,
                    "prep": {k: PREP[k] for k in ("active", "name", "since", "error")},
                    "system": SYSMON.info()})


@app.route("/api/config", methods=["GET", "POST"])
def api_config():
    if request.method == "POST":
        patch = body()
        old = CFG.get()
        new = CFG.update(patch)
        if "camera" in patch:
            if any(patch["camera"].get(k) is not None and patch["camera"].get(k) != old["camera"].get(k)
                   for k in ("device", "width", "height", "fps")):
                CAMERA.reconfigure()
        restart = new["web"]["port"] != old["web"]["port"]
        return ok(config=new, restart_needed=restart)
    return jsonify(CFG.get())


@app.route("/api/devices")
def api_devices():
    return jsonify({"serial": list_serial_ports(), "video": list_video_devices()})


def restart_program(delay=0.8):
    time.sleep(delay)
    try:
        LASER.disconnect()
        CAMERA.stop()
        BUILDER.shutdown()
    finally:
        os.execv(sys.executable, [sys.executable] + sys.argv)


UPDATER = Updater(CFG.get, lambda: restart_program(2.0))


@app.route("/api/restart", methods=["POST"])
def api_restart():
    if LASER.busy():
        raise ApiError("Während eines Auftrags nicht möglich")
    threading.Thread(target=restart_program, daemon=True).start()
    return ok(message="Neustart …")


# ---------------------------------------------------------------- Software-Update
@app.route("/api/update")
def api_update_info():
    return jsonify(UPDATER.info())


@app.route("/api/update/check", methods=["POST"])
def api_update_check():
    return ok(info=UPDATER.check())


def _update_allowed():
    if LASER.busy():
        raise ApiError("Während eines Auftrags kann nicht aktualisiert werden")


@app.route("/api/update/install", methods=["POST"])
def api_update_install():
    _update_allowed()
    UPDATER.start("update")
    return ok()


@app.route("/api/update/rollback", methods=["POST"])
def api_update_rollback():
    _update_allowed()
    UPDATER.start("rollback", body().get("file"))
    return ok()


# ---------------------------------------------------------------- Laser
@app.route("/api/laser/connect", methods=["POST"])
def api_connect():
    port = body().get("port") or None
    return ok(port=LASER.connect(port))


@app.route("/api/laser/disconnect", methods=["POST"])
def api_disconnect():
    LASER.disconnect()
    return ok()


@app.route("/api/laser/command", methods=["POST"])
def api_command():
    cmd = str(body().get("cmd", "")).strip()
    if not cmd:
        raise ApiError("Kein Befehl")
    rt = {"?": b"?", "!": b"!", "~": b"~", "ctrl-x": b"\x18"}
    if cmd in rt:
        LASER.realtime(rt[cmd])
        LASER.log("tx", cmd)
    else:
        if LASER.busy():
            raise ApiError("Während eines Auftrags sind nur Echtzeitbefehle (!, ~, ?) erlaubt")
        LASER.send(cmd)
    return ok()


@app.route("/api/laser/action", methods=["POST"])
def api_action():
    a = body().get("action")
    if a == "pause":
        LASER.pause()
    elif a == "resume":
        LASER.resume()
    elif a == "stop":
        if PREP["active"]:
            PREP["cancel"] = True
        if LASER.connected:
            LASER.stop()
    elif a == "home":
        LASER.send("$H")
    elif a == "unlock":
        LASER.send("$X")
    elif a == "set_origin":
        LASER.send("G10 L20 P1 X0 Y0")
    elif a == "clear_origin":
        LASER.send("G10 L2 P1 X0 Y0")
    elif a == "goto_origin":
        LASER.jog_to(0, 0, CFG.get()["laser"]["jog_speed"])
    elif a == "jog_cancel":
        LASER.jog_cancel()
    elif a == "laser_mode":
        LASER.send("$32=1")
        LASER.send("$$")
    elif a == "air_on":
        LASER.send(CFG.get()["laser"]["air_on"])
    elif a == "air_off":
        LASER.send(CFG.get()["laser"]["air_off"])
    else:
        raise ApiError(f"Unbekannte Aktion {a}")
    return ok()


@app.route("/api/laser/jog", methods=["POST"])
def api_jog():
    b = body()
    cfg = CFG.get()
    feed = float(b.get("feed") or cfg["laser"]["jog_speed"])
    LASER.jog(float(b.get("dx", 0)), float(b.get("dy", 0)), feed)
    return ok()


@app.route("/api/laser/goto", methods=["POST"])
def api_goto():
    b = body()
    cfg = CFG.get()
    x, y = float(b["x"]), float(b["y"])
    W, H = cfg["laser"]["work_w_mm"], cfg["laser"]["work_h_mm"]
    x, y = max(0.0, min(W, x)), max(0.0, min(H, y))
    mx, my = design_to_machine(x, y, cfg)
    LASER.jog_to(mx, my, cfg["laser"]["jog_speed"])
    return ok()


@app.route("/api/console")
def api_console():
    return jsonify(LASER.console_since(int(request.args.get("since", 0))))


@app.route("/api/grbl_settings")
def api_grbl_settings():
    return jsonify({"settings": LASER.settings, "version": LASER.version})


# ---------------------------------------------------------------- Aufträge
def _ws_from_request():
    b = body()
    ws = b.get("workspace") or load_workspace()
    return ws, (b.get("name") or "Auftrag")


def _build(ws, name):
    """G-Code im Arbeitsprozess berechnen (blockiert den Webserver nicht)."""
    return BUILDER.build(ws, CFG.get(), PROFILES.all(), LASER.s_max(), name)


@app.route("/api/job/estimate", methods=["POST"])
def api_estimate():
    ws, name = _ws_from_request()
    _, stats = _build(ws, name)
    return ok(stats=stats)


def _prepare_and_start(ws, name):
    try:
        lines, stats = _build(ws, name)
        if PREP["cancel"]:
            LASER.log("sys", f"Auftrag {name} vor dem Start abgebrochen")
            return
        LASER.start_job([ln for ln in lines if not ln.startswith(";")], name, stats["estimate_s"])
    except Exception as e:  # noqa: BLE001
        PREP["error"] = str(e)
        LASER.log("err", f"Auftrag {name} konnte nicht gestartet werden: {e}")
    finally:
        PREP["active"] = False


@app.route("/api/job/start", methods=["POST"])
def api_job_start():
    ws, name = _ws_from_request()
    if PREP["active"]:
        raise ApiError("Ein Auftrag wird bereits vorbereitet")
    LASER.require()
    if LASER.busy():
        raise ApiError("Es läuft bereits ein Auftrag")
    if LASER.settings.get("$32") == "0":
        raise ApiError("Laser-Modus ist aus ($32=0). Bitte in den Einstellungen aktivieren – sonst brennt "
                       "der Laser bei Stillstand weiter.")
    PREP.update(active=True, name=name, since=time.time(), error="", cancel=False)
    threading.Thread(target=_prepare_and_start, args=(ws, name), daemon=True, name="job-prep").start()
    return ok(preparing=True)


@app.route("/api/job/gcode", methods=["POST"])
def api_job_gcode():
    ws, name = _ws_from_request()
    lines, stats = _build(ws, name)
    data = ("\n".join(lines) + "\n").encode()
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name) or "auftrag"
    return send_file(io.BytesIO(data), mimetype="text/plain", as_attachment=True, download_name=f"{safe}.gcode")


@app.route("/api/job/upload_gcode", methods=["POST"])
def api_upload_gcode():
    f = request.files.get("file")
    if not f:
        raise ApiError("Keine Datei")
    text = f.read().decode("utf-8", "replace")
    lines = []
    for raw in text.splitlines():
        line = raw.split(";")[0].strip()
        if line and not line.startswith("("):
            lines.append(line)
    if not lines:
        raise ApiError("Datei enthält keinen G-Code")
    LASER.start_job(lines, f.filename or "G-Code-Datei")
    return ok(lines=len(lines))


@app.route("/api/job/frame", methods=["POST"])
def api_frame():
    ws, _ = _ws_from_request()
    lines, box = gcode.frame_gcode(ws, CFG.get(), LASER.s_max())
    LASER.start_job(lines, "Rahmen")
    return ok(box=box)


# ---------------------------------------------------------------- Profile
@app.route("/api/profiles", methods=["GET", "POST"])
def api_profiles():
    if request.method == "POST":
        return ok(profile=PROFILES.save_user(body()))
    return jsonify(PROFILES.all())


@app.route("/api/profiles/<pid>", methods=["DELETE"])
def api_profile_delete(pid):
    PROFILES.delete_user(pid)
    return ok()


@app.route("/api/profiles/export")
def api_profiles_export():
    data = json.dumps({"profiles": PROFILES.user()}, indent=2, ensure_ascii=False).encode()
    return send_file(io.BytesIO(data), mimetype="application/json", as_attachment=True,
                     download_name="laser-profile.json")


@app.route("/api/profiles/import", methods=["POST"])
def api_profiles_import():
    f = request.files.get("file")
    if not f:
        raise ApiError("Keine Datei")
    data = json.loads(f.read().decode("utf-8"))
    items = data.get("profiles", data) if isinstance(data, dict) else data
    return ok(imported=PROFILES.import_user(items if isinstance(items, list) else []))


# ---------------------------------------------------------------- Arbeitsfläche / Projekte
@app.route("/api/workspace", methods=["GET", "POST"])
def api_workspace():
    if request.method == "POST":
        save_workspace(body())
        return ok()
    return jsonify(load_workspace())


@app.route("/api/projects")
def api_projects():
    return jsonify(list_projects())


@app.route("/api/projects/<name>", methods=["GET", "POST", "DELETE"])
def api_project(name):
    if request.method == "POST":
        return ok(name=save_project(name, body()))
    if request.method == "DELETE":
        delete_project(name)
        return ok()
    p = load_project(name)
    if p is None:
        raise ApiError("Projekt nicht gefunden")
    return jsonify(p)


# ---------------------------------------------------------------- Elemente
@app.route("/api/fonts")
def api_fonts():
    if request.args.get("refresh"):
        render.refresh_fonts()
    return jsonify({"fonts": render.list_fonts(), "default": render.default_font()})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    f = request.files.get("file")
    if not f or not f.filename:
        raise ApiError("Keine Datei")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in render.IMAGE_EXT:
        raise ApiError(f"Dateityp {ext} wird nicht unterstützt ({', '.join(render.IMAGE_EXT)})")
    fname = uuid.uuid4().hex[:12] + ext
    f.save(os.path.join(UPLOAD_DIR, fname))
    aspect = render.measure({"type": "image", "file": fname})
    return ok(file=fname, aspect=aspect, original=f.filename)


@app.route("/uploads/<path:fname>")
def uploads(fname):
    return send_from_directory(UPLOAD_DIR, os.path.basename(fname))


@app.route("/api/measure", methods=["POST"])
def api_measure():
    el = body()
    extra = {"qr": render.qr_info(el)} if el.get("type") == "qr" else {}
    return ok(aspect=render.measure(el), **extra)


@app.route("/api/preview", methods=["POST"])
def api_preview():
    b = body()
    el = b.get("element") or {}
    ws = {"default_profile": b.get("default_profile")}
    params, _ = gcode.resolve_params(el, ws, PROFILES)
    png = render.preview_png(el, params)
    return Response(png, mimetype="image/png", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- Materialtest
def _mt_plan(p):
    base = PROFILES.get(p.get("base_profile") or "") or {}
    base_params = {k: base[k] for k in DEFAULT_PARAMS if k in base}
    els, cells, meta = materialtest.build(p, base_params, render.default_font())
    cfg = CFG.get()
    bad = gcode.check_bounds(els, cfg)
    meta["fits"] = not bad
    meta["base_name"] = base.get("name", "")
    meta["material"] = base.get("material", "")
    ws = {"default_profile": p.get("base_profile") or "", "elements": els}
    return ws, cells, meta


@app.route("/api/materialtest/plan", methods=["POST"])
def api_mt_plan():
    p = body()
    ws, cells, meta = _mt_plan(p)
    est = None
    if meta["fits"] and p.get("estimate", True):
        _, stats = _build(ws, "Materialtest")
        est = stats["estimate_s"]
    return ok(elements=ws["elements"], cells=cells, meta=meta, estimate_s=est)


@app.route("/api/materialtest/frame", methods=["POST"])
def api_mt_frame():
    ws, _, meta = _mt_plan(body())
    if not meta["fits"]:
        raise ApiError("Testmuster passt nicht auf die Arbeitsfläche – Position oder Größe ändern")
    lines, box = gcode.frame_gcode(ws, CFG.get(), LASER.s_max())
    LASER.start_job(lines, "Rahmen Materialtest")
    return ok(box=box)


@app.route("/api/materialtest/start", methods=["POST"])
def api_mt_start():
    p = body()
    ws, cells, meta = _mt_plan(p)
    if not meta["fits"]:
        raise ApiError("Testmuster passt nicht auf die Arbeitsfläche – Position oder Größe ändern")
    if PREP["active"]:
        raise ApiError("Ein Auftrag wird bereits vorbereitet")
    LASER.require()
    if LASER.busy():
        raise ApiError("Es läuft bereits ein Auftrag")
    title = (p.get("title") or meta["material"] or "Material").strip()
    rec = materialtest.add({
        "title": title, "base_profile": p.get("base_profile") or "", "base_name": meta["base_name"],
        "operation": meta["operation"], "x_param": meta["x_param"], "y_param": meta["y_param"],
        "x_values": meta["x_values"], "y_values": meta["y_values"], "fixed": meta["fixed"],
        "cell_mm": meta["cell_mm"], "bbox": meta["bbox"], "request": p,
        "cells": [[c["ci"], c["ri"], round(c["cx"], 2), round(c["cy"], 2)] for c in cells]})
    name = f"Materialtest {title}"
    PREP.update(active=True, name=name, since=time.time(), error="", cancel=False)
    threading.Thread(target=_prepare_and_start, args=(ws, name), daemon=True, name="job-prep").start()
    return ok(test=rec)


@app.route("/api/materialtest/history")
def api_mt_history():
    return jsonify(materialtest.history())


@app.route("/api/materialtest/<test_id>", methods=["POST", "DELETE"])
def api_mt_update(test_id):
    if request.method == "DELETE":
        materialtest.delete(test_id)
        return ok()
    return ok(test=materialtest.update(test_id, body()))


# ---------------------------------------------------------------- Kamera / Kalibrierung
@app.route("/camera/<kind>.mjpg")
def camera_stream(kind):
    """MJPEG-Dauerstream (für externe Programme; die Weboberfläche nutzt Einzelbilder)."""
    kind = "raw" if kind == "raw" else "birdview"
    return Response(CAMERA.mjpeg(kind, max_seconds=600), mimetype="multipart/x-mixed-replace; boundary=frame",
                    headers={"Cache-Control": "no-store"})


@app.route("/camera/<kind>.jpg")
def camera_snapshot(kind):
    """Einzelbild. Mit ?after=<Bildnummer> wird kurz (max. 1,5 s) auf ein neueres Bild gewartet –
    so holt die Weboberfläche das Live-Bild Bild für Bild, ohne Dauerverbindung."""
    kind = "raw" if kind == "raw" else "birdview"
    after = request.args.get("after", type=int)
    data, fid = CAMERA.jpeg(kind)
    if after is not None and fid and fid == after:
        t0 = time.time()
        while time.time() - t0 < 1.5:
            time.sleep(0.03)
            data, fid = CAMERA.jpeg(kind)
            if fid != after:
                break
    return Response(data, mimetype="image/jpeg",
                    headers={"Cache-Control": "no-store, max-age=0", "X-Frame-Id": str(fid)})


@app.route("/api/calibration", methods=["POST", "DELETE"])
def api_calibration():
    if request.method == "DELETE":
        CFG.update({"camera": {"calibration": {"img_points": [], "machine_points": [], "valid": False}}})
        return ok()
    b = body()
    ip = b.get("img_points") or []
    mp = b.get("machine_points") or []
    if len(ip) != 4 or len(mp) != 4:
        raise ApiError("Es werden genau 4 Bildpunkte und 4 Maschinenpunkte benötigt")
    ip = [[float(x), float(y)] for x, y in ip]
    mp = [[float(x), float(y)] for x, y in mp]
    import cv2
    import numpy as np
    area = cv2.contourArea(np.float32(ip))
    if abs(area) < 100:
        raise ApiError("Die Bildpunkte liegen zu dicht beieinander oder auf einer Linie")
    CFG.update({"camera": {"calibration": {"img_points": ip, "machine_points": mp, "valid": True,
                                           "image_size": CAMERA.info()["size"]}}})
    return ok()


@app.route("/api/calibration/marks", methods=["POST"])
def api_calibration_marks():
    b = body()
    if b:
        CFG.update({"calibration_marks": {k: b[k] for k in ("power", "speed", "size_mm", "inset_mm") if k in b}})
    lines, pts = gcode.calibration_marks_gcode(CFG.get(), LASER.s_max())
    if b.get("dry"):
        return ok(points=pts)
    LASER.start_job(lines, "Kalibriermarken")
    return ok(points=pts)


# ---------------------------------------------------------------- Start
class _Handler(WSGIRequestHandler):
    # Tote Verbindungen (Tablet im Ruhezustand, WLAN weg) nach 20 s schließen,
    # statt einen Server-Thread für immer zu blockieren
    timeout = 20

    def log_request(self, code="-", size="-"):
        if str(code).startswith(("4", "5")):
            super().log_request(code, size)


def main():
    cfg = CFG.get()
    LASER.log("sys", f"{APP_NAME} v{__version__} gestartet")
    CAMERA.start()
    LASER.start_watchdog()   # verbindet automatisch und stellt verlorene Verbindungen wieder her
    BUILDER.warmup()
    SYSMON.start()
    threading.Thread(target=UPDATER.auto_check_loop, daemon=True).start()
    host, port = cfg["web"]["host"], int(cfg["web"]["port"])
    print(f"{APP_NAME} v{__version__} läuft auf http://{host}:{port}", flush=True)
    app.run(host=host, port=port, threaded=True, debug=False, use_reloader=False, request_handler=_Handler)
