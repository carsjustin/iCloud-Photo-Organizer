"""Reproducible scan stress harness. Run python -m tests.stress_scan.

Measures a real SQLite scan across multipart ZIPs and one ZIP64 member.
Small entries have synthetic bodies, metadata decoding only is stubbed. No
extrapolation to a physical 1 TB transfer, drive throughput or GUI memory.
"""

import argparse
import contextlib
import json
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import model
import scan


def generate(root, files, part_size, stream_mib):
    for start in range(0, files, part_size):
        with zipfile.ZipFile(root / f"{start:06}.zip", "w") as z:
            data = ["imgName,originalCreationDate,hidden"]
            album = ["Images"]
            for index in range(start, min(start + part_size, files)):
                # Intentionally repeat every basename in every part.
                name = f"IMG_{index % part_size:05}.jpg"
                z.writestr("Photos/" + name, f"placeholder {index}")
                data.append(f"{name},2023-04-03T02:01:00Z,{'yes' if index % 100 == 0 else 'no'}")
                album.append(name)
            z.writestr("Photos/Photo Details.csv", "\n".join(data))
            z.writestr("Albums/Travel.csv", "\n".join(album))
    if stream_mib:
        with zipfile.ZipFile(root / "large.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            with z.open("Photos/large.mov", "w", force_zip64=True) as stream:
                block = bytes(1024 * 1024)
                for _ in range(stream_mib):
                    stream.write(block)


def run(files, part_size, stream_mib):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "source"
        source.mkdir()
        index = root / "index.sqlite"
        generate(source, files, part_size, stream_mib)
        start = time.monotonic()
        stage = None

        def progress(name, *args):
            nonlocal stage
            if name != stage:
                stage = name
                print(f"{name}: {time.monotonic() - start:.2f}s elapsed", flush=True)

        with (
            contextlib.closing(model.connect(index)) as db,
            patch("media.Reader.read", lambda *_: ("", "", "")),
        ):
            model.init(db)
            scan.analyze(db, source, progress, "en")
            measured = dict(
                db.execute("""
                SELECT count(*) files, sum(size) bytes_read, sum(match='matched') matched,
                       (SELECT count(*) FROM albums) album_entries,
                       (SELECT count(*) FROM issues) issues FROM assets""").fetchone()
            )
            assert measured["files"] == files + bool(stream_mib)
            assert measured["matched"] == files == measured["album_entries"]
            assert measured["issues"] == 0
            assert measured["bytes_read"] >= stream_mib * 1024**2
            measured.update(
                elapsed_s=round(time.monotonic() - start, 2),
                index_mib=round(index.stat().st_size / 1024**2, 2),
            )
            if sys.platform.startswith("linux"):
                import resource

                measured["peak_rss_mib"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)
            print(json.dumps(measured, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=100000)
    parser.add_argument("--part-size", type=int, default=5000)
    parser.add_argument(
        "--stream-mib",
        type=int,
        default=0,
        help="Optional ZIP64 member in MiB. Requires that much free temp disk space.",
    )
    run(**vars(parser.parse_args()))
