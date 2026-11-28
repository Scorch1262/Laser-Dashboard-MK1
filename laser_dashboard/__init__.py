"""Laser-Dashboard-MK1 – Weboberfläche für GRBL-Lasergravierer mit BirdView-Kamera."""

import os

_VERSION_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION")
try:
    with open(_VERSION_FILE, encoding="utf-8") as _f:
        __version__ = _f.read().strip()
except OSError:  # pragma: no cover
    __version__ = "0.0.0"

APP_NAME = "Laser-Dashboard-MK1"
