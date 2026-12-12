#!/usr/bin/env python3
"""Einfacher GRBL-Simulator zum Testen ohne Laser.

Start:  python3 tools/grbl_simulator.py
Danach in den Einstellungen als seriellen Anschluss den ausgegebenen Pfad (z. B. /tmp/grbl-sim) eintragen.
Der Simulator bestätigt jede Zeile mit 'ok', meldet Status und verfolgt die Kopfposition.

Störungen nachstellen (zum Testen der Wiederherstellung):
  GRBL_SIM_DROP_OK=500   jede 500. 'ok'-Antwort geht verloren
"""

import os
import pty
import re
import select
import sys
import time
import tty

LINK = sys.argv[1] if len(sys.argv) > 1 else "/tmp/grbl-sim"
SETTINGS = {"$0": "10", "$10": "1", "$22": "1", "$30": "1000", "$31": "0", "$32": "1", "$100": "80", "$101": "80",
            "$110": "12000", "$111": "12000", "$120": "500", "$121": "500", "$130": "110", "$131": "110"}


def main():
    master, slave = pty.openpty()
    tty.setraw(slave)
    name = os.ttyname(slave)
    if os.path.lexists(LINK):
        os.remove(LINK)
    os.symlink(name, LINK)
    print(f"GRBL-Simulator bereit: {LINK} -> {name}", flush=True)
    pos = [0.0, 0.0]
    wco = [0.0, 0.0]
    state = "Idle"
    absolute = True
    busy_until = 0.0
    hold = False
    buf = b""
    lines = 0
    drop_every = int(os.environ.get("GRBL_SIM_DROP_OK", "0") or 0)

    def out(s):
        if s == "ok" and drop_every and lines % drop_every == 0:
            return  # Störung: Antwort geht verloren
        os.write(master, (s + "\r\n").encode())

    out("Grbl 1.1h ['$' for help]")
    while True:
        r, _, _ = select.select([master], [], [], 0.05)
        now = time.time()
        if state in ("Run", "Jog") and now > busy_until and not hold:
            state = "Idle"
        if not r:
            continue
        data = os.read(master, 4096)
        for b in data:
            c = bytes([b])
            if c == b"?":
                st = "Hold:0" if hold else state
                out(f"<{st}|MPos:{pos[0]:.3f},{pos[1]:.3f},0.000|FS:0,0|WCO:{wco[0]:.3f},{wco[1]:.3f},0.000>")
                continue
            if c == b"!":
                hold = True
                continue
            if c == b"~":
                hold = False
                continue
            if c == b"\x18":
                hold = False
                state = "Idle"
                buf = b""
                out("Grbl 1.1h ['$' for help]")
                continue
            if c == b"\x85":
                state = "Idle"
                continue
            buf += c
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            line = raw.decode(errors="replace").strip().upper()
            if not line:
                continue
            lines += 1
            if line == "$$":
                for k, v in SETTINGS.items():
                    out(f"{k}={v}")
                out("ok")
                continue
            if line == "$I":
                out("[VER:1.1h.20190825:]")
                out("[OPT:V,15,128]")
                out("ok")
                continue
            if line == "$H":
                pos = [0.0, 0.0]
                out("ok")
                continue
            if line == "$X":
                out("[MSG:Caution: Unlocked]")
                out("ok")
                continue
            m = re.match(r"\$(\d+)=(.*)", line)
            if m:
                SETTINGS["$" + m.group(1)] = m.group(2)
                out("ok")
                continue
            if line.startswith("G10L20P1") or line.replace(" ", "").startswith("G10L20P1"):
                wco = pos[:]
                out("ok")
                continue
            if line.replace(" ", "").startswith("G10L2P1"):
                wco = [0.0, 0.0]
                out("ok")
                continue
            jog = line.startswith("$J=")
            body = line[3:] if jog else line
            if "G91" in body:
                rel = True
            elif "G90" in body:
                rel = False
            else:
                rel = not absolute
            if not jog and "G90" in body:
                absolute = True
            if not jog and "G91" in body:
                absolute = False
            nx = re.search(r"X(-?[\d.]+)", body)
            ny = re.search(r"Y(-?[\d.]+)", body)
            if nx or ny:
                dx = float(nx.group(1)) if nx else None
                dy = float(ny.group(1)) if ny else None
                if rel:
                    pos[0] += dx or 0
                    pos[1] += dy or 0
                else:
                    if dx is not None:
                        pos[0] = dx + wco[0]
                    if dy is not None:
                        pos[1] = dy + wco[1]
                state = "Jog" if jog else "Run"
                busy_until = time.time() + 0.15
            out("ok")


if __name__ == "__main__":
    main()
