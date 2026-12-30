"""End-to-end large-file test including worker threads, checkpoints and re-read.

Synthetic bytes exercise large sizes, including offsets past 4 GiB. No real
video codec is involved. Requires >= 5 GiB free for output plus a sparse input.
"""

import json
import tempfile
from pathlib import Path

from desktop import Library

SIZE = (4 << 30) + 12345


def run():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "Photos"
        source.mkdir()
        path = source / "Large.mov"
        with path.open("wb") as f:
            f.write(b"synthetic")
            f.seek(SIZE - 1)
            f.write(b"!")
        (source / "Photo Details.csv").write_text(
            "imgName,originalCreationDate\nLarge.mov,2025-12-31T17:00:00Z\n", encoding="utf-8"
        )
        app = Library(root / "session")
        try:
            app.call("scan", path=str(source))
            app.worker.join()
            assert app.state["phase"] == "ready", app.state
            assert app.state["stats"]["bytes"] == SIZE
            app.call(
                "run", path=str(root),
                options=dict(layout="month", zone="Asia/Taipei", repair=False, rename=False,
                             albums=True, duplicates=False, jpeg=False),
            )
            app.worker.join()
            assert app.state["phase"] == "complete", app.state
            output = Path(app.state["dest"]) / "Photos/2026/01/Large.mov"
            assert output.stat().st_size == SIZE
            app.call("verify")
            app.worker.join()
            assert app.state["audit"] == dict(checked=1, bytes=SIZE, failed=0, examples=[])
            print(json.dumps(app.state["audit"]))
        finally:
            app.close()


if __name__ == "__main__":
    run()
