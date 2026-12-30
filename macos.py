"""Experimental macOS host using system WebKit. No changes to the processing engine."""

import json
import secrets
import threading

from build import page
from desktop import Library, appdata


def main():
    import fcntl

    import webview

    home = appdata()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (home / "running.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lib = Library(home)
        key = secrets.token_hex(24)
        gate = threading.Lock()

        class Bridge:
            def handle(self, secret, payload):
                if secret != key:
                    raise ValueError("Invalid key")
                msg = json.loads(payload)
                cmd, params = msg["cmd"], msg["params"]
                with gate:
                    if cmd == "pick":
                        is_zip = params["mode"] == "zip"
                        selected = window.create_file_dialog(
                            webview.FileDialog.OPEN if is_zip else webview.FileDialog.FOLDER,
                            file_types=("ZIP (*.zip)",) if is_zip else (),
                        )
                        result = selected[0] if selected else ""
                    else:
                        result = lib.call(cmd, **params)
                return dict(id=msg["id"], result=result)

        adapter = """
        window.nativeSend = async (secret, payload) => {
          if (!window.pywebview?.api?.handle) {
            await new Promise(ok=>window.addEventListener('pywebviewready',ok,{once:true}));
          }
          window.receive(await window.pywebview.api.handle(secret, payload));
        };
        """
        html = page().replace("__SESSION_KEY__", key).replace("<script>", "<script>" + adapter, 1)
        window = webview.create_window(
            "LumaSort", html=html, js_api=Bridge(), width=1100, height=750, min_size=(720, 540)
        )
        try:
            webview.start(gui="cocoa")
        finally:
            lib.close()


if __name__ == "__main__":
    main()
