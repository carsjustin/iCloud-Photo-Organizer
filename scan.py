"""Read-only scanner for Apple Data & Privacy folders and ZIP parts.

Filenames are evidence, not identifiers. Keep the original archive member,
part and directory around until matching is complete. Only scan-time lookup
tables are temporary. Completed assets and CSV evidence live in the index.
"""

import base64
import csv
import errno
import hashlib
import io
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import unicodedata
import zipfile
import zlib
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path, PurePosixPath

import media
from model import Cancelled

PHOTOS = set(
    ".jpg .jpeg .heic .heif .avif .png .tif .tiff .gif .bmp .webp "
    ".dng .raw .cr2 .cr3 .arw .nef .raf .rw2 .orf .pef .srw .3fr .jxl .hif".split()
)
VIDEOS = set(".mov .mp4 .m4v .avi .3gp .3g2 .mpeg .mpg .mts .m2ts .wmv .mkv .webm".split())
ALBUMS = {"albums", "相簿", "相册", "相冊"}
MEMORIES = {"memories", "回憶", "回忆"}
PHOTO_FOLDERS = {"photos", "照片", "相片"}
READ_ERRORS = (
    OSError,
    EOFError,
    UnicodeError,
    zipfile.BadZipFile,
    zlib.error,
    NotImplementedError,
    RuntimeError,
)
BLOCK = 1024 * 1024


def _retryable(exc):
    """Do not turn a disconnected drive or a full temp volume into N skips."""
    return isinstance(exc, OSError) and (
        exc.errno
        in (
            errno.EIO,
            errno.ENODEV,
            errno.ENOSPC,
            errno.ENOENT,
            errno.EBUSY,
            errno.ETIMEDOUT,
            errno.ENETDOWN,
            errno.ENETUNREACH,
        )
        or getattr(exc, "winerror", None) in (21, 53, 64, 67, 112, 1117, 1167)
    )


class SourceReader:
    """Reuse one ZIP central directory while consuming consecutive entries."""

    def __init__(self):
        self.archive = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.archive:
            self.archive.close()
            self.archive = None

    def open(self, row):
        path, member = row["path"], row["member"]
        if not member:
            return open(path, "rb")
        if not self.archive or path != self.archive.filename:
            if self.archive:
                self.archive.close()
            self.archive = zipfile.ZipFile(path)
        return self.archive.open(member)


@contextmanager
def open_asset(row):
    with SourceReader() as reader, reader.open(row) as stream:
        yield stream


def _key(value):
    return unicodedata.normalize("NFC", value).casefold()


def _flag(value):
    return value.strip().casefold() in {"yes", "true", "1", "y", "是", "有"}


def _schema(db):
    db.executescript("""
        BEGIN;
        CREATE TABLE scan_state(root TEXT, stage TEXT, total INTEGER);
        CREATE TABLE details (
            id INTEGER PRIMARY KEY, source TEXT, name TEXT, checksum TEXT,
            csv_date TEXT, imported TEXT, favorite INTEGER, hidden INTEGER,
            deleted INTEGER, view_count TEXT, asset INTEGER
        );
        CREATE INDEX details_asset ON details(asset);
        CREATE TABLE files (
            id INTEGER PRIMARY KEY, folder TEXT, part TEXT, key TEXT,
            stem TEXT, sha1 TEXT
        );
        CREATE INDEX files_part ON files(key, part);
        CREATE INDEX files_folder ON files(key, folder);
        CREATE INDEX files_signature ON files(key, sha1);
        CREATE INDEX files_stem ON files(folder, stem);
        CREATE TABLE refs (
            source TEXT, name TEXT, part TEXT, folder TEXT, key TEXT,
            detail INTEGER, album TEXT
        );
        CREATE TABLE ambiguous (decision TEXT PRIMARY KEY);
        CREATE TABLE choices (asset INTEGER, detail INTEGER, score INTEGER);
        CREATE INDEX choice_asset ON choices(asset,score);
        CREATE UNIQUE INDEX album_entry ON albums(album,asset);
        CREATE INDEX assets_identifier ON assets(content_id) WHERE content_id!='';
        CREATE INDEX assets_duplicate ON assets(duplicate) WHERE duplicate IS NOT NULL;
    """)


class _Scanner:
    def __init__(self, db, progress, lang):
        self.db = db
        self.progress = progress
        self.zh = lang == "zh"
        self.discovered = 0
        self.parts = {}

    def msg(self, zh, en):
        return zh if self.zh else en

    def issue(self, path, reason):
        if _retryable(reason):
            raise reason
        self.db.execute("INSERT INTO issues VALUES (?,?)", (str(path), str(reason)))

    def discover(self, root):
        if root.is_file():
            if root.suffix.lower() != ".zip":
                raise ValueError(self.msg("請選擇 ZIP 或資料夾", "Select a ZIP file or a folder"))
            self.archive(root)
        elif root.is_dir():

            def error(exc):
                self.issue(exc.filename, exc)

            for directory, subdirs, files in os.walk(root, onerror=error):
                parent = Path(directory)
                subdirs[:] = sorted(
                    d
                    for d in subdirs
                    if d != "__MACOSX"
                    and not (parent / d).is_symlink()
                    and not os.path.isjunction(parent / d)
                )
                self.progress("discover", self.discovered, 0, parent.name)
                for name in sorted(files):
                    item = parent / name
                    if name.startswith("._") or item.is_symlink():
                        continue
                    try:
                        if not item.is_file():
                            continue
                        if item.suffix.lower() == ".zip":
                            self.archive(item)
                        else:
                            self.record(item, "", item.stat().st_size, item.open)
                    except Cancelled:
                        raise
                    except READ_ERRORS as exc:
                        self.issue(item, exc)
        else:
            raise ValueError(self.msg("找不到來源路徑", "Source path does not exist"))
        for total, numbers in self.parts.items():
            if len(numbers) < total:
                self.issue(
                    root,
                    self.msg(
                        f"分包可能不完整，發現 {len(numbers)} / {total} 份",
                        f"Possibly missing parts, found {len(numbers)} of {total}",
                    ),
                )

    def archive(self, path):
        if part := re.search(r"(?:part|teil)\s*(\d+)\s*(?:of|von)\s*(\d+)", path.stem, re.I):
            self.parts.setdefault(int(part[2]), set()).add(int(part[1]))
        try:
            with zipfile.ZipFile(path) as archive:
                counts = Counter(entry.filename for entry in archive.infolist())
                for entry in archive.infolist():
                    if entry.is_dir():
                        continue
                    member = entry.filename
                    inner = PurePosixPath(member.replace("\\", "/"))
                    if "__MACOSX" in inner.parts or inner.name.startswith("._"):
                        continue
                    # Never materialize a member at an archive-controlled path.
                    if (
                        inner.is_absolute()
                        or ".." in inner.parts
                        or ":" in member
                        or stat.S_ISLNK(entry.external_attr >> 16)
                        or counts[member] > 1
                        or entry.flag_bits & 1
                    ):
                        self.issue(
                            f"{path}!{member}",
                            self.msg(
                                "略過不安全、重名或加密的壓縮檔項目",
                                "Skipped unsafe, duplicate or encrypted ZIP entry",
                            ),
                        )
                        continue
                    self.record(path, member, entry.file_size, lambda mode: archive.open(entry))
        except Cancelled:
            raise
        except READ_ERRORS as exc:
            if _retryable(exc):
                raise
            self.issue(path, self.msg("無法讀取 ZIP", "Cannot read ZIP") + f" ({exc})")

    def record(self, path, member, size, opener):
        item = PurePosixPath(member.replace("\\", "/")) if member else path
        self.discovered += 1
        self.progress("discover", self.discovered, 0, item.name)
        folder = item.parent
        part = folder.parent if _key(folder.name) in ALBUMS | MEMORIES | PHOTO_FOLDERS else folder
        prefix = str(path) + "!" if member else ""
        scope = (prefix + str(folder), prefix + str(part))
        ext = item.suffix.lower()
        if ext == ".csv":
            source = prefix + str(item)
            # CRC is verified on the final bytes. Never use a partly corrupt CSV.
            self.db.execute("SAVEPOINT csv_file")
            try:
                with opener("rb") as stream:
                    self.csv(stream, item, source, scope)
            except Cancelled:
                raise
            except (*READ_ERRORS, csv.Error) as exc:
                if _retryable(exc):
                    raise
                self.db.execute("ROLLBACK TO csv_file")
                self.issue(source, self.msg("無法讀取 CSV", "Cannot read CSV") + f" ({exc})")
            finally:
                self.db.execute("RELEASE csv_file")
        elif ext in PHOTOS or ext in VIDEOS:
            kind = "photo" if ext in PHOTOS else "video"
            cid = self.db.execute(
                "INSERT INTO assets(path,member,name,size,kind) VALUES (?,?,?,?,?)",
                (str(path), member, item.name, size, kind),
            ).lastrowid
            self.db.execute(
                "INSERT INTO files VALUES (?,?,?,?,?,'')", (cid, *scope, _key(item.name), _key(item.stem))
            )

    def csv(self, stream, item, source, scope):
        buffered = io.BufferedReader(stream)
        encoding = "utf-16" if buffered.peek(2)[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        with io.TextIOWrapper(buffered, encoding=encoding, newline="") as text:
            header = text.readline(64 * 1024)
            if not header.strip():
                return
            delimiter = max(",;\t", key=header.count)
            keys = [re.sub(r"[\s_-]", "", _key(k)) for k in next(csv.reader([header], delimiter=delimiter))]
            field = next((key for key in ("imgname", "imagename", "images", "filename") if key in keys), None)
            parent = _key(item.parent.name)
            details = parent not in ALBUMS | MEMORIES and bool(
                {"originalcreationdate", "filechecksum", "importdate", "favorite", "hidden", "deleted"}
                & set(keys)
            )
            if not field or not (details or parent in ALBUMS | MEMORIES):
                self.issue(source, self.msg("無法辨識 CSV 欄位", "Unrecognized CSV columns"))
                return
            album = None if details else item.stem
            if parent in MEMORIES and not details:
                album = self.msg("回憶 · ", "Memories · ") + album
            for i, row in enumerate(csv.reader(text, delimiter=delimiter, strict=True), 2):
                if i % 256 == 0:
                    self.progress("discover", self.discovered, 0, item.name)
                if not row:
                    continue
                values = dict(zip(keys, row))
                name = values.get(field, "").strip()
                if not name or len(row) != len(keys):
                    self.issue(f"{source} ({i})", self.msg("CSV 資料列格式錯誤", "Malformed CSV row"))
                    continue
                detail = None
                if details:
                    detail = self.db.execute(
                        """
                        INSERT INTO details(source,name,checksum,csv_date,imported,favorite,hidden,deleted,view_count)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                        (
                            source,
                            name,
                            *(
                                values.get(k, "").strip()
                                for k in ("filechecksum", "originalcreationdate", "importdate")
                            ),
                            *(_flag(values.get(k, "")) for k in ("favorite", "hidden", "deleted")),
                            values.get("viewcount", "").strip(),
                        ),
                    ).lastrowid
                key = _key(name.replace("\\", "/").rsplit("/", 1)[-1])
                self.db.execute(
                    "INSERT INTO refs VALUES(?,?,?,?,?,?,?)",
                    (source, name, scope[1], scope[0], key, detail, album),
                )

    def digest(self, src, staged, row, i, total):
        sha, sha1 = hashlib.sha256(), hashlib.sha1(usedforsecurity=False)
        size = 0
        with staged.open("wb") if staged else nullcontext() as out:
            while chunk := src.read(BLOCK):
                sha.update(chunk)
                sha1.update(chunk)
                size += len(chunk)
                if out:
                    out.write(chunk)
                if size % (8 * BLOCK) == 0:
                    detail = row["name"]
                    if row["size"] >= 64 * BLOCK:
                        detail += f" · {size // BLOCK:,} / {row['size'] // BLOCK:,} MiB"
                    self.progress("hash", i, total, detail)
        if not size or size != row["size"]:
            raise OSError(self.msg("空檔案或大小不符", "Empty file or size mismatch"))
        return sha.hexdigest(), sha1.hexdigest()

    def inspect(self):
        """Bound each transaction and keep only one ZIP entry staged at once."""
        db = self.db
        total = db.execute("SELECT total FROM scan_state").fetchone()[0]
        done = total - db.execute("SELECT count(*) FROM assets WHERE sha=''").fetchone()[0]
        last = time.monotonic()
        with (
            SourceReader() as sources,
            media.Reader() as reader,
            tempfile.TemporaryDirectory(prefix="photo-scan-") as scratch,
        ):
            # Do not hold open a SELECT cursor across commits or mutate an
            # index under its iterator. Fetch one short page by primary key.
            after = 0
            while rows := db.execute(
                """SELECT id,name,path,member,size FROM assets
                WHERE id>? AND sha='' ORDER BY id LIMIT 128""",
                (after,),
            ).fetchall():
                for row in rows:
                    name, after = row["name"], row["id"]
                    self.progress("hash", done, total, name)
                    try:
                        self.inspect_one(row, scratch, sources, reader, done, total)
                    except Cancelled:
                        raise
                    except (*READ_ERRORS, KeyError) as exc:
                        self.issue(row["path"] + ("!" + row["member"] if row["member"] else ""), exc)
                        db.execute("DELETE FROM assets WHERE id=?", (after,))
                        db.execute("DELETE FROM files WHERE id=?", (after,))
                    done += 1
                    if done % 128 == 0 or time.monotonic() - last >= 30:
                        db.commit()
                        last = time.monotonic()
                    self.progress("hash", done, total, name)

    def inspect_one(self, row, scratch, sources, reader, done, total):
        staged = None
        if row["member"] and shutil.disk_usage(scratch).free > row["size"] + 256 * BLOCK:
            staged = Path(scratch) / ("asset" + Path(row["name"]).suffix.lower())
        try:
            with sources.open(row) as src:
                sha, sha1 = self.digest(src, staged, row, done, total)
            if row["member"] and not staged:
                # Keep the original in the plan even when a movie would fill
                # the system drive. The copy stage rechecks existing tags.
                embedded, identifier = "", ""
                warning = self.msg(
                    "暫存空間不足，無法分析內嵌資訊", "Insufficient temp space to inspect embedded metadata"
                )
                self.issue(row["path"] + "!" + row["member"], warning)
            else:
                try:
                    embedded, identifier, warning = reader.read(staged or Path(row["path"]))
                except Cancelled:
                    raise
                except Exception as exc:
                    if _retryable(exc):
                        raise
                    # Retain the original even if no decoder could read its tags.
                    embedded, identifier, warning = "", "", str(exc)
        finally:
            if staged:
                staged.unlink(missing_ok=True)
        self.db.execute("UPDATE files SET sha1=? WHERE id=?", (sha1, row["id"]))
        self.db.execute(
            """UPDATE assets SET sha=?, embedded=?, content_id=?,
                        warning=?, duplicate=(SELECT min(id) FROM assets WHERE sha=?)
                        WHERE id=?""",
            (sha, embedded, identifier, warning, sha, row["id"]),
        )

    def link_ref(self, ref):
        """Prefer a confirmed digest, then the immediate directory and part.

        Unknown opaque Apple checksums are retained as evidence. A digest
        only breaks ties if the bytes actually match a supported digest.
        """
        detail = ref["detail"]
        digest = ref["checksum"] or ""
        if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", digest):
            digest = digest.lower()
        elif digest:
            try:
                raw = base64.b64decode(digest, validate=True)
                if len(raw) == 21 and raw[0] == 1:
                    raw = raw[1:]
                digest = raw.hex()
            except ValueError:
                digest = ""
        # Keep duplicate basename lookup bounded even for large collections
        # from many devices. Query indexed scopes, never all same-name rows.
        base = "SELECT id FROM files WHERE key=?"
        args = (ref["key"],)
        quality = 0
        if len(digest) == 40:
            check = base + " AND sha1=?"
        elif len(digest) == 64:
            check = base + " AND id IN (SELECT id FROM assets WHERE sha=?)"
        else:
            check = None
        if check and self.db.execute(check + " LIMIT 1", (*args, digest)).fetchone():
            base, args, quality = check, (*args, digest), 3
        for rank, scope in ((2, "folder"), (1, "part"), (0, None)):
            query = base + (f" AND {scope}=?" if scope else "")
            params = (*args, ref[scope]) if scope else args
            ids = self.db.execute(query + " LIMIT 2", params).fetchall()
            if ids:
                break

        # Explicit SHA-256 digests that do not match should never assign a date.
        mismatch = len(digest) == 64 and not quality
        if len(ids) != 1 or mismatch:
            if ids and detail:
                # Apply each ambiguous privacy decision once per scope.
                key = repr((query, params, ref["hidden"], ref["deleted"]))
                if self.db.execute("INSERT OR IGNORE INTO ambiguous VALUES(?)", (key,)).rowcount:
                    self.db.execute(
                        f"""UPDATE assets SET match='ambiguous', hidden=max(hidden,?),
                                        deleted=max(deleted,?) WHERE id IN ({query})""",
                        (ref["hidden"], ref["deleted"], *params),
                    )
            why = (
                self.msg("找不到對應檔案", "No matching file")
                if not ids
                else self.msg("校驗值不符", "Checksum mismatch")
                if mismatch
                else self.msg("無法區分同名檔案", "Ambiguous file name")
            )
            self.issue(ref["source"], f"{ref['name']} — {why}")
            return
        aid = ids[0][0]
        if detail:
            if ref["hidden"] or ref["deleted"]:
                self.db.execute(
                    """UPDATE assets SET hidden=max(hidden,?), deleted=max(deleted,?)
                                   WHERE id=?""",
                    (ref["hidden"], ref["deleted"], aid),
                )
            self.db.execute("INSERT INTO choices VALUES (?,?,?)", (aid, detail, quality + rank))
        else:
            self.db.execute("INSERT OR IGNORE INTO albums VALUES (?,?)", (ref["album"], aid))

    def resolve(self, row):
        aid = row["id"]
        choices = self.db.execute(
            """
            SELECT d.* FROM choices c JOIN details d ON d.id=c.detail
            WHERE d.asset IS NULL AND c.asset=? AND score=(
                SELECT max(score) FROM choices WHERE asset=?)""",
            (aid, aid),
        )
        selected = next(choices, None)
        state = row["match"]
        date = imported = ""
        favorite = 0
        if selected:
            # Multiple references can encode competing edits of a single file.
            if any(
                d["csv_date"] != selected["csv_date"] or d["checksum"] != selected["checksum"]
                for d in choices
            ):
                state = "ambiguous"
                self.issue(
                    selected["source"],
                    row["name"] + " — " + self.msg("CSV 欄位衝突", "Conflicting CSV records"),
                )
            elif state != "ambiguous":
                state = "matched"
                date, imported, favorite = (selected["csv_date"], selected["imported"], selected["favorite"])
                self.db.execute(
                    """UPDATE details SET asset=? WHERE id IN
                    (SELECT detail FROM choices WHERE asset=? AND score=(
                     SELECT max(score) FROM choices WHERE asset=?))""",
                    (aid, aid, aid),
                )
        resolved, origin, conflict = media.resolve(row["embedded"], date, "Asia/Taipei")
        if date and not resolved:
            self.issue(
                selected["source"], row["name"] + " — " + self.msg("無法解析日期", "Unrecognized date")
            )
        self.db.execute(
            """UPDATE assets SET match=?, csv_date=?, imported=?, favorite=?,
                           date=?, origin=?, conflict=? WHERE id=?""",
            (state, date, imported, favorite, resolved, origin, conflict, aid),
        )

    def pair(self, row):
        """Consider name-based fallback only after all identifier pairs are fixed."""
        if row["pair"]:
            return
        if Path(row["name"]).suffix.lower() not in {".jpg", ".jpeg", ".heif", ".heic"}:
            return
        # When a component lacks an identifier, use a strict fallback. No
        # cross-directory guesses, no matches without comparable capture dates.
        siblings = self.db.execute(
            """
            SELECT a.id, a.kind, a.name, a.date, a.content_id, a.pair FROM files f
            JOIN assets a ON a.id=f.id WHERE f.folder=? AND f.stem=? LIMIT 3""",
            (row["folder"], row["stem"]),
        ).fetchall()
        if len(siblings) != 2:
            return
        other = next(s for s in siblings if s["id"] != row["id"])
        if (
            not other["name"].lower().endswith(".mov")
            or other["pair"]
            or (row["content_id"] and other["content_id"])
        ):
            return
        if row["date"] and other["date"]:
            diff = datetime.fromisoformat(row["date"]) - datetime.fromisoformat(other["date"])
            if abs(diff.total_seconds()) <= 60:
                self.link_pair(row["id"], other["id"])
                return
        self.issue(row["name"], self.msg("原況照片配對待確認", "Possible Live Photo pair"))

    def link_pair(self, a, b):
        self.db.executemany("UPDATE assets SET pair=? WHERE id=?", ((a, b), (b, a)))

    def match(self):
        total = self.db.execute("""SELECT (SELECT COUNT(*) FROM refs)
            + (SELECT COUNT(*) FROM assets) + (SELECT COUNT(*) FROM assets WHERE kind='photo')""").fetchone()[
            0
        ]
        # Match confirmed identifiers first, before any filename can claim
        # the same movie as another still. Tied identifiers remain unresolved.
        for a, b in self.db.execute("""
                SELECT min(id), max(id) FROM assets WHERE content_id!=''
                GROUP BY content_id HAVING count(*)=2 AND min(kind)!=max(kind)"""):
            self.link_pair(a, b)
        tasks = (
            (
                """SELECT r.*, d.checksum, d.hidden, d.deleted FROM refs r
                        LEFT JOIN details d ON d.id=r.detail""",
                self.link_ref,
            ),
            ("SELECT id,name,match,embedded FROM assets ORDER BY id", self.resolve),
            (
                """SELECT a.*, f.stem, f.folder FROM assets a JOIN files f ON f.id=a.id
                     WHERE a.kind='photo'""",
                self.pair,
            ),
        )
        count = 0
        for sql, handler in tasks:
            for row in self.db.execute(sql):
                self.progress("match", count, total, row["name"])
                handler(row)
                count += 1
        self.db.execute(
            """INSERT INTO issues(path,reason)
                           SELECT CASE WHEN member='' THEN path ELSE path||'!'||member END, ?
                           FROM assets WHERE content_id!='' AND pair IS NULL""",
            (self.msg("原況照片識別碼配對不完整", "Unresolved Live Photo identifier"),),
        )
        # Treat a duplicate or paired clip as private when any
        # connected original is marked private, even across several ZIP parts.
        for flag in ("hidden", "deleted"):
            self.db.execute(f"""
                WITH RECURSIVE private(id) AS (
                    SELECT id FROM assets WHERE {flag}=1
                    UNION SELECT pair FROM assets a JOIN private p ON a.id=p.id WHERE pair IS NOT NULL
                    UNION SELECT duplicate FROM assets a JOIN private p ON a.id=p.id WHERE duplicate IS NOT NULL
                    UNION SELECT a.id FROM assets a JOIN private p ON a.duplicate=p.id
                )
                UPDATE assets SET {flag}=1 WHERE id IN private""")
        self.db.execute("""UPDATE assets AS a SET date=(SELECT date FROM assets b WHERE b.id=a.pair),
                           origin='pair' WHERE date='' AND pair IS NOT NULL
                           AND EXISTS (SELECT 1 FROM assets b WHERE b.id=a.pair AND b.date!='')""")
        self.progress("match", total, total)


def analyze(db: sqlite3.Connection, root: Path, progress, lang="zh"):
    """Start or resume a scan. Use a dedicated model.init() index per job.

    Discovery and relational matching are atomic. The expensive hash and
    metadata pass has bounded checkpoints and only revisits uncommitted files.
    """
    scanner = _Scanner(db, progress, lang)
    root = Path(root).resolve()
    if not root.exists():
        raise ValueError(scanner.msg("找不到來源路徑", "Source path does not exist"))
    db.execute("PRAGMA cache_size=-16384")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scan_state'").fetchone():
        with db:
            _schema(db)
            scanner.discover(root)
            db.execute("INSERT INTO scan_state SELECT ?, 'hash', count(*) FROM assets", (str(root),))
    state = db.execute("SELECT * FROM scan_state").fetchone()
    if not state or Path(state["root"]) != root:
        raise ValueError(scanner.msg("來源與上次掃描不符", "Scan source differs from previous run"))
    if state["stage"] == "done":
        return
    with db:
        try:
            scanner.inspect()
        except Cancelled:
            # Cancellation occurs between media records or during streaming.
            # The current record remains unhashed if interrupted mid-file.
            db.commit()
            raise
    with db:
        db.execute("BEGIN")
        scanner.match()
        for table in ("files", "refs", "choices", "ambiguous"):
            db.execute("DROP TABLE " + table)
        db.execute("UPDATE scan_state SET stage='done'")


resume = analyze
