import errno
import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import model
import scan


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = model.connect(":memory:")
        self.addCleanup(self.db.close)
        model.init(self.db)
        self.calls = []

    def analyze(self, source=None):
        scan.analyze(self.db, source or self.root, lambda *a: self.calls.append(a), "en")
        for stage in {"hash", "match"}:
            events = [x for x in self.calls if x[0] == stage]
            self.assertEqual(sorted(events, key=lambda e: e[1]), events)
            self.assertEqual(events[-1][1], events[-1][2])
        return self.db.execute("SELECT * FROM assets ORDER BY id").fetchall()

    def test_preserve_original_and_dates_and_duplicate_flags(self):
        path = self.root / "Photos"
        path.mkdir()
        image = path / "臺南.jpg"
        Image.new("RGB", (4, 3), "orange").save(image)
        original = image.read_bytes()
        (path / "copy.jpg").write_bytes(original)
        (path / "Photo Details-1.csv").write_text(
            "imgName,fileChecksum,favorite,hidden,deleted,originalCreationDate,viewCount,importDate\n"
            '臺南.jpg,opaque,yes,yes,no,"Sunday August 13,2023 4:01 PM GMT",1,2024-01-01\n',
            encoding="utf-8-sig",
        )
        album = self.root / "Albums"
        album.mkdir()
        (album / "旅行.csv").write_text("imageName\n臺南.jpg\n", encoding="utf-16")
        a, b = self.analyze()
        self.assertEqual(a["sha"], hashlib.sha256(original).hexdigest())
        self.assertEqual(b["duplicate"], a["id"])
        self.assertEqual(b["imported"], "2024-01-01")
        self.assertEqual(b["date"], "2023-08-14T00:01:00+08:00")
        self.assertEqual(b["favorite"], 1)
        self.assertTrue(a["hidden"] and b["hidden"])
        self.assertEqual(tuple(self.db.execute("SELECT * FROM albums").fetchone()), ("旅行", b["id"]))
        self.assertEqual(image.read_bytes(), original)
        self.assertEqual(len(list(self.root.rglob("*"))), 6)

    @patch("media.Reader.read", return_value=("", "", ""))
    def test_part_local_and_global_zip_matching(self, _read):
        for part in (1, 2):
            zip_path = self.root / f"iCloud Photos Part {part} of 3.zip"
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("Photos/a.jpg", f"Photo {part}")
                refs = f"imgName;originalCreationDate\na.JPG;2020-0{part}-01 16:00:02Z\n"
                if part == 1:
                    refs += "b.mp4;2024-06-01 12:34:56Z\n"
                    archive.writestr("Albums/Test.csv", "Images\na.jpg\nb.mp4\n")
                else:
                    archive.writestr("Photos/b.mp4", "Movie")
                archive.writestr("Photos/Photo Details.csv", refs)
        a, b, c = self.analyze()
        self.assertEqual(a["date"], "2020-01-02T00:00:02+08:00")
        self.assertEqual(b["date"], "2020-02-02T00:00:02+08:00")
        self.assertEqual(c["origin"], "csv")
        self.assertEqual(
            [r[0] for r in self.db.execute("SELECT asset FROM albums ORDER BY asset")], [a["id"], c["id"]]
        )
        self.assertIn("missing parts", self.db.execute("SELECT reason FROM issues").fetchone()[0])
        with scan.SourceReader() as sources:
            for row, data in zip((a, b, c), (b"Photo 1", b"Photo 2", b"Movie")):
                with sources.open(row) as stream:
                    self.assertEqual(stream.read(), data)
        with scan.open_asset(a) as stream:
            self.assertEqual(stream.read(), b"Photo 1")
        self.assertEqual(len(list(self.root.rglob("*"))), 2)

    @patch("media.Reader.read", return_value=("", "", ""))
    def test_unsafe_entries_ignored_and_bad_crc_reported(self, _read):
        path = self.root / "part.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../bad.jpg", b"escape")
            archive.writestr("C:\\bad.jpg", b"drive")
            archive.writestr("broken.jpg", b"corrupt me")
            archive.writestr("ok.jpg", b"data")
            archive.writestr("Photo Details.csv", "imgName,originalCreationDate\nmissing.jpg,2021-01-01\n")
        path.write_bytes(path.read_bytes().replace(b"corrupt me", b"broken now"))
        assets = self.analyze(path)
        self.assertEqual([a["name"] for a in assets], ["ok.jpg"])
        issues = [r["reason"] for r in self.db.execute("SELECT * FROM issues")]
        self.assertEqual(len(issues), 4)
        self.assertTrue(any("CRC" in msg for msg in issues))

    @patch("media.Reader.read", return_value=("", "", ""))
    def test_checksums_and_ambiguous_names(self, _read):
        for part in ("A", "B"):
            directory = self.root / part
            directory.mkdir()
            (directory / "dup.jpg").write_bytes(part.encode())
            (directory / "ambiguous.jpg").write_bytes(b"other" + part.encode())
        (self.root / "details.csv").write_text(
            "imgName,originalCreationDate,fileChecksum,hidden\n"
            f"dup.jpg,2022-01-01,{hashlib.sha256(b'A').hexdigest()},no\n"
            "ambiguous.jpg,2021-01-01,mystery,yes\n"
        )
        a, b, c, d = self.analyze()
        self.assertEqual((a["match"], c["match"]), ("ambiguous", "ambiguous"))
        self.assertTrue(a["hidden"] and c["hidden"])
        self.assertEqual(b["match"], "matched")
        self.assertEqual(d["match"], "missing")
        self.assertEqual(a["date"], "")

    @patch("media.Reader.read")
    def test_live_identifier_privacy_date_and_heuristic(self, read):
        files = {
            "A.HEIC": ("2023-11-20T12:00:00+08:00", "ID123", ""),
            "B.MOV": ("", "ID123", ""),
            "C.jpg": ("2020-02-01T12:00:00Z", "", ""),
            "C.mov": ("2020-02-01T12:00:03Z", "", ""),
            "D.mov": ("", "", ""),
        }
        for name in files:
            (self.root / name).write_bytes(name.encode())
        (self.root / "Photo Details.csv").write_text(
            "imgName,originalCreationDate,deleted\nA.HEIC,2010-01-01,yes\n"
        )
        read.side_effect = lambda path: files[path.name]
        a, b, c, d, e = self.analyze()
        self.assertEqual(a["pair"], b["id"])
        self.assertEqual(b["pair"], a["id"])
        self.assertEqual(c["pair"], d["id"])
        self.assertFalse(e["pair"])
        self.assertTrue(a["conflict"])
        self.assertTrue(b["deleted"])
        self.assertEqual(b["date"], files["A.HEIC"][0])
        self.assertEqual(b["origin"], "pair")

    def test_cancel_discovery_without_partial_library(self):
        path = self.root / "Photos.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Photos/pic.jpg", b"1234")

        def cancel(stage, *args):
            if stage == "discover":
                raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            scan.analyze(self.db, path, cancel)
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0], 0)
        self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='scan_state'").fetchone())
        with patch("media.Reader.read", return_value=("", "", "")):
            scan.resume(self.db, path, lambda *args: None)

    @patch("media.Reader.read", return_value=("", "", ""))
    def test_resume_after_disconnection(self, read):
        path = self.root / "part.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for i in range(132):
                archive.writestr(f"Photos/{i}.jpg", f"asset {i}")
            archive.writestr("Photo Details.csv", "imgName,originalCreationDate\n0.jpg,2022-01-01\n")

        def interrupt(stage, n, *args):
            if stage == "hash" and n == 130:
                raise model.Cancelled

        index = self.root / "asset-index.sqlite"
        db = model.connect(index)
        try:
            model.init(db)
            with self.assertRaises(model.Cancelled):
                scan.analyze(db, path, interrupt)
        finally:
            db.close()
        db = model.connect(index)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM assets WHERE sha!=''").fetchone()[0], 130)

        def stop_match(stage, n, *args):
            if stage == "match" and n > 2:
                raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            scan.resume(db, path, stop_match)
        self.assertEqual(db.execute("SELECT count(*) FROM assets WHERE match='matched'").fetchone()[0], 0)
        for i in range(2):
            scan.resume(db, path, lambda *args: None)
        self.assertEqual(db.execute("SELECT count(*) FROM assets WHERE match='matched'").fetchone()[0], 1)
        self.assertEqual(read.call_count, 132)

    @patch("media.Reader.read", return_value=("", "", ""))
    def test_disconnected_source_stops_without_losing_inventory(self, read):
        (self.root / "test.jpg").write_bytes(b"placeholder")
        with patch("scan.SourceReader.open", side_effect=OSError(errno.EIO, "volume offline")):
            with self.assertRaises(OSError):
                scan.analyze(self.db, self.root, lambda *args: None)
        self.assertEqual(self.db.execute("SELECT count(*) FROM assets").fetchone()[0], 1)
        self.analyze()
        self.assertEqual(read.call_count, 1)

    @patch("shutil.disk_usage")
    def test_zip_no_temp_space_preserves_file_with_warning(self, usage):
        usage.return_value.free = 0
        path = self.root / "part.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Photos/Test.mov", b"not a real video")
        (row,) = self.analyze(path)
        self.assertIn("temp space", row["warning"])
        self.assertEqual(row["sha"], hashlib.sha256(b"not a real video").hexdigest())
        self.assertEqual(self.db.execute("SELECT count(*) FROM issues").fetchone()[0], 1)

    @patch("media.Reader.read")
    def test_identifier_takes_precedence_over_stem(self, read):
        names = {"a.heic": "", "a.mov": "uuid", "b.heic": "uuid"}
        for name in names:
            (self.root / name).write_bytes(name.encode())
        read.side_effect = lambda p: ("2020-01-01", names[p.name], "")
        still, mov, right = self.analyze()
        self.assertIsNone(still["pair"])
        self.assertEqual(mov["pair"], right["id"])
        self.assertEqual(right["pair"], mov["id"])


if __name__ == "__main__":
    unittest.main()
