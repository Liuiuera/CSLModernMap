"""One exported HTML per short-lived phone transfer."""

import base64
import gzip
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from csmodernmap.engine.exports import Exports
from csmodernmap.engine.phone_share import PhoneShare


def download(share, path, token):
    client = HTTPConnection(*share.server_address, timeout=3)
    try:
        client.request("GET", path, headers={"Authorization": "Bearer " + token})
        result = client.getresponse()
        return result.status, result.read()
    finally:
        client.close()


def test_only_latest_export_can_be_claimed_once(tmp_path):
    html = tmp_path / "city.html"
    html.write_bytes(b"<html>" + b"x" * 400000 + b"</html>")
    backend = SimpleNamespace(busy=False, document=SimpleNamespace(city_name="泉都", issues=[]))
    epoch = 3
    exports = Exports(backend, lambda: epoch, tmp_path, None, None, lambda *_: None, None)
    commands = exports.commands()
    params = {"path": str(html), "address": "127.0.0.1"}
    with pytest.raises(ValueError):
        commands["startPhoneShare"](params)
    exports._begin({}, "normal", "HTML", html)
    exports.callbacks()["web_result"](html, None)
    with pytest.raises(ValueError):
        commands["startPhoneShare"]({**params, "path": str(tmp_path / "other.html")})
    try:
        qr = commands["startPhoneShare"](params)
        assert base64.b64decode(qr["qr"]).startswith(b"\x89PNG")
        assert qr["state"] == "waiting" and 0 < qr["seconds"] <= 120
        share = exports.phone
        assert download(share, "/other", share.token)[0] == 404
        assert download(share, "/map", "invalid")[0] == 404
        assert download(share, "/map", share.token) == (200, html.read_bytes())
        share.worker.join(2)
        status = commands["phoneShareStatus"]({})
        assert status["state"] == "sent" and status["bytes"] == html.stat().st_size
        assert share.socket.fileno() == -1 and share.file.closed
    finally:
        commands["stopPhoneShare"]({})
    epoch += 1
    with pytest.raises(ValueError):
        commands["startPhoneShare"](params)


def test_expiry_and_cancel_release_the_export(tmp_path):
    html = tmp_path / "city.html"
    html.write_bytes(b"local")
    with pytest.raises(ValueError):
        PhoneShare(html, "City", "0.0.0.0")
    expired = PhoneShare(html, "City", "127.0.0.1", lifetime=0.05)
    expired.worker.join(2)
    assert expired.status()["state"] == "expired"
    assert expired.file.closed and expired.socket.fileno() == -1
    cancelled = PhoneShare(html, "City", "127.0.0.1")
    cancelled.cancel()
    assert cancelled.status()["state"] == "cancelled"
    assert cancelled.file.closed and cancelled.socket.fileno() == -1


def test_gzip_stream_preserves_html_and_reports_original_bytes(tmp_path):
    html = tmp_path / "city.html"
    content = ("<script>window.__CSL_SCENE__=[" + '"泉都",' * 90000 + 'null];</script>').encode()
    html.write_bytes(content)
    share = PhoneShare(html, "泉都", "127.0.0.1")
    client = HTTPConnection(*share.server_address, timeout=3)
    try:
        client.request("GET", "/map", headers={"Authorization": "Bearer " + share.token,
                                                "Accept-Encoding": "gzip"})
        response = client.getresponse()
        assert response.status == 200 and response.getheader("Content-Encoding") == "gzip"
        assert response.getheader("Content-Length") is None
        compressed = response.read()
        assert len(compressed) < len(content)
        assert gzip.decompress(compressed) == content
        share.worker.join(2)
        status = share.status()
        assert status["state"] == "sent"
        assert status["bytes"] == status["size"] == len(content)
    finally:
        client.close()
        share.cancel()
