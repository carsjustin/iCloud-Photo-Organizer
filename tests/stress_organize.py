"""Exercise large indexes and many output files with minimal physical media.

Run "python -m tests.stress_organize --files 100000" on a volume with at least
1 GiB free and 100k available inodes. The plan represents 1.25 TB at that scale.
Every copy writes a 1-byte payload. This is not a bulk I/O throughput test.
"""

import argparse
import hashlib
import sys
import tempfile
import time
from pathlib import Path

import model
import organize


def peak_memory():
    try:
        import resource
    except ImportError:
        return "unavailable"
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    mib = usage / (1024**2 if sys.platform == "darwin" else 1024)
    return f"{mib:.1f} MiB"


def benchmark(folder, count):
    start = time.monotonic()
    previous = None

    def tick(stage, current, total=0, detail=""):
        nonlocal previous
        if previous != (stage, current) and (current % 10000 == 0 or current == total):
            previous = (stage, current)
            elapsed = time.monotonic() - start
            print(f"{stage:10} {current:7}  {elapsed:7.2f}s  peak RSS {peak_memory()}", flush=True)

    src = folder / "source.jpg"
    src.write_bytes(b"x")
    digest = hashlib.sha256(b"x").hexdigest()
    db = model.connect(folder / "library.sqlite")
    try:
        model.init(db)
        print(f"Planning {count * 12_500_000:,} logical bytes, copying {count:,} physical bytes")
        tick("start", 0)
        # Worst case for ordinary suffix-increment strategies: every file has the same name.
        db.executemany(
            """
            INSERT INTO assets(id,path,name,kind,size,sha,csv_date,favorite)
            VALUES(?,?,'same.jpg','photo',12500000,?,'2020-01-01T12:34:56Z',1)
        """,
            ((i, str(src), digest) for i in range(1, count + 1)),
        )
        db.executemany(
            "INSERT INTO albums VALUES(?,?)", ((f"Album {i % 100}", i) for i in range(1, count + 1))
        )
        db.commit()
        out = folder / "output"
        opts = dict(
            zone="Asia/Taipei",
            rename=False,
            layout="month",
            albums=True,
            repair=False,
            jpeg=False,
            duplicates=False,
        )
        organize._plan(db, out, opts, tick, count, True)
        db.execute("UPDATE assets SET size=1")
        db.commit()
        organize.run(db, out, opts, tick, "en")
        copied = db.execute("SELECT count(*) FROM assets WHERE status='done'").fetchone()[0]
        if copied != count:
            raise RuntimeError(f"Only {copied} of {count} copied.")
        tick("finished", copied, count)
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=10000)
    args = parser.parse_args()
    if args.files < 1:
        parser.error("Provide a positive file count.")
    with tempfile.TemporaryDirectory(prefix="stress-") as root:
        benchmark(Path(root), args.files)
