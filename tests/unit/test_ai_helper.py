"""The desktop AI helper around the model: does this computer suit it, what a crash leaves behind, the computer's proxy
settings. No model and nothing from the internet: small files, stand-in servers and stand-in programs."""

import http.server
import io
import json
import os
import subprocess
import sys
import threading
import time
import types

import pytest
from app import ai_helper as AH, vlm

SLEEP = [sys.executable, "-c", "import time; time.sleep(300)"]
GB = 1_000_000_000


class Web:
    """A small web server; do(handler) answers each request."""

    def __init__(self, do):
        self.seen = seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(f"{self.command} {self.path}")
                do(self)

            do_POST = do_GET

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


def reply(h, body, code=200):
    h.rfile.read(int(h.headers.get("Content-Length") or 0))
    h.send_response(code)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


# ---------------------------------------------------------------- the computer's proxy settings
def test_the_ai_on_this_computer_is_asked_without_the_proxy(monkeypatch):
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (64, 40), "white").save(b, "JPEG")
    said = json.dumps({"status": "ok", "choices": [{"message": {"content": '{"company": "Oak Hill"}'}}]}).encode()
    with Web(lambda h: reply(h, b"no", 403)) as proxy, Web(lambda h: reply(h, said)) as ai:
        for k in ("no_proxy", "NO_PROXY", "HTTP_PROXY"):
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv("http_proxy", proxy.url)
        monkeypatch.setattr(vlm.urllib.request, "_opener", None)  # urlopen keeps the settings of its first call
        monkeypatch.setattr(vlm, "URL", ai.url)
        assert vlm.available() is True and vlm.loading() is False
        assert vlm.extract(b.getvalue(), "x") == {"company": "Oak Hill"}
        assert proxy.seen == [] and ai.seen[-1] == "POST /v1/chat/completions"
        monkeypatch.setattr(vlm, "URL", "http://ai.example.org:8090")  # on another computer: as before
        assert vlm.available() is False and proxy.seen
