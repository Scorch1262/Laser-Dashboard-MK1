"""Raspberry-Pi-Zustand: Unterspannung/Drosselung (häufigste Ursache für USB-Abbrüche), Temperatur, Last."""

import os
import shutil
import subprocess
import threading
import time

THROTTLE_BITS = {
    0: "Unterspannung", 1: "Takt begrenzt", 2: "gedrosselt", 3: "Temperaturgrenze",
}


class SysMonitor:
    def __init__(self, log):
        self.log = log
        self.data = {"pi": False, "undervoltage_now": False, "undervoltage_since_boot": False,
                     "throttled_now": False, "throttled_since_boot": False, "temp_c": None, "load": None,
                     "text": ""}
        self._warned = set()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="sysmon").start()

    def info(self):
        return self.data

    @staticmethod
    def _throttled():
        p = "/sys/devices/platform/soc/soc:firmware/get_throttled"
        try:
            with open(p) as f:
                return int(f.read().strip(), 16)
        except (OSError, ValueError):
            pass
        if shutil.which("vcgencmd"):
            try:
                out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
                return int(out.strip().split("=")[1], 16)
            except Exception:  # noqa: BLE001
                return None
        return None

    def _loop(self):
        while True:
            try:
                d = dict(self.data)
                t = self._throttled()
                if t is not None:
                    d["pi"] = True
                    d["undervoltage_now"] = bool(t & 0x1)
                    d["throttled_now"] = bool(t & 0x6)
                    d["undervoltage_since_boot"] = bool(t & 0x10000)
                    d["throttled_since_boot"] = bool(t & 0x60000)
                try:
                    with open("/sys/class/thermal/thermal_zone0/temp") as f:
                        d["temp_c"] = round(int(f.read()) / 1000, 1)
                except (OSError, ValueError):
                    pass
                try:
                    d["load"] = round(os.getloadavg()[0], 2)
                except OSError:
                    pass
                txt = []
                if d["undervoltage_now"]:
                    txt.append("Unterspannung JETZT")
                elif d["undervoltage_since_boot"]:
                    txt.append("Unterspannung seit Start aufgetreten")
                if d["throttled_now"]:
                    txt.append("CPU gedrosselt")
                d["text"] = ", ".join(txt)
                self.data = d
                for key, msg in (("undervoltage_since_boot",
                                  "Raspberry Pi meldet Unterspannung – häufigste Ursache für USB-Abbrüche zu Laser "
                                  "und Kamera. Original-Netzteil (5 V / 3 A bzw. 5 A beim Pi 5) verwenden."),
                                 ("throttled_since_boot", "Raspberry Pi wurde gedrosselt (Temperatur/Spannung).")):
                    if d.get(key) and key not in self._warned:
                        self._warned.add(key)
                        self.log("err", msg)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(15)
