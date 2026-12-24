"""HTTP health endpoint for the Prometheus app.

The app self-reports its health on a small HTTP server (a browser can hit it):
which machine it is running on, which build (version + git commit), and whether
it is alive. A central dashboard (Spark Hub) fetches this from every machine.

The build identity (version + commit) is stamped into each release by
``scripts/release.sh`` into a ``BUILD_INFO`` file at the release root; this
module reads it back so the running app can name its own build. When the stamp
is missing (e.g. running from a dev checkout) the fields report ``unknown``
rather than guessing.

The endpoint host/port come from config (``ui.health_host`` / ``ui.health_port``),
the same pattern as the WebSocket bridge's ``ui.ws_host`` / ``ui.ws_port``.
"""
from __future__ import annotations

import json
import logging
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("voicectl.health")

# BUILD_INFO sits at the release root (next to pyproject.toml / src/), written by
# release.sh. Two lines: the version (vN) and the git commit (short SHA).
_BUILD_INFO = Path(__file__).resolve().parents[3] / "BUILD_INFO"


def _read_build_info() -> tuple[str, str, str]:
    """Return (version, commit, build_number) stamped by release.sh.

    The release has no .git, so all three are recorded at build time. Missing
    fields report "unknown" rather than guessing.
    """
    try:
        lines = _BUILD_INFO.read_text().strip().splitlines()
    except OSError:
        return "unknown", "unknown", "unknown"

    def field(i):
        return lines[i].strip() if len(lines) > i and lines[i].strip() else "unknown"

    return field(0), field(1), field(2)


def health_payload() -> dict:
    """The JSON the health endpoint serves: app, build identity, device, status."""
    version, commit, build = _read_build_info()
    return {
        "app": "prometheus",
        "version": version,
        "commit": commit,
        "build": build,
        "device": socket.gethostname(),
        "status": "ok",
    }


class _HealthHandler(BaseHTTPRequestHandler):
    """Serves GET /health (and /healthz) as JSON. Everything else is 404."""

    def log_message(self, format, *args):  # keep the health probe quiet
        pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/healthz"):
            body = json.dumps(health_payload()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"not found")


class HealthServer:
    """A tiny HTTP server that serves the health payload. Runs in a thread so it
    never blocks the app's asyncio loop."""

    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self._httpd: ThreadingHTTPServer | None = None

    def start(self):
        import threading
        self._httpd = ThreadingHTTPServer((self.host, self.port), _HealthHandler)
        t = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        t.start()
        log.info("health endpoint on http://%s:%d/health", self.host, self.port)

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None