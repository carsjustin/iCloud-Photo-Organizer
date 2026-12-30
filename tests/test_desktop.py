"""Controller and crash tests. Isolated from the user's session and files."""

import csv
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import desktop
import model

OPTIONS = dict(
    layout="month", rename=False, zone="Asia/Taipei", repair=False, duplicates=False, albums=True, jpeg=False
)


def interrupt(root, stage):
    class Crash(desktop.Library):
        def tick(self, step, current, total, detail=""):
            if step == stage and current == 130:
                os._exit(42)  # skip finally/close and leave SQLite's journal to recover
            super().tick(step, current, total, detail)

    lib = Crash(root / "cache")
    with patch("media.Reader.read", return_value=("", "", "")):
        if stage == "hash":
            lib.call("scan", path=str(root / "photos"))
        else:
            lib.call("run", path=str(root / "dest"), options=OPTIONS)
        lib.worker.join()


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cache = self.root / "cache"
        self.src = self.root / "photos"
        self.dest = self.root / "dest"
        self.src.mkdir()
        self.dest.mkdir()
        self.app = desktop.Library(self.cache)
        self.addCleanup(self.app.close)

    def images(self, count):
        with (self.src / "Photo Details.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["imgName", "originalCreationDate", "hidden"])
            for i in range(count):
                name = f"海邊 {i:04d}.png"
                Image.new("RGB", (24, 16), (i % 256, 48, 99)).save(self.src / name)
                writer.writerow([name, "2023-12-31T22:30:00Z", "yes" if i == 0 else "no"])

    def wait(self, phase):
        self.app.worker.join(40)
        self.assertEqual(self.app.state["phase"], phase, self.app.state)

    def test_gui_boundaries_and_reload(self):
        self.images(27)
        self.assertEqual(self.app.call("init")["lang"], "zh")
        self.app.call("language", value="en")
        self.app.call("scan", path=str(self.src))
        self.wait("ready")
        with self.assertRaises(ValueError):
            self.app.call("destination", path=str(self.src))
        with patch("desktop.shutil.disk_usage") as disk:
            disk.return_value.free = 0
            with self.assertRaisesRegex(ValueError, "space"):
                self.app.call("run", path=str(self.dest), options=OPTIONS)
        self.app.call("run", path=str(self.dest), options=OPTIONS)
        self.wait("complete")
        app = desktop.Library(self.cache)
        self.assertEqual(app.lang, "en")
        self.assertEqual(app.call("folders"), [["Photos/2024/01", 26]])
        self.assertEqual(app.call("thumb", id=1), "")
        self.assertTrue(app.call("thumb", id=2))
        self.assertEqual(len(app.call("page", folder="Photos/2024/01", offset=24)), 2)
        dest = Path(app.state["dest"])
        app.call("verify")
        app.worker.join(30)
        self.assertEqual(app.state["audit"]["checked"], 27)
        self.assertEqual(app.state["audit"]["failed"], 0)
        next(dest.rglob("*.png")).write_bytes(b"change")
        app.call("verify")
        app.worker.join(30)
        self.assertEqual(app.state["audit"]["failed"], 1)
        app.call("reset")
        self.assertTrue((dest / "Reports/Files.csv").is_file())
        self.assertEqual(len(list(self.src.glob("*.png"))), 27)

    def test_empty_library_allows_another_source(self):
        self.app.call("scan", path=str(self.src))
        self.wait("welcome")
        self.assertIn("message", self.app.state)
        self.images(1)
        self.app.call("scan", path=str(self.src))
        self.wait("ready")

    def test_checkpoint_after_process_exit(self):
        self.images(135)
        for stage, phase in (("hash", "interrupted"), ("copy", "stopped")):
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from tests.test_desktop import interrupt, Path; import sys; interrupt(Path(sys.argv[1]),sys.argv[2])",
                    str(self.root),
                    stage,
                ],
                timeout=60,
            )
            self.assertEqual(result.returncode, 42)
            self.app = desktop.Library(self.cache)
            self.assertEqual(self.app.state["phase"], phase)
            with closing(model.connect(self.app.index)) as db:
                cond = "sha!=''" if stage == "hash" else "status='done'"
                count = db.execute(f"SELECT count(*) FROM assets WHERE {cond}").fetchone()[0]
                self.assertGreaterEqual(count, 128)
            if stage == "hash":
                self.app.call("scan")
                self.wait("ready")
            else:
                self.app.call("run")
                self.wait("complete")
        self.assertEqual(self.app.state["stats"]["done"], 135)
        self.assertEqual(len(list(self.dest.rglob("*.png"))), 135)
        self.assertEqual(self.app.state["stats"]["errors"], 0)


if __name__ == "__main__":
    unittest.main()
