import csv
import errno
import hashlib
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import model
import organize


def noop(*args):
    pass


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class OrganizeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "Output"
        self.db = model.connect(self.root / "db")
        self.addCleanup(self.db.close)
        model.init(self.db)
        self.options = dict(
            layout="month",
            zone="Asia/Taipei",
            rename=True,
            albums=True,
            duplicates=True,
            repair=False,
            jpeg=False,
        )

    def add(self, name, data=b"demo", **extra):
        n = self.db.execute("SELECT COUNT(*) FROM assets").fetchone()[0] + 1
        src = self.root / f"source-{n}"
        if "member" in extra:
            with zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr(extra["member"], data)
        else:
            src.write_bytes(data)
        values = dict(
            path=str(src),
            name=name,
            size=len(data),
            sha=hashlib.sha256(data).hexdigest(),
            kind="video" if name.endswith(".MOV") else "photo",
            **extra,
        )
        self.db.execute(
            f"INSERT INTO assets({','.join(values)}) VALUES({','.join('?' * len(values))})",
            list(values.values()),
        )
        self.db.commit()
        return src

    def start(self, progress=noop):
        organize.run(self.db, self.out, self.options, progress, "en")

    def rows(self):
        return self.db.execute("SELECT * FROM assets ORDER BY id").fetchall()

    def test_private_archive_and_related_albums(self):
        self.add("a.heic", member="Photos/a.heic", csv_date="2020-12-31T20:05:00Z", pair=2, favorite=1)
        self.add("other.MOV", data=b"video", pair=1)
        self.add("h.jpg", hidden=1, favorite=1)
        self.add("d.jpg", deleted=1, favorite=1)
        self.add("third.jpg", duplicate=1)
        self.db.executemany(
            "INSERT INTO albums VALUES(?,?)", [("Favorites", 1), ("Favorites", 1), ("hidden", 3), ("../a", 2)]
        )
        self.start()
        still, video, hidden, deleted, duplicate = self.rows()
        self.assertEqual(still["output"], "Photos/2021/01/20210101_040500_a.heic")
        self.assertEqual(video["output"], "Photos/2021/01/20210101_040500_a.MOV")
        self.assertEqual(video["origin"], "pair")
        self.assertEqual((self.out / video["output"]).read_bytes(), b"video")
        self.assertEqual(hidden["output"], "Private/Hidden/Unknown Date/h.jpg")
        self.assertEqual(deleted["output"], "Private/Deleted/Unknown Date/d.jpg")
        self.assertEqual(duplicate["output"], "Duplicates/Unknown Date/third.jpg")
        self.assertEqual([r["id"] for r in records(self.out / "Albums/Favorites.csv")], ["1"])
        self.assertEqual(len(list((self.out / "Albums").glob("*.csv"))), 3)
        self.assertEqual(len(records(self.out / "Reports/Files.csv")), 5)
        totals = {r["metric"]: r["count"] for r in records(self.out / "Reports/Summary.csv")}
        self.assertEqual(totals["live_pairs"], "1")

    def test_safe_names_collisions_and_formula(self):
        self.options.update(layout="flat", rename=False, albums=False)
        for name in ("CON.jpg", "a.jpg", "A.JPG", "a.MOV", "=1+2.jpg", "b:<x>.jpg", "../../a.jpg"):
            self.add(name)
        self.start()
        paths = {r["output"].lower() for r in self.rows()}
        self.assertEqual(len(paths), 7)
        self.assertIn("photos/_con.jpg", paths)
        self.assertIn("photos/b__x_.jpg", paths)
        self.assertEqual(len(list((self.out / "Photos").iterdir())), 7)
        self.assertEqual(records(self.out / "Reports/Files.csv")[4]["name"], "'=1+2.jpg")
        self.assertFalse((self.out / "Albums").exists())

    def test_plan_cancel_rolls_back(self):
        self.add("a.jpg")
        self.add("b.jpg")

        def stop(stage, current, total, detail=""):
            if stage == "plan" and current:
                raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            self.start(stop)
        self.assertFalse(any(self.out.iterdir()))
        self.start()
        self.assertTrue(all(row["status"] == "done" for row in self.rows()))

    def test_cancel_then_verified_resume(self):
        self.add("a.jpg")
        self.add("b.jpg", data=b"2" * (2 * 1024 * 1024))
        ticks = []

        def stop(stage, current, total, detail=""):
            if stage == "copy" and current:
                ticks.append(current)
                if len(ticks) == 2:
                    raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            self.start(stop)
        self.assertEqual([r["status"] for r in self.rows()], ["done", ""])
        first = self.out / self.rows()[0]["output"]
        self.assertEqual(list(first.parent.iterdir()), [first])
        first.write_bytes(b"user changes")
        self.start()
        self.assertEqual([r["status"] for r in self.rows()], ["error", "done"])
        self.assertEqual(first.read_bytes(), b"user changes")

    def test_repeat_and_dest_rejection(self):
        self.add("a.jpg")
        self.out.mkdir()
        unrelated = self.out / "a.jpg"
        unrelated.write_text("unrelated")
        with self.assertRaises(ValueError):
            self.start()
        self.assertEqual(unrelated.read_text(), "unrelated")
        self.out = self.root / "next"
        self.start()
        original = self.rows()[0]["output"]
        self.start()
        self.assertEqual(self.rows()[0]["output"], original)
        self.options["layout"] = "year"
        with self.assertRaises(ValueError):
            self.start()

    def test_failed_repair_restores_original_and_keeps_file_time(self):
        self.options.update(repair=True, layout="year")
        src = self.add("a.jpg", csv_date="2021-07-07T00:00:00Z")

        def fail(path, date):
            path.write_bytes(b"corrupt")
            raise OSError("test repair error")

        with patch("organize.media.available", return_value=True), patch("organize.media.Reader") as reader:
            reader.return_value.__enter__.return_value.repair.side_effect = fail
            self.start()
        row = self.rows()[0]
        self.assertEqual(row["output"], "Photos/2021/20210707_080000_a.jpg")
        out = self.out / row["output"]
        self.assertEqual(src.read_bytes(), b"demo")
        self.assertEqual(out.read_bytes(), b"demo")
        self.assertIn("test repair error", row["warning"])
        self.assertEqual(out.stat().st_mtime, datetime.fromisoformat(row["date"]).timestamp())

    def test_do_not_replace_existing_embedded_date_or_leak_private_jpeg(self):
        self.options.update(repair=True, jpeg=True)
        self.add("a.heic", csv_date="2021-07-07T00:00:00Z", embedded="2020-01-01T00:00:00+02:00", hidden=1)
        with (
            patch("organize.media.available", return_value=True),
            patch("organize.media.Reader") as reader,
            patch("organize.media.jpeg", side_effect=lambda src, dst: dst.write_bytes(b"jpeg")),
        ):
            self.start()
            reader.return_value.__enter__.return_value.repair.assert_not_called()
        row = self.rows()[0]
        self.assertEqual(row["conflict"], 1)
        self.assertTrue(row["output"].startswith("Private/Hidden/2020/01"))
        self.assertTrue((self.out / "Private/Compatible/Hidden/2020/01/20200101_000000_a.jpg").exists())
        self.assertFalse((self.out / "Compatible").exists())

    def test_checksum_change_never_published(self):
        src = self.add("a.jpg")
        src.write_bytes(b"fake")
        self.start()
        row = self.rows()[0]
        self.assertEqual(row["status"], "error")
        self.assertFalse(list(self.out.rglob("*.jpg")))

    def test_symlink_trap_on_resume(self):
        self.add("a.jpg")

        def stop(stage, current, total, detail=""):
            if stage == "copy":
                raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            self.start(stop)
        trap = self.root / "elsewhere"
        trap.mkdir()
        try:
            (self.out / "Photos").symlink_to(trap, target_is_directory=True)
        except OSError:
            self.skipTest("No symlink privilege")
        if not (self.out / "Photos").exists():
            self.skipTest("System did not create the requested link")
        self.start()
        self.assertEqual(self.rows()[0]["status"], "error")
        self.assertFalse(list(trap.iterdir()))

    def test_disk_full_stop_and_fast_resume(self):
        self.add("a.jpg")
        self.add("b.jpg")
        write = organize._write

        def full(row, *args):
            if row["id"] == 2:
                raise OSError(errno.ENOSPC, "test disk full")
            return write(row, *args)

        with patch("organize._write", side_effect=full), self.assertRaises(OSError) as caught:
            self.start()
        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertEqual([row["status"] for row in self.rows()], ["done", ""])
        with patch("organize._digest", wraps=organize._digest) as digest:
            self.start()
            first = self.out / self.rows()[0]["output"]
            self.assertNotIn(first, [c.args[0] for c in digest.call_args_list])
        self.assertTrue(all(row["status"] == "done" for row in self.rows()))

    def test_fat32_file_limit_does_not_apply_to_exfat(self):
        with patch("organize._filesystem", return_value="FAT32"):
            organize.check_volume(self.root, 2**32 - 1)
            with self.assertRaisesRegex(ValueError, "4 GiB"):
                organize.check_volume(self.root, 2**32)
        with patch("organize._filesystem", return_value="EXFAT"):
            organize.check_volume(self.root, 2**40)

    def test_unplugged_destination_stays_missing(self):
        self.add("a.jpg")

        def unplug(stage, current, total, detail=""):
            if stage == "copy" and self.out.is_dir():
                self.out.rename(self.root / "detached")

        with self.assertRaises(OSError) as caught:
            self.start(unplug)
        self.assertEqual(caught.exception.errno, errno.ENODEV)
        self.assertFalse(self.out.exists())
        (self.root / "detached").rename(self.out)
        self.start()
        self.assertEqual(self.rows()[0]["status"], "done")

    def test_crash_before_checkpoint_recognizes_identical_output(self):
        self.add("a.jpg")
        self.add("b.jpg")
        self.start()
        # Simulate a lost SQLite transaction after two successful renames.
        self.db.execute("UPDATE copies SET output_hash=NULL, output_stat=NULL")
        self.db.execute("UPDATE assets SET status=''")
        self.db.commit()
        changed = self.out / self.rows()[1]["output"]
        changed.write_bytes(b"user changes")
        self.start()
        self.assertEqual([row["status"] for row in self.rows()], ["done", "error"])
        self.assertEqual(changed.read_bytes(), b"user changes")

    def test_report_cancel_keeps_original_csv_metadata(self):
        self.add("a.jpg")
        self.db.execute("CREATE TABLE details (id INTEGER PRIMARY KEY, name TEXT, view_count TEXT)")
        self.db.execute("INSERT INTO details VALUES(1,'missing.jpg','12')")
        self.db.commit()

        def stop(stage, current, total, detail=""):
            if stage == "report" and detail == "Summary.csv":
                raise model.Cancelled

        with self.assertRaises(model.Cancelled):
            self.start(stop)
        self.start()
        self.assertEqual(records(self.out / "Reports/Details.csv")[0]["view_count"], "12")
