"""Small local controller. The desktop shell talks to it over two private pipes."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import available_timezones

import media
import model
import organize
import scan
from verify import verify


def appdata():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "LumaSort"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/LumaSort"
    return Path.home() / ".local/share/LumaSort"


def stats(db):
    summary = dict(
        db.execute("""
        SELECT count(*) AS total, coalesce(sum(size),0) AS bytes,
        max(size) AS largest, sum(kind='video') AS videos, sum(kind='photo') AS photos,
        sum(date='') AS unknown, sum(origin='csv') AS recovered,
        sum(conflict) AS conflicts, sum(duplicate IS NOT NULL) AS duplicates,
        sum(pair IS NOT NULL)/2 AS live, sum(hidden OR deleted) AS private,
        sum(favorite) AS favorites, sum(match='ambiguous') AS ambiguous,
        sum(status='done') AS done, sum(status='error') AS errors,
        sum(repaired) AS repaired, sum(warning!='') AS warnings,
        min(nullif(substr(date,1,4),'')) AS first, max(substr(date,1,4)) AS last,
        (SELECT count(*) FROM issues) AS issues,
        (SELECT count(DISTINCT album) FROM albums) AS albums FROM assets
    """).fetchone()
    )
    return {k: v or 0 for k, v in summary.items()}


class EmptyLibrary(ValueError):
    pass


class Library:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.index = self.home / "library.sqlite"
        self.prefs = self.home / "language"
        self.lang = "en" if self.prefs.exists() and self.prefs.read_bytes() == b"en" else "zh"
        self.cancel = threading.Event()
        self.resume = threading.Event()
        self.resume.set()
        self.worker = None
        self.last_update = 0
        self.progress = {}
        self.state = {"phase": "welcome"}
        if self.index.is_file():
            try:
                with closing(model.connect(self.index)) as db:
                    self.state = json.loads(db.execute("SELECT data FROM session").fetchone()[0])
                    if self.state["phase"] == "scanning":
                        self.state["phase"] = "interrupted"
                    if self.state["phase"] == "organizing":
                        self.state.update(phase="stopped", stats=stats(db))
            except Exception:
                self.state = {"phase": "welcome"}

    def tr(self, zh, en):
        return zh if self.lang == "zh" else en

    def save(self, state):
        with closing(model.connect(self.index)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS session (id INTEGER PRIMARY KEY, data TEXT)")
            db.execute("INSERT OR REPLACE INTO session VALUES(1,?)", (json.dumps(state),))

    def tick(self, stage, current, total, detail=""):
        self.resume.wait()
        if self.cancel.is_set():
            raise model.Cancelled()
        now = time.monotonic()
        if stage != self.progress.get("stage") or now - self.last_update > 0.12 or current == total:
            self.progress = dict(
                stage=stage, current=current, total=total, detail=str(detail), elapsed=int(now - self.started)
            )
            self.last_update = now

    def start(self, job, phase, **params):
        self.cancel.clear()
        self.resume.set()
        self.progress = {}
        self.started = time.monotonic()
        self.state = dict(phase=phase, **params)
        self.worker = threading.Thread(target=self.work, args=(job, phase, params))
        self.worker.start()

    def work(self, job, phase, params):
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
        try:
            with closing(model.connect(self.index)) as db:
                result = job(db)
                if phase == "verifying":
                    params["audit"] = result
                db.commit()
                summary = stats(db)
                if not summary["total"]:
                    raise EmptyLibrary(
                        self.tr(
                            "找不到支援的照片或影片，請檢查來源和壓縮檔。",
                            "No supported media found. Check the folder or ZIP files.",
                        )
                    )
                if phase == "organizing":
                    self.tick("report", 0, 0)
                    # One disk-backed lookup for paginated browsing, independent of library size.
                    db.execute("CREATE TABLE IF NOT EXISTS gallery (folder TEXT, asset INTEGER PRIMARY KEY)")
                    db.execute("DELETE FROM gallery")
                    db.executemany(
                        "INSERT INTO gallery VALUES(?,?)",
                        (
                            (r["output"].rpartition("/")[0], r["id"])
                            for r in db.execute(
                                "SELECT id,output FROM assets WHERE status='done' AND NOT hidden AND NOT deleted AND output NOT LIKE 'Private/%'"
                            )
                        ),
                    )
                    db.execute("CREATE INDEX IF NOT EXISTS gallery_folder ON gallery(folder,asset)")
                    db.commit()
            params.update(stats=summary, phase="ready" if phase == "scanning" else "complete")
            self.save(params)
        except Exception as exc:
            if phase == "verifying":
                params["phase"] = "complete"
                params["message"] = self.tr("已停止驗證。", "Verification stopped.")
            elif phase == "scanning":
                if isinstance(exc, EmptyLibrary):
                    params = {"phase": "welcome"}
                else:
                    params.update(phase="interrupted")
            else:
                params["phase"] = "stopped"
                try:
                    with closing(model.connect(self.index)) as db:
                        params["stats"] = stats(db)
                    self.save(params)
                except Exception:
                    pass
            if not isinstance(exc, model.Cancelled):
                params["message"] = str(exc) or type(exc).__name__
        finally:
            if sys.platform == "win32":
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        self.state = params

    def snapshot(self):
        meter = self.progress.copy()
        if self.state["phase"] in ("organizing", "scanning", "verifying"):
            meter["elapsed"] = int(time.monotonic() - self.started)
        return dict(
            self.state,
            progress=meter,
            paused=not self.resume.is_set(),
            canceling=self.cancel.is_set(),
            lang=self.lang,
        )

    def reset(self):
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(str(self.index) + suffix).unlink(missing_ok=True)
        self.state = {"phase": "welcome"}
        self.progress = {}

    def call(self, cmd, **p):
        if cmd == "state":
            return self.snapshot()
        if cmd == "init":
            return dict(self.snapshot(), zones=sorted(available_timezones()), exif=media.available())
        if cmd == "language":
            self.lang = "en" if p.get("value") == "en" else "zh"
            self.prefs.write_bytes(self.lang.encode())
            return
        if cmd == "cancel":
            self.cancel.set()
            self.resume.set()
            return
        if cmd == "pause":
            if self.resume.is_set():
                self.resume.clear()
            else:
                self.resume.set()
            return self.snapshot()
        if self.worker and self.worker.is_alive():
            raise RuntimeError(self.tr("請等候目前工作結束。", "Please wait for the current task."))
        phase = self.state["phase"]
        if cmd == "reset":
            self.reset()
            return self.snapshot()
        if cmd == "pick":
            from picker import pick

            return pick(p["mode"], p["title"])
        if cmd == "scan" and phase in ("welcome", "interrupted"):
            src = Path(self.state.get("src") or p["path"]).expanduser()
            if not src.is_absolute() or not (
                src.is_dir() or (src.is_file() and src.suffix.lower() == ".zip")
            ):
                raise ValueError(
                    self.tr("請選擇可讀取的資料夾或 ZIP 檔。", "Choose a readable folder or ZIP file.")
                )
            src = src.resolve()
            if self.home.resolve().is_relative_to(src):
                raise ValueError(self.tr("請選擇較小的匯出資料夾。", "Choose a more specific export folder."))
            if phase == "welcome":
                self.reset()
                with closing(model.connect(self.index)) as db:
                    model.init(db)
                self.save(dict(phase="scanning", src=str(src)))
            self.start(lambda db: scan.analyze(db, src, self.tick, self.lang), "scanning", src=str(src))
            return self.snapshot()
        if cmd == "issues" and phase == "ready":
            with closing(model.connect(self.index)) as db:
                return [list(r) for r in db.execute("SELECT path,reason FROM issues LIMIT 10")]
        if cmd == "destination" and phase == "ready":
            return shutil.disk_usage(self.check_destination(p["path"])).free
        if cmd == "run" and phase in ("ready", "stopped"):
            if phase == "ready":
                opts = p["options"]
                if (
                    opts["layout"] not in ("month", "year", "flat")
                    or opts["zone"] not in available_timezones()
                    or not all(
                        isinstance(opts[k], bool)
                        for k in ("repair", "rename", "albums", "duplicates", "jpeg")
                    )
                ):
                    raise ValueError(self.tr("請確認整理設定。", "Check your settings."))
                parent = self.check_destination(p["path"])
                size = self.state["stats"]
                organize.check_volume(parent, size["largest"], self.lang)
                if shutil.disk_usage(parent).free < size["bytes"]:
                    raise ValueError(
                        self.tr(
                            "儲存空間不足，請選擇其他位置。",
                            "Not enough free space. Choose another location.",
                        )
                    )
                dest = parent / datetime.now().strftime("LumaSort %Y-%m-%d %H%M%S")
                dest.mkdir(mode=0o700)
                self.state.update(dest=str(dest), options=opts)
            else:
                opts = self.state["options"]
                dest = Path(self.state["dest"])
                self.check_destination(dest)
            params = {k: self.state[k] for k in ("dest", "src", "options", "stats")}
            self.save(dict(params, phase="organizing"))
            self.start(lambda db: organize.run(db, dest, opts, self.tick, self.lang), "organizing", **params)
            return self.snapshot()
        if cmd == "verify" and phase == "complete":
            params = {k: self.state[k] for k in ("dest", "src", "options", "stats")}
            self.save(dict(params, phase="complete"))
            self.start(lambda db: verify(db, Path(params["dest"]), self.tick), "verifying", **params)
            return self.snapshot()
        if cmd == "open" and phase in ("complete", "stopped"):
            target = Path(self.state["dest"])
            if p.get("reports"):
                target /= "Reports"
            if not target.is_dir():
                raise FileNotFoundError(str(target))
            if sys.platform == "win32":
                os.startfile(target)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])
            return
        if phase == "complete":
            with closing(model.connect(self.index)) as db:
                return self.gallery(db, cmd, p)
        raise ValueError(self.tr("目前無法進行此操作。", "This action is unavailable."))

    def check_destination(self, value):
        dest = Path(value).expanduser()
        if not dest.is_absolute() or not dest.is_dir():
            raise ValueError(self.tr("請選擇現有的儲存資料夾。", "Choose an existing destination folder."))
        dest = dest.resolve()
        if dest.is_relative_to(Path(self.state["src"]).resolve()):
            raise ValueError(
                self.tr(
                    "請選擇來源資料夾以外的位置，避免重複掃描。",
                    "Choose a location outside the source folder.",
                )
            )
        return dest

    def gallery(self, db, cmd, p):
        if cmd == "folders":
            return [
                list(r)
                for r in db.execute(
                    "SELECT folder,count(*) FROM gallery GROUP BY folder ORDER BY folder DESC"
                )
            ]
        if cmd == "page":
            return [
                dict(r)
                for r in db.execute(
                    """
                SELECT id,output,date,kind,favorite,pair FROM gallery JOIN assets ON id=asset
                WHERE folder=? ORDER BY asset LIMIT 24 OFFSET ?""",
                    (p["folder"], max(0, int(p["offset"]))),
                )
            ]
        if cmd == "thumb":
            row = db.execute(
                """SELECT a.output, a.kind, b.output AS partner FROM gallery g
                JOIN assets a ON a.id=g.asset LEFT JOIN gallery gp ON gp.asset=a.pair
                LEFT JOIN assets b ON b.id=gp.asset WHERE g.asset=?""",
                (int(p["id"]),),
            ).fetchone()
            if row:
                root = Path(self.state["dest"]).resolve()
                name = row["partner"] if row["kind"] == "video" and row["partner"] else row["output"]
                path = (root / name).resolve()
                if path.is_relative_to(root) and path.is_file():
                    try:
                        return base64.b64encode(
                            media.thumbnail(path, 1280 if p.get("large") else 300)
                        ).decode("ascii")
                    except Exception:
                        pass
            return ""
        raise ValueError(cmd)

    def close(self):
        self.cancel.set()
        self.resume.set()
        if self.worker:
            self.worker.join()


def serve():
    app = Library(appdata())
    try:
        for line in sys.stdin.buffer:
            request = {}
            try:
                request = json.loads(line)
                result = {"result": app.call(request["cmd"], **request.get("params", {}))}
            except Exception as exc:
                result = {"error": str(exc) or type(exc).__name__}
            result["id"] = request.get("id")
            print(json.dumps(result, ensure_ascii=True), flush=True)
    finally:
        app.close()


if __name__ == "__main__":
    serve()
