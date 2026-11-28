"""Software-Update direkt aus dem GitHub-Repo (über die Weboberfläche).

Ablauf: neue Version prüfen (VERSION-Datei im Repo) -> Sicherung der laufenden Version nach
data/backup/ -> Repo als ZIP laden (oder git pull, wenn per git clone installiert) -> Dateien ersetzen
(data/ und eigene Schriften bleiben unangetastet) -> Programm neu starten.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from . import __version__
from .config import BASE_DIR, DATA_DIR

BACKUP_DIR = os.path.join(DATA_DIR, "backup")
KEEP_BACKUPS = 3
PROTECTED = ("data", "fonts", ".git")          # werden nie überschrieben/gelöscht
SYNC_DIRS = ("laser_dashboard",)                # hier werden veraltete Dateien entfernt
UA = {"User-Agent": "Laser-Dashboard-MK1-Updater", "Cache-Control": "no-cache"}


def parse_version(v):
    nums = [int(x) for x in re.findall(r"\d+", v or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _sha(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


class Updater:
    def __init__(self, get_cfg, before_restart):
        self.get_cfg = get_cfg
        self.before_restart = before_restart
        self.latest = None
        self.changelog = ""
        self.checked = None
        self.check_error = ""
        self.lock = threading.Lock()
        self.task = self._empty_task()

    @staticmethod
    def _empty_task():
        return {"running": False, "done": False, "ok": None, "step": "", "log": [], "restart": False,
                "install_sh_changed": False}

    # ------------------------------------------------------------ Einstellungen
    def _src(self):
        u = self.get_cfg().get("update", {})
        repo = (u.get("repo") or "Scorch1262/Laser-Dashboard-MK1").strip().strip("/")
        repo = re.sub(r"^https?://github\.com/", "", repo)
        if repo.endswith(".git"):
            repo = repo[:-4]
        branch = (u.get("branch") or "main").strip()
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError(f"Ungültiges Repo '{repo}' (Format: Besitzer/Name)")
        if not re.fullmatch(r"[\w./-]+", branch):
            raise ValueError(f"Ungültiger Branch '{branch}'")
        return repo, branch

    def git_mode(self):
        return os.path.isdir(os.path.join(BASE_DIR, ".git")) and shutil.which("git") is not None

    # ------------------------------------------------------------ Prüfen
    def check(self):
        repo, branch = self._src()
        base = f"https://raw.githubusercontent.com/{repo}/{branch}"
        try:
            latest = _get(f"{base}/VERSION?t={int(time.time())}").decode().strip()
            try:
                changelog = _get(f"{base}/CHANGELOG.md?t={int(time.time())}").decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                changelog = ""
            with self.lock:
                self.latest = latest
                self.changelog = changelog
                self.checked = time.time()
                self.check_error = ""
        except urllib.error.HTTPError as e:
            self.check_error = f"GitHub antwortet mit {e.code} – Repo/Branch prüfen ({repo} @ {branch})"
            self.checked = time.time()
            raise RuntimeError(self.check_error) from e
        except Exception as e:  # noqa: BLE001
            self.check_error = f"Keine Verbindung zu GitHub: {e}"
            self.checked = time.time()
            raise RuntimeError(self.check_error) from e
        return self.info()

    def changes_since_current(self):
        """Nur die CHANGELOG-Abschnitte, die neuer als die installierte Version sind."""
        if not self.changelog:
            return ""
        out, keep = [], False
        cur = parse_version(__version__)
        for line in self.changelog.splitlines():
            m = re.match(r"^##\s*v?(\d+\.\d+(?:\.\d+)?)", line)
            if m:
                keep = parse_version(m.group(1)) > cur
            if keep:
                out.append(line)
        return "\n".join(out).strip()

    def is_available(self):
        return bool(self.latest) and parse_version(self.latest) > parse_version(__version__)

    def info(self):
        repo, branch = self._src()
        avail = bool(self.latest) and parse_version(self.latest) > parse_version(__version__)
        return {
            "current": __version__, "latest": self.latest, "available": avail,
            "checked": self.checked, "error": self.check_error, "repo": repo, "branch": branch,
            "mode": "git" if self.git_mode() else "zip", "changes": self.changes_since_current() if avail else "",
            "backups": self.list_backups(), "task": self.task,
        }

    def auto_check_loop(self):
        time.sleep(20)
        while True:
            if self.get_cfg().get("update", {}).get("auto_check", True):
                try:
                    self.check()
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(6 * 3600)

    # ------------------------------------------------------------ Sicherungen
    def list_backups(self):
        if not os.path.isdir(BACKUP_DIR):
            return []
        out = []
        for fn in sorted(os.listdir(BACKUP_DIR), key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)), reverse=True):
            if fn.endswith(".zip"):
                p = os.path.join(BACKUP_DIR, fn)
                out.append({"file": fn, "size": os.path.getsize(p),
                            "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p)))})
        return out

    def _backup(self):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        try:  # tatsächlich installierte Version (nicht die beim Start geladene)
            with open(os.path.join(BASE_DIR, "VERSION"), encoding="utf-8") as f:
                ver = f.read().strip()
        except OSError:
            ver = __version__
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = f"Laser-Dashboard-MK1-v{ver}-{stamp}.zip"
        i = 2
        while os.path.exists(os.path.join(BACKUP_DIR, name)):
            name = f"Laser-Dashboard-MK1-v{ver}-{stamp}-{i}.zip"
            i += 1
        path = os.path.join(BACKUP_DIR, name)
        top = "Laser-Dashboard-MK1"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for root, dirs, files in os.walk(BASE_DIR):
                rel_root = os.path.relpath(root, BASE_DIR)
                first = rel_root.split(os.sep)[0]
                if first in PROTECTED or "__pycache__" in rel_root:
                    dirs[:] = []
                    continue
                dirs[:] = [d for d in dirs if d not in PROTECTED and d != "__pycache__"]
                for f in files:
                    full = os.path.join(root, f)
                    z.write(full, os.path.join(top, os.path.relpath(full, BASE_DIR)))
        backups = sorted((f for f in os.listdir(BACKUP_DIR) if f.endswith(".zip")),
                         key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)))
        for old in backups[:-KEEP_BACKUPS]:
            os.remove(os.path.join(BACKUP_DIR, old))
        return name

    # ------------------------------------------------------------ Installieren
    def _log(self, msg):
        self.task["step"] = msg
        self.task["log"].append(f"{time.strftime('%H:%M:%S')}  {msg}")

    def start(self, kind="update", backup_file=None):
        with self.lock:
            if self.task["running"]:
                raise RuntimeError("Ein Update läuft bereits")
            self.task = self._empty_task()
            self.task["running"] = True
        threading.Thread(target=self._run, args=(kind, backup_file), daemon=True).start()

    def _run(self, kind, backup_file):
        sh_before = _sha(os.path.join(BASE_DIR, "install.sh"))
        try:
            if kind == "rollback":
                p = os.path.join(BACKUP_DIR, os.path.basename(backup_file or ""))
                if not os.path.isfile(p):
                    raise RuntimeError("Sicherung nicht gefunden")
                with open(p, "rb") as f:
                    data = f.read()
                self._log("Sicherung der aktuellen Version …")
                self._log(f"→ {self._backup()}")
                self._log(f"Stelle {os.path.basename(p)} wieder her …")
                new_ver = self._install_zip(data)
            elif self.git_mode():
                self._log("Sicherung der aktuellen Version …")
                self._log(f"→ {self._backup()}")
                new_ver = self._git_update()
            else:
                repo, branch = self._src()
                data = self._download(repo, branch)
                self._log("Sicherung der aktuellen Version …")
                self._log(f"→ {self._backup()}")
                new_ver = self._install_zip(data)
            self.task["install_sh_changed"] = _sha(os.path.join(BASE_DIR, "install.sh")) != sh_before
            if self.task["install_sh_changed"]:
                self._log("Hinweis: install.sh wurde geändert – evtl. neue Pakete nötig: sudo bash install.sh")
            self._log(f"Fertig: v{new_ver} installiert. Programm startet neu …")
            self.task.update(ok=True, done=True, running=False, restart=True)
            threading.Thread(target=self.before_restart, daemon=True).start()
        except Exception as e:  # noqa: BLE001
            self._log(f"FEHLER: {e}")
            self._log("Die laufende Version bleibt unverändert aktiv.")
            self.task.update(ok=False, done=True, running=False)

    def _download(self, repo, branch):
        urls = [f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}",
                f"https://github.com/{repo}/archive/refs/heads/{branch}.zip"]
        last = None
        for url in urls:
            try:
                self._log(f"Lade {url} …")
                data = _get(url, timeout=90)
                self._log(f"{len(data) / 1024:.0f} kB geladen")
                return data
            except Exception as e:  # noqa: BLE001
                last = e
                self._log(f"fehlgeschlagen: {e}")
        raise RuntimeError(f"Download nicht möglich: {last}")

    def _install_zip(self, data):
        self._log("Prüfe Archiv …")
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as e:
            raise RuntimeError("Heruntergeladene Datei ist kein gültiges ZIP") from e
        names = zf.namelist()
        tops = {n.split("/")[0] for n in names if "/" in n}
        if len(tops) != 1:
            raise RuntimeError("Unerwarteter Aufbau des Archivs")
        top = tops.pop() + "/"
        for need in ("VERSION", "run.py", "laser_dashboard/app.py"):
            if top + need not in names:
                raise RuntimeError(f"Archiv unvollständig ({need} fehlt) – ist das das richtige Repo?")
        new_ver = zf.read(top + "VERSION").decode().strip()
        with tempfile.TemporaryDirectory(prefix="laser-update-") as tmp:
            for n in names:
                rel = n[len(top):]
                if not rel or rel.startswith("/") or ".." in rel.split("/"):
                    continue
                if rel.split("/")[0] in PROTECTED and rel != "fonts/LIESMICH.txt":
                    continue
                dest = os.path.join(tmp, rel)
                if n.endswith("/"):
                    os.makedirs(dest, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(n) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
            # Syntaxprüfung vor dem Ersetzen – ein kaputtes Update wird nicht installiert
            self._log("Prüfe Python-Dateien …")
            for root, _, files in os.walk(os.path.join(tmp, "laser_dashboard")):
                for f in files:
                    if f.endswith(".py"):
                        p = os.path.join(root, f)
                        with open(p, encoding="utf-8") as fh:
                            compile(fh.read(), p, "exec")
            for f in ("profiles_builtin.json",):
                p = os.path.join(tmp, "laser_dashboard", f)
                if os.path.exists(p):
                    with open(p, encoding="utf-8") as fh:
                        json.load(fh)
            self._log(f"Installiere v{new_ver} …")
            n = 0
            for root, _, files in os.walk(tmp):
                for f in files:
                    src = os.path.join(root, f)
                    rel = os.path.relpath(src, tmp)
                    dst = os.path.join(BASE_DIR, rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    tmpdst = dst + ".neu"
                    shutil.copyfile(src, tmpdst)
                    os.replace(tmpdst, dst)
                    if f.endswith(".sh") or f == "run.py" or rel.startswith("tools/"):
                        os.chmod(dst, 0o755)
                    n += 1
            # veraltete Dateien in Programmordnern entfernen
            for d in SYNC_DIRS:
                new_files = set()
                for root, _, files in os.walk(os.path.join(tmp, d)):
                    for f in files:
                        new_files.add(os.path.relpath(os.path.join(root, f), tmp))
                for root, dirs, files in os.walk(os.path.join(BASE_DIR, d)):
                    dirs[:] = [x for x in dirs if x != "__pycache__"]
                    for f in files:
                        rel = os.path.relpath(os.path.join(root, f), BASE_DIR)
                        if rel not in new_files:
                            os.remove(os.path.join(BASE_DIR, rel))
            self._log(f"{n} Dateien aktualisiert")
        return new_ver

    def _git_update(self):
        repo, branch = self._src()
        self._log(f"git pull ({branch}) …")
        r = subprocess.run(["git", "-C", BASE_DIR, "pull", "--ff-only", "origin", branch],
                           capture_output=True, text=True, timeout=180)
        for line in (r.stdout + r.stderr).strip().splitlines()[-8:]:
            self._log("  " + line)
        if r.returncode != 0:
            raise RuntimeError("git pull fehlgeschlagen (lokale Änderungen im Ordner?)")
        with open(os.path.join(BASE_DIR, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
