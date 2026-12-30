"""Re-read exported media and compatible copies. Never change library contents."""

import hashlib
from pathlib import Path


def verify(db, dest: Path, tick):
    result = {"checked": 0, "bytes": 0, "failed": 0, "examples": []}
    root = dest.resolve(strict=True)
    total = db.execute("""SELECT count(*) + coalesce(sum(jpeg!=''),0)
                          FROM copies JOIN assets ON id=asset WHERE status='done'""").fetchone()[0]
    for row in db.execute("""SELECT id, output, output_hash, jpeg, jpeg_hash
            FROM copies JOIN assets ON id=asset WHERE status='done' ORDER BY id"""):
        for name, expected in ((row["output"], row["output_hash"]), (row["jpeg"], row["jpeg_hash"])):
            if not name:
                continue
            label = f"#{row['id']}"
            tick("verify", result["checked"], total, label)
            try:
                path = (root / name).resolve(strict=True)
                if not path.is_relative_to(root) or not path.is_file():
                    raise OSError("Invalid path")
                checksum = hashlib.sha256()
                with path.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        checksum.update(chunk)
                        result["bytes"] += len(chunk)
                        tick("verify", result["checked"], total, label)
                ok = checksum.hexdigest() == expected
            except OSError:
                if not root.is_dir():
                    raise
                ok = False
            result["checked"] += 1
            if not ok:
                result["failed"] += 1
                if len(result["examples"]) < 10:
                    result["examples"].append(label)
    tick("verify", total, total)
    return result
