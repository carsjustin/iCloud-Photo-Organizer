"""Plan and publish an offline library. Only files in the output directory are written."""

import csv
import errno
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path, PurePosixPath

import media
import scan
from model import Cancelled

_DEVICES = re.compile(r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])$", re.I)
_JPEG_SOURCES = {".heic", ".heif", ".avif"}
_BLOCK = 1024 * 1024
_STORAGE_ERRORS = {
    getattr(errno, name, -1)
    for name in (
        "ENOSPC",
        "EDQUOT",
        "ENODEV",
        "ENXIO",
        "ESTALE",
        "EIO",
        "EROFS",
        "ENOTCONN",
        "ENETDOWN",
        "ENETUNREACH",
        "ECONNRESET",
        "ETIMEDOUT",
        "EACCES",
        "EPERM",
    )
}
_WINDOWS_STORAGE_ERRORS = {
    15,
    19,
    20,
    21,
    23,
    31,
    39,
    53,
    58,
    59,
    64,
    67,
    112,
    121,
    995,
    1117,
    1167,
    1231,
    1295,
    1816,
}


def _filesystem(dest):
    """Only a known volume type is grounds to reject an otherwise usable path."""
    if os.name == "nt":
        import ctypes

        api = ctypes.windll.kernel32
        root = ctypes.create_unicode_buffer(32768)
        name = ctypes.create_unicode_buffer(256)
        if api.GetVolumePathNameW(str(Path(dest).absolute()), root, len(root)) and api.GetVolumeInformationW(
            root.value, None, 0, None, None, None, name, len(name)
        ):
            return name.value.upper()
    return ""


def check_volume(dest: Path, largest_bytes: int, lang="zh"):
    if largest_bytes >= 2**32 and _filesystem(dest) in {"FAT", "FAT16", "FAT32"}:
        raise ValueError(
            "A file is at least 4 GiB. Choose an NTFS or exFAT drive."
            if lang == "en"
            else "有檔案達 4 GiB，超過 FAT32 單檔限制。請選擇 NTFS 或 exFAT 磁碟。"
        )


def _storage_failure(exc):
    return isinstance(exc, OSError) and (
        exc.errno in _STORAGE_ERRORS or getattr(exc, "winerror", 0) in _WINDOWS_STORAGE_ERRORS
    )


def _signature(path):
    """Cheap resume check. If attributes changed, fall back to a full hash."""
    st = path.stat(follow_symlinks=False)
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def _safe(name):
    """A single portable component, allowing room for a suffix even on UTF-8 volumes."""
    s = unicodedata.normalize("NFC", name)
    s = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", s).strip(" .")
    s = s.encode("utf-8", "replace")[:120].decode("utf-8", "ignore").rstrip(" .") or "_"
    return "_" + s if _DEVICES.match(s.split(".", 1)[0].rstrip()) else s


def _directory(dest, rel):
    current = dest
    for part in ["", *PurePosixPath(rel).parts]:
        current /= part
        if not current.exists():
            if not part:
                # Don't recreate a lost mount point on the host filesystem.
                raise OSError(errno.ENODEV, str(dest))
            current.mkdir(exist_ok=True)
        if current.is_symlink() or os.path.isjunction(current) or not current.is_dir():
            raise OSError(f"Unsafe folder / 不安全的資料夾 {current}")
    return current


@contextmanager
def _staged(target):
    """Keep original suffix for ExifTool and stage on the same volume as target."""
    fd, path = tempfile.mkstemp(prefix=".LumaSort-partial-", suffix=target.suffix, dir=target.parent)
    os.close(fd)
    tmp = Path(path)
    try:
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)


def _publish(tmp, target, digest, tick):
    # After a hard shutdown, publication can have beaten the SQLite checkpoint.
    # Recompute what we would have written and accept only an identical file.
    if os.path.lexists(target) and _digest(target, tick) == digest:
        return
    # rename refuses an existing target on Windows. POSIX rename would replace it.
    if os.name == "nt":
        os.rename(tmp, target)
    else:
        os.link(tmp, target)


def _digest(path, tick):
    if path.is_symlink() or not path.is_file():
        raise OSError(f"Unsafe file / 不安全的檔案 {path}")
    with path.open("rb") as stream:
        return _stream_hash(stream, tick)


def _stream_hash(stream, tick, out=None, expected=None):
    checksum = hashlib.sha256()
    while chunk := stream.read(_BLOCK):
        if out is not None:
            if out.tell() + len(chunk) > expected:
                raise ValueError("來源大小已變更 / Source size changed")
            out.write(chunk)
        checksum.update(chunk)
        if out is not None and expected >= 64 * _BLOCK:
            tick(out.tell())
        else:
            tick()
    return checksum.hexdigest()


def _timestamp(path, date):
    """Leave embedded metadata alone. Set modification time and Windows creation time."""
    stamp = datetime.fromisoformat(date).timestamp()
    os.utime(path, (stamp, stamp))
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        filetime = ctypes.c_uint64(round(stamp * 10_000_000) + 116444736000000000)
        with path.open("r+b") as stream:
            handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
            if not ctypes.windll.kernel32.SetFileTime(handle, ctypes.byref(filetime), None, None):
                raise ctypes.WinError()


def _folder(group, date, options):
    if any(r["deleted"] for r in group):
        folder = "Private/Deleted"
    elif any(r["hidden"] for r in group):
        folder = "Private/Hidden"
    elif options["duplicates"] and all(r["duplicate"] for r in group):
        folder = "Duplicates"
    else:
        folder = "Photos"
    if options["layout"] != "flat":
        if not date:
            return folder + "/Unknown Date"
        folder += "/" + date[:4]
        if options["layout"] == "month":
            folder += "/" + date[5:7]
    return folder


def _group_plan(db, group, options):
    # The still's local date anchors the shared stem and folder even at month boundaries.
    group.sort(key=lambda r: r["kind"] != "photo")
    dates = [media.resolve(r["embedded"], r["csv_date"], options["zone"]) for r in group]
    anchor = next((dt for dt, _, _ in dates if dt), "")
    folder = _folder(group, anchor, options)
    stem = _safe(PurePosixPath(group[0]["name"]).stem)
    if options["rename"] and anchor:
        stem = datetime.fromisoformat(anchor).strftime("%Y%m%d_%H%M%S_") + stem

    # Reserve the whole stem so unrelated MOV and HEIC files cannot appear to be a pair.
    # A stable id suffix avoids quadratic probing when many camera names are identical.
    base = f"{folder}/{stem}"
    rel = base
    attempt = 0
    while db.execute("SELECT 1 FROM copies WHERE stem=?", (rel.casefold(),)).fetchone():
        attempt += 1
        suffix = f"-{attempt}" if attempt > 1 else ""
        rel = f"{base}_{group[0]['id']}{suffix}"

    for row, (date, origin, conflict) in zip(group, dates):
        if not date and anchor:
            date, origin = anchor, "pair"
        db.execute(
            "UPDATE assets SET date=?, origin=?, conflict=? WHERE id=?", (date, origin, conflict, row["id"])
        )
        filename = rel + "." + _safe(PurePosixPath(row["name"]).suffix[1:])
        db.execute(
            "INSERT INTO copies(asset,stem,target) VALUES(?,?,?)", (row["id"], rel.casefold(), filename)
        )


def _plan(db, dest, options, progress, total, en):
    settings = json.dumps([str(dest.absolute()), options], sort_keys=True)
    db.execute("CREATE TABLE IF NOT EXISTS job (settings TEXT)")
    job = db.execute("SELECT settings FROM job").fetchone()
    if job:
        if job[0] != settings:
            raise ValueError(
                "Resume with the original options and folder."
                if en
                else "續跑時請沿用先前的整理方式與儲存位置。"
            )
        return

    if not dest.exists():
        dest.mkdir()
    _directory(dest, "")
    if any(dest.iterdir()):
        raise ValueError("Choose an empty output folder." if en else "請選擇空白的輸出資料夾。")
    with db:
        db.execute("INSERT INTO job VALUES (?)", (settings,))
        db.execute("""CREATE TABLE copies (asset INTEGER PRIMARY KEY, stem TEXT, target TEXT,
                       output_hash TEXT, output_stat TEXT, jpeg TEXT DEFAULT '',
                       jpeg_hash TEXT DEFAULT '', jpeg_stat TEXT)""")
        db.execute("CREATE INDEX copies_stem ON copies(stem)")
        db.execute("CREATE TABLE written_reports (path TEXT PRIMARY KEY, sha TEXT)")
        n = 0
        for row in db.execute("SELECT * FROM assets WHERE pair IS NULL OR id < pair ORDER BY id"):
            progress("plan", n, total, row["name"])
            group = [row]
            if row["pair"]:
                group.append(db.execute("SELECT * FROM assets WHERE id=?", (row["pair"],)).fetchone())
            _group_plan(db, group, options)
            n += len(group)
        if n != total:
            raise ValueError("Inconsistent pair index." if en else "原況照片配對索引不一致。")
        progress("plan", n, total)


def _write(row, target, reader, metadata, tick, en):
    def restore(path):
        with reader.open(row) as src, path.open("wb") as out:
            digest = _stream_hash(src, tick, out, row["size"])
        if digest != row["sha"] or path.stat().st_size != row["size"]:
            raise ValueError("Source changed. Scan again." if en else "來源檔案已變更，請重新分析。")

    with _staged(target) as tmp:
        restore(tmp)
        repaired = False
        warnings = []
        if metadata and row["origin"] in ("csv", "pair") and row["date"]:
            try:
                repaired = metadata.repair(tmp, row["date"])
            except Cancelled:
                raise
            except Exception as exc:
                if _storage_failure(exc):
                    raise
                # Even a failed metadata edit can partially change a file.
                restore(tmp)
                warnings.append(("Original kept. " if en else "修復失敗，已保留原檔副本。") + str(exc))

        digest = _digest(tmp, tick)
        if not repaired and digest != row["sha"]:
            raise ValueError("Copy verification failed." if en else "複製後檔案驗證失敗。")
        if row["date"]:
            try:
                _timestamp(tmp, row["date"])
            except (ValueError, OSError, OverflowError) as exc:
                if _storage_failure(exc):
                    raise
                warnings.append(("File date unchanged. " if en else "無法設定檔案日期。") + str(exc))
        _publish(tmp, target, digest, tick)
        return digest, repaired, warnings


def _compatible(dest, row, target, tick):
    # Never let a derived JPEG escape the private branch.
    parent = target.parent.relative_to(dest).as_posix()
    if parent.startswith("Private/"):
        parent = parent.replace("Private/", "Private/Compatible/", 1)
    else:
        parent = "Compatible/" + parent
    jpeg = _directory(dest, parent) / (target.stem + ".jpg")
    with _staged(jpeg) as tmp:
        media.jpeg(target, tmp)
        if row["date"]:
            _timestamp(tmp, row["date"])
        digest = _digest(tmp, tick)
        _publish(tmp, jpeg, digest, tick)
    return jpeg.relative_to(dest).as_posix(), digest


def _requires_write(dest, rel, digest, tick, en, signature=None):
    path = dest / rel
    _directory(dest, path.parent.relative_to(dest).as_posix())
    if not digest or not os.path.lexists(path):
        return True
    if signature and _signature(path) == signature and not path.is_symlink():
        return False
    if _digest(path, tick) != digest:
        raise FileExistsError(("Destination changed. " if en else "輸出檔案已變更。") + rel)
    return False


def _warning(db, row, warnings):
    notes = list(dict.fromkeys(filter(None, [row["warning"], *warnings])))
    if warnings:
        db.execute("UPDATE assets SET warning=? WHERE id=?", (" · ".join(notes), row["id"]))


def _copy(db, dest, options, progress, total, en):
    want_metadata = options["repair"]
    can_repair = want_metadata and media.available()
    metadata_reader = media.Reader() if can_repair else nullcontext()
    import time

    last_commit = time.monotonic()
    with scan.SourceReader() as reader, metadata_reader as metadata:
        rows = db.execute("""SELECT a.*, c.* FROM assets a
                             JOIN copies c ON c.asset=a.id ORDER BY a.id""")
        for n, row in enumerate(rows):

            def tick(transferred=0):
                detail = row["name"]
                if transferred:
                    detail += f" · {transferred // _BLOCK:,} / {row['size'] // _BLOCK:,} MiB"
                progress("copy", n, total, detail)

            tick()
            rel = row["target"]
            target = dest / rel
            warnings = []
            try:
                if _requires_write(dest, rel, row["output_hash"], tick, en, row["output_stat"]):
                    digest, repaired, warnings = _write(row, target, reader, metadata, tick, en)
                    if want_metadata and not can_repair and row["origin"] in ("csv", "pair"):
                        warnings.append(
                            "ExifTool unavailable." if en else "找不到 ExifTool，未修復內嵌日期。"
                        )
                    db.execute(
                        "UPDATE copies SET output_hash=?, output_stat=? WHERE asset=?",
                        (digest, _signature(target), row["id"]),
                    )
                    db.execute("UPDATE assets SET repaired=? WHERE id=?", (repaired, row["id"]))
                    _warning(db, row, warnings)
                if options["jpeg"] and target.suffix.lower() in _JPEG_SOURCES:
                    try:
                        if not row["jpeg"] or _requires_write(
                            dest, row["jpeg"], row["jpeg_hash"], tick, en, row["jpeg_stat"]
                        ):
                            jpeg, jpeg_hash = _compatible(dest, row, target, tick)
                            db.execute(
                                "UPDATE copies SET jpeg=?, jpeg_hash=?, jpeg_stat=? WHERE asset=?",
                                (jpeg, jpeg_hash, _signature(dest / jpeg), row["id"]),
                            )
                    except Cancelled:
                        raise
                    except Exception as exc:
                        if _storage_failure(exc) or not dest.is_dir():
                            raise
                        warnings.append(("JPEG failed. " if en else "無法產生 JPEG。") + str(exc))
                        _warning(db, row, warnings)
                db.execute("UPDATE assets SET output=?, status='done', error='' WHERE id=?", (rel, row["id"]))
            except Cancelled:
                raise
            except Exception as exc:
                if _storage_failure(exc):
                    raise
                if (
                    not dest.is_dir()
                    or not Path(row["path"]).parent.is_dir()
                    or (row["member"] and not Path(row["path"]).is_file())
                ):
                    raise OSError(errno.ENODEV, str(exc)) from exc
                db.execute(
                    "UPDATE assets SET output='', status='error', error=? WHERE id=?", (str(exc), row["id"])
                )
            if n % 128 == 127 or time.monotonic() - last_commit >= 30:
                db.commit()
                last_commit = time.monotonic()
        progress("copy", total, total)


def _cell(value):
    """Avoid opening a user-provided CSV value as an Excel formula."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _report(db, dest, path, headings, rows, tick):
    target = dest / path
    _directory(dest, target.parent.relative_to(dest).as_posix())
    prior = db.execute("SELECT sha FROM written_reports WHERE path=?", (path,)).fetchone()
    new = _requires_write(dest, path, prior[0] if prior else "", lambda: None, False)
    with _staged(target) as tmp:
        with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headings)
            for n, row in enumerate(rows):
                if n % 128 == 0:
                    tick()
                writer.writerow(map(_cell, row))
        digest = _digest(tmp, tick)
        if new:
            _publish(tmp, target, digest, tick)
        else:
            os.replace(tmp, target)
        db.execute("INSERT OR REPLACE INTO written_reports VALUES (?,?)", (path, digest))
        db.commit()


def _reports(db, dest, options, progress):
    from itertools import groupby

    def report(path, columns, rows):
        def tick():
            progress("report", 0, 0, PurePosixPath(path).name)

        tick()
        _report(db, dest, path, columns, rows, tick)

    files = db.execute("""
        SELECT id,path,member,name,kind,size,sha,match,csv_date,imported,embedded,date,origin,
               conflict,pair,duplicate,favorite,hidden,deleted,output,output_hash,jpeg,jpeg_hash,
               status,repaired,warning,error
        FROM assets JOIN copies ON asset=id ORDER BY id
    """)
    report("Reports/Files.csv", [c[0] for c in files.description], files)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='details'").fetchone():
        details = db.execute("SELECT * FROM details ORDER BY id")
        report("Reports/Details.csv", [c[0] for c in details.description], details)
    issues = db.execute("SELECT path,reason FROM issues")
    report("Reports/Issues.csv", ("path", "reason"), issues)
    summary = db.execute("""
        SELECT COUNT(*) AS files, SUM(size) AS bytes, SUM(kind='photo') AS photos,
               SUM(kind='video') AS videos, SUM(status='done') AS copied,
               SUM(status='error') AS failed, SUM(warning!='') AS warnings,
               SUM(conflict) AS date_conflicts, SUM(date='') AS undated, SUM(repaired) AS repaired,
               SUM(id<pair) AS live_pairs, SUM(duplicate IS NOT NULL) AS duplicates,
               SUM(favorite) AS favorites, SUM(hidden) AS hidden, SUM(deleted) AS deleted,
               SUM(jpeg!='') AS jpeg_copies FROM assets JOIN copies ON asset=id
    """)
    counts = summary.fetchone()
    report("Reports/Summary.csv", ("metric", "count"), [(name, counts[name] or 0) for name in counts.keys()])
    if not options["albums"]:
        return

    headings = ("output", "date", "id")
    favorites = db.execute("""
        SELECT output,date,id FROM assets
        WHERE favorite AND NOT hidden AND NOT deleted AND status='done'
          AND output NOT LIKE 'Private/%' ORDER BY date,id
    """)
    if counts["favorites"]:
        report("Albums/Favorites.csv", headings, favorites)
    items = db.execute("""
        SELECT DISTINCT album,output,date,id FROM albums JOIN assets ON asset=id
        WHERE status='done' AND NOT hidden AND NOT deleted AND output NOT LIKE 'Private/%'
        ORDER BY album,date,id
    """)
    # Very large exports can include tens of thousands of Memories.
    db.execute("CREATE TEMP TABLE IF NOT EXISTS album_names (name TEXT PRIMARY KEY)")
    db.execute("DELETE FROM album_names")
    db.execute("INSERT INTO album_names VALUES ('favorites')")
    for index, (album, members) in enumerate(groupby(items, key=lambda row: row["album"]), 1):
        stem = _safe(album)
        name = stem
        suffix = index
        while not db.execute("INSERT OR IGNORE INTO album_names VALUES (?)", (name.casefold(),)).rowcount:
            suffix += 1
            name = f"{stem}_{suffix}"
        report(f"Albums/{name}.csv", headings, (r[1:] for r in members))


def run(db, dest: Path, options: dict, progress, lang="zh"):
    """Use a fresh output root, or the same job and DB for an interrupted run."""
    en = lang == "en"
    total = db.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    try:
        _plan(db, dest, options, progress, total, en)
        try:
            _copy(db, dest, options, progress, total, en)
        finally:
            # Checkpoint published files on cancellation for a verified resume.
            db.commit()
        _reports(db, dest, options, progress)
    except OSError as exc:
        if not _storage_failure(exc):
            raise
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            tip = "Free up disk space and resume." if en else "空間不足，請釋放儲存空間後繼續。"
        else:
            tip = (
                "Check drive connections and access permissions, then resume."
                if en
                else "請檢查來源與儲存位置的連線和存取權限後繼續。"
            )
        raise OSError(exc.errno, tip + " " + str(exc)) from exc
