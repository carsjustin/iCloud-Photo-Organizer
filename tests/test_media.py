import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import media


class DateTests(unittest.TestCase):
    def test_apple_english_locale_independent(self):
        for date in (
            "Sunday August 13,2023 4:01 PM GMT",
            "Sunday, August 13, 2023 4:01\u202fPM GMT",
            "Aug 13, 2023 16:01 UTC",
            "2023-08-13T16:01:00Z",
            "2023-08-13 16:01:00 +0000",
            "August 13, 2023 at 4:01 PM GMT",
            "2023年8月14日 星期一 GMT+8 上午12:01",
        ):
            with self.subTest(date=date):
                self.assertEqual(
                    media.resolve("", date, "Asia/Taipei"), ("2023-08-14T00:01:00+08:00", "csv", False)
                )

    def test_midnight_and_noon(self):
        for period, expected in (("AM", "00"), ("PM", "12")):
            self.assertEqual(
                media.resolve("", f"January 1,2020 12:00 {period} GMT", "UTC")[0],
                f"2020-01-01T{expected}:00:00+00:00",
            )

    def test_invalid_dates(self):
        for date in (
            "",
            "Yesterday",
            "2010:02:29 00:00:00",
            "0000:00:00 00:00:00",
            "2021-12-02 10:00:00+25:00",
            "June 11,2024 25:61 PM GMT",
            "9999-12-31T23:59:59Z",
            "0001-01-01",
            "A" * 5000,
        ):
            self.assertEqual(media.resolve(date, date, "Asia/Taipei"), ("", "", False))

    def test_embedded_priority_conflict_and_subminute(self):
        photo = "2025-01-01T00:01:59.025000+09:00"
        self.assertEqual(media.resolve(photo, "Dec 31,2024 3:01 PM GMT", "UTC"), (photo, "embedded", False))
        self.assertEqual(media.resolve(photo, "2024-12-31T15:01:01Z", "UTC"), (photo, "embedded", True))
        self.assertEqual(
            media.resolve("2023-08-14T00:01:07", "2023-08-13T16:01Z", "Asia/Taipei"),
            ("2023-08-14T00:01:07+08:00", "embedded", False),
        )

    def test_video_timestamp_and_dst(self):
        zone = "America/New_York"
        date = media._capture({"QuickTime:CreateDate": "2024:01:01 01:00:00"})
        self.assertEqual(media.resolve(date, "", zone)[0], "2023-12-31T20:00:00-05:00")
        self.assertEqual(media.resolve("", "2024-07-01T01:00Z", zone)[0], "2024-06-30T21:00:00-04:00")
        self.assertEqual(
            media._identity({"Apple:ContentIdentifier": "AABA-BBCC"}),
            media._identity({"Keys:ContentIdentifier": "aaba-bbcc"}),
        )


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.date = "2024-09-01T00:05:04.005000+08:00"

    def test_orientation_and_fallback(self):
        path = self.root / "直式 photos.jpg"
        tags = Image.Exif()
        tags[274] = 6
        tags[34665] = {36867: "2024:09:01 00:05:04", 36881: "+08:00", 37521: "005"}
        Image.new("RGB", (100, 40), "green").save(path, exif=tags)
        with media.Reader() as reader:
            reader.executable = None
            embedded, identifier, warning = reader.read(path)
            self.assertEqual((embedded, identifier), (self.date, ""))
            self.assertIn("ExifTool", warning)
            self.assertEqual(reader.read(self.root / "unknown.mov")[0], "")
        with Image.open(io.BytesIO(media.thumbnail(path, 50))) as im:
            self.assertEqual(im.size, (20, 50))
            self.assertFalse(im.getexif())
        out = self.root / "output.tmp"
        media.jpeg(path, out)
        with Image.open(out) as im:
            self.assertEqual((im.format, im.size), ("JPEG", (40, 100)))
        self.assertEqual(media._pillow_date(out), self.date)

    @unittest.skipUnless(os.name == "nt", "Requires Windows GDI")
    def test_windows_bitmap_preview(self):
        import ctypes as c

        gdi = c.WinDLL("gdi32")
        gdi.CreateBitmap.restype = c.c_void_p
        bitmap = c.c_void_p(gdi.CreateBitmap(100, 80, 1, 32, b"\x00\x00\xff\xff" * 8000))
        try:
            preview = media._bitmap_image(bitmap)
            self.assertEqual(preview.size, (100, 80))
            self.assertEqual(preview.getpixel((0, 0)), (255, 0, 0))
        finally:
            gdi.DeleteObject(bitmap)

    @unittest.skipUnless(media.available(), "Needs ExifTool")
    def test_verified_repair_and_existing_exif_preservation(self):
        with media.Reader() as reader:
            for extension in ("jpg", "png", "webp", "heic"):
                if "." + extension not in Image.registered_extensions():
                    continue
                with self.subTest(extension=extension):
                    path = self.root / ("時間 測試." + extension)
                    Image.new("RGB", (128, 80), "blue").save(path)
                    self.assertEqual(reader.read(path), ("", "", ""))
                    self.assertTrue(reader.repair(path, self.date))
                    self.assertEqual(reader.read(path), (self.date, "", ""))
                    before = path.read_bytes()
                    self.assertFalse(reader.repair(path, "2020-09-05T10:05:30+05:00"))
                    self.assertEqual(path.read_bytes(), before)
                    with Image.open(io.BytesIO(media.thumbnail(path, 80))) as image:
                        self.assertEqual(image.size, (80, 50))
            # Bad assets must not break the session, and the response must be bounded.
            corrupt = self.root / "corrupt.jpg"
            corrupt.write_bytes(b"invalid")
            self.assertTrue(reader.read(corrupt)[2])
            self.assertEqual(reader.read(path), (self.date, "", ""))

    @unittest.skipUnless(media.available() and shutil.which("ffmpeg"), "Needs ExifTool and FFmpeg")
    def test_quicktime_keeps_content_identifier_and_writes_utc(self):
        path = self.root / "Test.mov"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=red:size=160x90",
                "-t",
                "1",
                "-threads",
                "1",
                str(path),
            ],
            check=True,
        )
        with media.Reader() as reader:
            reader._request(path, "-overwrite_original", "-Keys:ContentIdentifier=ABC-123")
            self.assertEqual(reader.read(path), ("", "abc-123", ""))
            self.assertTrue(reader.repair(path, self.date))
            self.assertEqual(reader.read(path), ("2024-09-01T00:05:04+08:00", "abc-123", ""))
            self.assertEqual(reader._tags(path)["QuickTime:CreateDate"], "2024:08:31 16:05:04")
            self.assertFalse(reader.repair(path, "2020-02-01T00:00:30+03:00"))
        with Image.open(io.BytesIO(media.thumbnail(path, 80))) as image:
            if os.name == "nt":
                self.assertLessEqual(max(image.size), 80)
            else:
                self.assertEqual(image.size, (80, 45))


if __name__ == "__main__":
    unittest.main()
