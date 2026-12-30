"""Build the x64 portable app on Linux or Windows with Python 3.12+ and Go 1.24.5+."""

import hashlib
import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("BUILD_CACHE", BASE / ".build")).absolute()
DIST = BASE / "dist"
PKG = DIST / "LumaSort"
RUNTIME = PKG / "app"
# Fetch exact CPython 3.12 x64 wheels independently of the host's pip or ABI.
WHEELS = {
    "pillow-13.0.0-cp312-cp312-win_amd64.whl": (
        "ff3fe9eb621fbb9db4c4be33ab946f6bac5f98ab50ca8d3260503653656c961b",
        "ff/cd/73a79ecdc822076002eb24b5e1e4a530b0bb5310fcb6d239abbec877110b",
    ),
    "pillow_heif-1.9.0-cp312-cp312-win_amd64.whl": (
        "a5386db4c006163f8b8b1196de9ff0ee7665745cd2c4e195ae23b5b003513f5d",
        "29/2b/fbe5feca1819436ee8bba7ab5cc3418e391150ac730c00d4dc02fd3e49e6",
    ),
    "tzdata-2026.6-py2.py3-none-any.whl": (
        "0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec",
        "0a/66/9a06c2227fedfd4919f0eaaa8b94377d9730882a7e4f95823c9a331ab5e1",
    ),
}
ARCHIVES = {
    "py.zip": (
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
        "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
    ),
    "exif.zip": (
        "5f3fbd6803f8e5850aa7c998e3d482b7c3cd6bd2729d642cfa3d7fd85953bd09",
        "https://exiftool.org/old_versions/exiftool-13.71_64.zip",
        "https://downloads.sourceforge.net/project/exiftool/exiftool-13.71_64.zip",
    ),
    **{
        name: (sha, f"https://files.pythonhosted.org/packages/{path}/{name}")
        for name, (sha, path) in WHEELS.items()
    },
}


def page():
    def read(name):
        return (BASE / "ui" / name).read_text(encoding="utf-8")

    return (
        read("index.html")
        .replace("__CSS__", read("style.css"))
        .replace("__ART__", read("folder.svg"))
        .replace("__LOGO__", read("logo.svg"))
        .replace("__JS__", read("app.js"))
    )


def download():
    CACHE.mkdir(exist_ok=True, parents=True)
    for name, (sha, *urls) in ARCHIVES.items():
        target = CACHE / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == sha:
            continue
        for attempt in range(3):
            url = urls[attempt % len(urls)]
            with tempfile.TemporaryDirectory(dir=CACHE) as scratch:
                part = Path(scratch) / name
                try:
                    with urllib.request.urlopen(url, timeout=60) as response, part.open("wb") as output:
                        shutil.copyfileobj(response, output)
                    if hashlib.sha256(part.read_bytes()).hexdigest() != sha:
                        raise ValueError(f"Checksum mismatch for {name}")
                except (OSError, ValueError, http.client.HTTPException) as exc:
                    if attempt == 2:
                        raise RuntimeError(f"Could not fetch verified {name} from {urls}") from exc
                    print(f"Retrying {name} after {exc}", file=sys.stderr)
                    time.sleep(1 + attempt)
                    continue
                part.replace(target)
                break


def bundle():
    download()
    if PKG.exists():
        shutil.rmtree(PKG)
    RUNTIME.mkdir(parents=True)
    for name in ARCHIVES:
        with zipfile.ZipFile(CACHE / name) as z:
            z.extractall(RUNTIME)
    for lib in RUNTIME.glob("*.data/platlib"):
        shutil.copytree(lib, RUNTIME, dirs_exist_ok=True)
        shutil.rmtree(lib)
    tools = RUNTIME / "tools"
    (RUNTIME / "exiftool-13.71_64").rename(tools)
    (tools / "exiftool(-k).exe").rename(tools / "exiftool.exe")
    for src in ["model.py", "media.py", "scan.py", "organize.py", "desktop.py", "picker.py", "verify.py"]:
        shutil.copy(BASE / src, RUNTIME)
    (RUNTIME / "index.html").write_text(page(), encoding="utf-8")
    shutil.copy(BASE / "README.md", PKG)
    win = BASE / "windows"
    env = dict(os.environ, GOARCH="amd64", GOOS="windows", CGO_ENABLED="0")
    subprocess.run(
        [
            "go",
            "run",
            "github.com/akavel/rsrc@v0.10.2",
            "-arch",
            "amd64",
            "-manifest",
            "app.manifest",
            "-ico",
            "logo.ico",
            "-o",
            "resource.syso",
        ],
        cwd=win,
        check=True,
    )
    subprocess.run(
        ["go", "build", "-trimpath", "-ldflags=-s -w -H windowsgui", "-o", str(PKG / "LumaSort.exe"), "."],
        cwd=win,
        env=env,
        check=True,
    )
    licenses = PKG / "Licenses"
    licenses.mkdir()
    modules = subprocess.check_output(
        ["go", "list", "-m", "-f", "{{.Dir}}", "all"], cwd=win, env=env, encoding="utf-8"
    )
    for line in modules.splitlines():
        path = Path(line)
        if line and (path / "LICENSE").is_file():
            shutil.copy(path / "LICENSE", licenses / (path.name + ".txt"))
        if line and (path / "LICENSE.md").is_file():
            shutil.copy(path / "LICENSE.md", licenses / (path.name + ".md"))
        if path.name.startswith("go-webview2"):
            sdk = path / "webviewloader/sdk"
            shutil.copy(sdk / "LICENSE.txt", licenses / "WebView2Loader.txt")
            shutil.copy(sdk / "x64/WebView2Loader.dll", PKG / "WebView2Loader.dll")
    go = subprocess.check_output(["go", "env", "GOROOT"], encoding="utf-8").strip()
    shutil.copy(Path(go) / "LICENSE", licenses / "Go.txt")
    archive = Path(shutil.make_archive(str(DIST / "LumaSort-Windows-x64"), "zip", DIST, PKG.name))
    print(archive, archive.stat().st_size, hashlib.sha256(archive.read_bytes()).hexdigest())


if __name__ == "__main__":
    if "--html" in sys.argv:
        sys.stdout.buffer.write(page().encode("utf-8"))
    else:
        bundle()
