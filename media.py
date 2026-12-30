"""Capture dates, local thumbnails and verified metadata writes on working copies."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener

    register_heif_opener(thumbnails=False, depth_images=False, aux_images=False, decode_threads=2)
except ImportError:
    pass  # Still allow JPEG libraries to be opened without a working HEIF decoder.

_TOOLS = Path(__file__).resolve().parent / "tools"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MONTHS = {
    month: number for number, month in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)
}
_APPLE_DATE = re.compile(
    r"(?:[a-z]+,? )?([a-z]+) (\d{1,2}),?\s*(\d{4}),? (?:at )?"
    r"(\d{1,2}:\d{2}(?::\d{2})?) ?(AM|PM)?",
    re.I,
)
_CLOCK = re.compile(r"\d{1,2}:\d{2}:\d{2}")
_ZONE = re.compile(r"(?:GMT|UTC)\s*([+-]\d{1,2}(?::?\d\d)?)?", re.I)
_VIDEO = {
    ".mov",
    ".mp4",
    ".m4v",
    ".3gp",
    ".avi",
    ".mkv",
    ".mts",
    ".webm",
    ".m2ts",
    ".3g2",
    ".mpeg",
    ".mpg",
    ".wmv",
}


def _tool(name):
    exe = name + (".exe" if os.name == "nt" else "")
    bundled = _TOOLS / exe
    return str(bundled) if bundled.is_file() else shutil.which(exe)


def available():
    return bool(_tool("exiftool"))


def _parse(raw):
    """Read ISO, EXIF and Apple CSV dates, independent of the OS locale."""
    if not isinstance(raw, str) or len(raw) > 128:
        return None
    value = " ".join(raw.split())
    if not value or value.startswith("0000"):
        return None
    zone = _ZONE.search(value)
    suffix = ""
    if zone:
        offset = zone[1] or "+00"
        parts = offset[1:].replace(":", "")
        if len(parts) <= 2:
            parts += "00"
        suffix = offset[0] + parts.zfill(4)
        value = (value[: zone.start()] + value[zone.end() :]).strip()
    try:
        match = _APPLE_DATE.fullmatch(value)
        if match:
            month, day, year, clock, period = match.groups()
            value = f"{year}-{_MONTHS[month[:3].lower()]:02}-{int(day):02} {clock}"
        else:
            value = re.sub(r"(?:星期|週)[日一二三四五六天]", "", value)
            period = "AM" if "上午" in value else "PM" if "下午" in value else ""
            value = value.replace("上午", "").replace("下午", "").replace("日", " ")
            value = re.sub(
                r"^(\d{4})[:年/-](\d{1,2})[:月/-](\d{1,2})",
                lambda m: f"{m[1]}-{int(m[2]):02}-{int(m[3]):02}",
                value,
            )
        value = " ".join(value.split())
        hour = re.search(r"([ T])(\d{1,2}):", value)
        if hour:
            h = int(hour[2])
            if period:
                if not 1 <= h <= 12:
                    return None
                h = h % 12 + (12 if period.upper() == "PM" else 0)
            value = value[: hour.start(2)] + f"{h:02}" + value[hour.end(2) :]
        value = re.sub(r" ([+-]\d{2}:?\d{2})$", r"\1", value)
        stamp = datetime.fromisoformat(value + suffix)
        # Boundary years are placeholders and can overflow during zone conversion.
        return stamp if 1 < stamp.year < 9999 else None
    except (KeyError, ValueError, OverflowError):
        return None


def resolve(embedded, csv_date, zone):
    """Prefer the embedded wall clock. 'Z' denotes a UTC QuickTime integer."""
    local = ZoneInfo(zone)
    camera = _parse(embedded)
    apple = _parse(csv_date)
    if camera:
        if not camera.tzinfo:
            camera = camera.replace(tzinfo=local)
        elif embedded.endswith("Z"):
            camera = camera.astimezone(local)
    if apple:
        apple = apple.astimezone(local) if apple.tzinfo else apple.replace(tzinfo=local)
    conflict = False
    if camera and apple:
        # Many exports omit seconds. Never discard more precise camera time.
        def comparable(dt):
            return dt.astimezone(timezone.utc).replace(
                second=dt.second if _CLOCK.search(csv_date) else 0, microsecond=0
            )

        conflict = comparable(camera) != comparable(apple)
    if camera:
        return camera.isoformat(), "embedded", conflict
    if apple:
        return apple.isoformat(), "csv", False
    return "", "", False


_READ = (
    "-j",
    "-G1",
    "-FileType",
    "-MIMEType",
    "-Error",
    "-DateTimeOriginal",
    "-OffsetTimeOriginal",
    "-SubSecTimeOriginal",
    "-CreateDate",
    "-OffsetTimeDigitized",
    "-CreationDate",
    "-TrackCreateDate",
    "-MediaCreateDate",
    "-ContentIdentifier",
)


def _capture(tags):
    """Use the best available local date before falling back to UTC movie times."""
    for tag in (
        "ExifIFD:DateTimeOriginal",
        "Keys:CreationDate",
        "UserData:DateTimeOriginal",
        "XMP-exif:DateTimeOriginal",
        "ExifIFD:CreateDate",
        "XMP-xmp:CreateDate",
    ):
        value = _parse(tags.get(tag))
        if not value:
            continue
        if tag.startswith("ExifIFD:"):
            original = tag == "ExifIFD:DateTimeOriginal"
            offset = tags.get("ExifIFD:OffsetTime" + ("Original" if original else "Digitized"))
            if isinstance(offset, str) and offset and not value.tzinfo:
                value = _parse(value.isoformat() + offset) or value
            sub = str(tags.get("ExifIFD:SubSecTimeOriginal", ""))
            if original and sub.isdecimal():
                value = value.replace(microsecond=int(sub[:6].ljust(6, "0")))
        return value.isoformat()
    # -api QuickTimeUTC is deliberately off. Never convert via the host timezone.
    for tag in ["QuickTime:CreateDate"] + sorted(
        k for k in tags if k.endswith((":TrackCreateDate", ":MediaCreateDate"))
    ):
        value = _parse(tags.get(tag))
        if value:
            return value.isoformat() if value.tzinfo else value.isoformat() + "Z"
    return ""


def _identity(tags):
    return (
        str(tags.get("Apple:ContentIdentifier") or tags.get("Keys:ContentIdentifier") or "")
        .strip()
        .casefold()
    )


def _pillow_date(path):
    with Image.open(path) as im:
        exif = im.getexif().get_ifd(34665)
        return _capture(
            {
                f"ExifIFD:{key}": exif[number]
                for number, key in [
                    (36867, "DateTimeOriginal"),
                    (36881, "OffsetTimeOriginal"),
                    (37521, "SubSecTimeOriginal"),
                    (36868, "CreateDate"),
                    (36882, "OffsetTimeDigitized"),
                ]
                if number in exif
            }
        )


class Reader:
    """Single-worker ExifTool session. Reuse one per scan or copy job."""

    def __init__(self):
        self.executable = _tool("exiftool")
        self.proc = None
        self.serial = 0
        self.worker = ThreadPoolExecutor(max_workers=1)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._close()
        self.worker.shutdown()

    def _close(self, abort=False):
        proc, self.proc = self.proc, None
        if not proc:
            return
        try:
            if abort:
                proc.kill()
            else:
                proc.stdin.write(b"-stay_open\nFalse\n")
            proc.stdin.close()
            proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait()
        finally:
            proc.stdout.close()

    @staticmethod
    def _response(stream, end):
        lines = []
        length = 0
        while True:
            line = stream.readline(1 << 20)
            if line.strip() == end:
                return lines
            length += len(line)
            if not line or length > 1 << 20:
                raise OSError("ExifTool 回應異常 / Invalid ExifTool response")
            lines.append(line)

    def _request(self, path, *args, timeout=90):
        filename = str(Path(path).absolute())
        if any(c in filename for c in "\r\n\0"):
            raise ValueError("檔名含換行符號 / Invalid filename")
        if not self.executable:
            raise OSError("找不到 ExifTool / Missing ExifTool")
        if self.proc is None:
            command, cwd = [self.executable], None
            # The supplied Windows launcher may narrow its absolute path to
            # the OS code page. Launch its Perl directly with a relative script
            # path so Chinese installation paths also work on English Windows.
            runtime = _TOOLS / "exiftool_files"
            if os.name == "nt" and (runtime / "perl.exe").is_file():
                cwd = runtime
                command = [str(runtime / "perl.exe"), "-Ilib", "exiftool.pl"]
            self.proc = subprocess.Popen(
                [*command, "-config", "", "-charset", "filename=UTF8", "-stay_open", "True", "-@", "-"],
                cwd=cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        self.serial += 1
        end = f"{{ready{self.serial}}}".encode()
        commands = [
            "-q",
            "-q",
            "-charset",
            "filename=UTF8",
            "-api",
            "LargeFileSupport=1",
            "-echo3",
            "rc=${status}",
            *args,
            filename,
            f"-execute{self.serial}",
            "",
        ]
        try:
            self.proc.stdin.write("\n".join(commands).encode())
            self.proc.stdin.flush()
            lines = self.worker.submit(self._response, self.proc.stdout, end).result(timeout)
        except TimeoutError as exc:
            self._close(abort=True)
            raise OSError("ExifTool 逾時 / ExifTool timed out") from exc
        except OSError:
            self._close(abort=True)
            raise
        if not lines or lines.pop().strip() != b"rc=0":
            raise OSError("ExifTool 無法處理檔案 / ExifTool failed")
        return b"".join(lines)

    def _tags(self, path):
        result = json.loads(self._request(path, *_READ))
        if (
            not result
            or result[0].get("ExifTool:Error")
            or result[0].get("File:MIMEType", "").startswith("text/")
        ):
            raise ValueError("無法讀取中繼資料 / Cannot read metadata")
        return result[0]

    def read(self, path):
        try:
            tags = self._tags(path)
            return _capture(tags), _identity(tags), ""
        except (OSError, ValueError, TypeError) as error:
            date = ""
            if Path(path).suffix.lower() not in _VIDEO:
                try:
                    date = _pillow_date(path)
                except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError):
                    pass
            return date, "", str(error)

    def repair(self, path, date):
        """Only use on a fresh work copy; caller discards it if verification fails."""
        value = datetime.fromisoformat(date)
        if not value.tzinfo:
            raise ValueError("拍攝時間缺少時區 / Missing time zone")
        tags = self._tags(path)
        if _capture(tags):
            return False
        fmt = tags.get("File:FileType")
        video = fmt in {"MOV", "MP4", "M4V"}
        wall = value.strftime("%Y:%m:%d %H:%M:%S")
        offset = value.isoformat(timespec="seconds")[-6:]
        if video:
            utc = value.astimezone(timezone.utc).strftime("%Y:%m:%d %H:%M:%S")
            args = [f"-QuickTime:CreateDate={utc}", f"-Keys:CreationDate={wall}{offset}"]
        elif fmt in {"JPEG", "HEIC", "HEIF", "AVIF", "PNG", "TIFF", "WEBP"}:
            args = [f"-EXIF:DateTimeOriginal={wall}", f"-EXIF:OffsetTimeOriginal={offset}"]
            if value.microsecond:
                args.append(f"-EXIF:SubSecTimeOriginal={value.microsecond:06}")
        else:
            raise ValueError("不支援的寫入格式 / Unsupported metadata format")
        self._request(path, "-overwrite_original", *args, timeout=1800)
        updated = self._tags(path)
        if (
            _capture(updated) != (value.replace(microsecond=0) if video else value).isoformat()
            or _identity(tags) != _identity(updated)
            or (video and updated.get("QuickTime:CreateDate") != utc)
        ):
            raise ValueError("拍攝時間或原況識別碼驗證失敗 / Date or Live Photo ID verification failed")
        return True


def repair(path, date):
    with Reader() as reader:
        return reader.repair(path, date)


def _rgb(image):
    if image.mode == "RGB":
        return image
    if "A" in image.getbands() or "transparency" in image.info:
        rgba = image.convert("RGBA")
        result = Image.new("RGB", image.size, "white")
        result.paste(rgba, mask=rgba.getchannel("A"))
        return result
    return image.convert("RGB")


def jpeg(src, dst):
    """Write an additional JPEG, retaining capture time, not proprietary offsets."""
    with Image.open(src) as image:
        ImageOps.exif_transpose(image, in_place=True)
        tags = image.getexif().get_ifd(34665)
        portable = Image.Exif()
        capture = {key: tags[key] for key in (36867, 36868, 36881, 36882, 37521, 37522) if key in tags}
        if capture:
            portable[34665] = capture
        _rgb(image).save(dst, "JPEG", quality=92, exif=portable, icc_profile=image.info.get("icc_profile"))


def _bitmap_image(handle):
    """Read the shell's HBITMAP as a top-down 32-bit DIB, regardless of pixel format."""
    import ctypes as c
    import struct

    class Bitmap(c.Structure):
        _fields_ = [
            ("kind", c.c_long),
            ("width", c.c_long),
            ("height", c.c_long),
            ("stride", c.c_long),
            ("planes", c.c_ushort),
            ("depth", c.c_ushort),
            ("bits", c.c_void_p),
        ]

    gdi = c.WinDLL("gdi32")
    info = Bitmap()
    if not gdi.GetObjectW(handle, c.sizeof(info), c.byref(info)):
        raise OSError("GetObjectW")
    w, h = info.width, info.height
    if not (0 < w <= 2048 and 0 < h <= 2048) or (w, h) == (1, 1):
        raise OSError("無效的縮圖尺寸 / Invalid thumbnail dimensions")
    buf = c.create_string_buffer(w * h * 4)
    header = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, len(buf), 0, 0, 0, 0)
    gdi.CreateCompatibleDC.restype = c.c_void_p
    dc = c.c_void_p(gdi.CreateCompatibleDC(None))
    if not dc:
        raise OSError("CreateCompatibleDC")
    try:
        if gdi.GetDIBits(dc, handle, 0, h, buf, c.create_string_buffer(header), 0) != h:
            raise OSError("GetDIBits")
        return Image.frombytes("RGB", (w, h), buf.raw, "raw", "BGRX")
    finally:
        gdi.DeleteDC(dc)


def _shell_thumbnail(path, size):
    """Ask Windows for a real thumbnail, never a placeholder program icon."""
    import ctypes as c
    from ctypes.wintypes import SIZE
    from uuid import UUID

    ptr = c.c_void_p
    factory, bitmap = ptr(), ptr()
    iid = UUID("bcc18b79-ba16-442f-80c4-8a59c30c463b").bytes_le
    c.OleDLL("ole32").CoInitializeEx(None, 2)
    try:
        c.OleDLL("shell32").SHCreateItemFromParsingName(
            c.c_wchar_p(str(Path(path).absolute())), None, iid, c.byref(factory)
        )
        table = c.cast(factory, c.POINTER(c.POINTER(ptr))).contents
        try:
            # IShellItemImageFactory::GetImage with SIIGBF_THUMBNAILONLY
            get = c.WINFUNCTYPE(c.HRESULT, ptr, SIZE, c.c_uint, ptr)(table[3])
            get(factory, SIZE(size, size), 8, c.byref(bitmap))
            return _bitmap_image(bitmap)
        finally:
            if bitmap:
                c.windll.gdi32.DeleteObject(bitmap)
            c.WINFUNCTYPE(c.c_ulong, ptr)(table[2])(factory)
    finally:
        c.windll.ole32.CoUninitialize()


def _preview_bytes(image):
    result = io.BytesIO()
    _rgb(image).save(result, "JPEG", quality=83)
    return result.getvalue()


def thumbnail(path, size):
    """Generate a bounded, correctly oriented JPEG with no embedded metadata."""
    size = min(1600, max(32, int(size)))
    video = Path(path).suffix.lower() in _VIDEO
    if not video:
        try:
            with Image.open(path) as image:
                image.thumbnail((size, size), Image.Resampling.LANCZOS)
                ImageOps.exif_transpose(image, in_place=True)
                return _preview_bytes(image)
        except OSError:
            if os.name != "nt":
                raise
    if os.name == "nt":
        try:
            return _preview_bytes(_shell_thumbnail(path, size))
        except OSError:
            if not video:
                raise
    ffmpeg = _tool("ffmpeg")
    if not ffmpeg:
        raise ValueError("無法預覽影片 / Video preview unavailable")
    return subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-threads",
            "1",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            f"scale={size}:{size}:force_original_aspect_ratio=decrease",
            "-c:v",
            "mjpeg",
            "-threads",
            "1",
            "-f",
            "image2pipe",
            "-",
        ],
        check=True,
        timeout=20,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=_NO_WINDOW,
    ).stdout
