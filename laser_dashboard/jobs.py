"""G-Code-Berechnung in einem eigenen Prozess.

Große Gravuren (Fotos, Dithering) erzeugen Hunderttausende Zeilen. Würde das im Webserver-Prozess
berechnet, blockiert Python währenddessen alle anderen Abläufe (Webseite, Kamera, Lesen der
Laser-Antworten). Deshalb rechnet ein separater Arbeitsprozess; das Ergebnis wird zwischengespeichert,
damit „Zeit schätzen“ + „Start“ nicht doppelt rechnen.
"""

import concurrent.futures
import hashlib
import json
import multiprocessing
import threading
import time

from . import gcode


class _ProfileMap:
    def __init__(self, plist):
        self._d = {p["id"]: p for p in plist}

    def get(self, pid):
        return self._d.get(pid)


def _work(ws, cfg, plist, s_max, name):
    return gcode.build_job(ws, cfg, _ProfileMap(plist), s_max, name)


class JobBuilder:
    TIMEOUT = 900

    def __init__(self):
        self._ex = None
        self._lock = threading.Lock()
        self._cache = None       # (key, lines, stats)
        self.inprocess = False   # Rückfall, falls kein Arbeitsprozess startet

    def _executor(self):
        if self._ex is None:
            self._ex = concurrent.futures.ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn"))
        return self._ex

    def _reset(self):
        ex, self._ex = self._ex, None
        if ex is not None:
            try:
                for p in list(getattr(ex, "_processes", {}).values()):
                    p.kill()
                ex.shutdown(wait=False, cancel_futures=True)
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def key(ws, cfg, plist, s_max):
        data = json.dumps([ws.get("elements"), ws.get("default_profile"), cfg.get("laser"), plist, s_max],
                          sort_keys=True, default=str)
        return hashlib.sha1(data.encode()).hexdigest()

    def warmup(self):
        """Arbeitsprozess vorab starten (Import von OpenCV dauert auf dem Pi einige Sekunden)."""
        def go():
            try:
                self._executor().submit(time.sleep, 0).result(timeout=120)
            except Exception:  # noqa: BLE001
                self.inprocess = True
        threading.Thread(target=go, daemon=True).start()

    def build(self, ws, cfg, plist, s_max, name="Auftrag"):
        k = self.key(ws, cfg, plist, s_max)
        with self._lock:
            c = self._cache
            if c and c[0] == k:
                lines = list(c[1])
                if lines and lines[0].startswith("; ") and " – " in lines[0]:
                    lines[0] = "; " + name + lines[0][lines[0].index(" – "):]
                return lines, c[2]
            if self.inprocess:
                lines, stats = _work(ws, cfg, plist, s_max, name)
            else:
                try:
                    fut = self._executor().submit(_work, ws, cfg, plist, s_max, name)
                    lines, stats = fut.result(timeout=self.TIMEOUT)
                except concurrent.futures.TimeoutError:
                    self._reset()
                    raise RuntimeError("Berechnung dauert zu lange – Auflösung (Linien/mm) oder Größe verringern")
                except concurrent.futures.process.BrokenProcessPool:
                    self._reset()
                    raise RuntimeError("Berechnung abgebrochen (zu wenig Arbeitsspeicher?) – "
                                       "Auflösung oder Größe verringern")
            self._cache = (k, lines, stats)
            return list(lines), stats

    def shutdown(self):
        self._reset()
