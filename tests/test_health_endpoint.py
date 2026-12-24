"""The health endpoint must report which machine + which build the app is on,
so a central dashboard can pull it. These tests pin the payload shape, the
BUILD_INFO reading, and that the HTTP server actually serves the JSON."""
import json
import urllib.request
from pathlib import Path

import pytest

from voicectl.ui_bridge import health


def test_payload_reports_app_device_and_status():
    p = health.health_payload()
    assert p["app"] == "prometheus"
    assert p["status"] == "ok"
    # device must be a non-empty hostname (which machine this is running on)
    assert isinstance(p["device"], str) and p["device"]


def test_build_info_missing_reports_unknown_not_a_guess(tmp_path, monkeypatch):
    # With no BUILD_INFO file (a dev checkout), version/commit/build must be
    # "unknown", never a fabricated value.
    monkeypatch.setattr(health, "_BUILD_INFO", tmp_path / "nope")
    assert health._read_build_info() == ("unknown", "unknown", "unknown")


def test_build_info_is_read_back(tmp_path, monkeypatch):
    stamp = tmp_path / "BUILD_INFO"
    stamp.write_text("1749ea0\n1749ea0\n217\n")
    monkeypatch.setattr(health, "_BUILD_INFO", stamp)
    assert health._read_build_info() == ("1749ea0", "1749ea0", "217")


def test_payload_carries_the_stamped_build(tmp_path, monkeypatch):
    stamp = tmp_path / "BUILD_INFO"
    stamp.write_text("1749ea0\n1749ea0\n217\n")
    monkeypatch.setattr(health, "_BUILD_INFO", stamp)
    p = health.health_payload()
    assert p["version"] == "1749ea0"
    assert p["commit"] == "1749ea0"
    assert p["build"] == "217"


def test_http_server_serves_health_json_on_a_free_port():
    # Bind an ephemeral port, serve, and pull it back over real HTTP.
    srv = health.HealthServer("127.0.0.1", 0)
    # ThreadingHTTPServer with port 0 picks a free port; read it back.
    import threading
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), health._HealthHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            assert r.status == 200
            body = json.loads(r.read())
        assert body["app"] == "prometheus"
        assert body["status"] == "ok"
        assert isinstance(body["device"], str) and body["device"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_healthz_alias_also_serves():
    import threading
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), health._HealthHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as r:
            assert r.status == 200
            assert json.loads(r.read())["app"] == "prometheus"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_unknown_path_is_404():
    import threading
    import urllib.error
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), health._HealthHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/nope", timeout=5)
        assert exc.value.code == 404
    finally:
        httpd.shutdown()
        httpd.server_close()