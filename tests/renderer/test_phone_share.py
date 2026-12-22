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

def test_install_code_serves_only_bundled_apk_and_allows_browser_retries(tmp_path, monkeypatch):
    from csmodernmap import _paths

    monkeypatch.setattr(_paths, "is_bundled", lambda: True)
    monkeypatch.setattr(_paths, "bundle_root", lambda: tmp_path)
    exports = Exports(None, lambda: 1, tmp_path, None, None, None, None)
    commands = exports.commands()
    params = {"address": "127.0.0.1", "path": str(tmp_path / "unrelated.html")}
    with pytest.raises(FileNotFoundError):
        commands["startApkShare"](params)
    content = b"PK" + bytes(range(256)) * 4000
    (tmp_path / "CMM.apk").write_bytes(content)
    info = commands["startApkShare"](params)
    share = exports.phone
    try:
        assert 120 < info["seconds"] <= 300 and info["size"] == len(content)
        assert base64.b64decode(info["qr"]).startswith(b"\x89PNG")
        guide = f"/{share.token}/"
        client = HTTPConnection(*share.server_address, timeout=3)
        try:
            client.request("GET", guide)
            response = client.getresponse()
            page = response.read().decode("utf-8")
            assert response.status == 200 and "下载 Android 版" in page
            assert share.apk_path in page and "安装指引" in page
        finally:
            client.close()
        for path in ("/map", "/CMM.apk", "/wrong/CMM.apk", "/favicon.ico"):
            assert download(share, path, share.token)[0] == 404
        for method in ("HEAD", "GET", "GET"):
            client = HTTPConnection(*share.server_address, timeout=3)
            try:
                client.request(method, f"/{share.token}/CMM.apk", headers={"Accept-Encoding": "gzip"})
                response = client.getresponse()
                assert response.status == 200
                assert response.getheader("Content-Type") == "application/vnd.android.package-archive"
                assert response.getheader("Content-Disposition") == 'attachment; filename="CMM.apk"'
                assert response.getheader("Content-Length") == str(len(content))
                assert response.getheader("Content-Encoding") is None
                assert response.read() == (b"" if method == "HEAD" else content)
            finally:
                client.close()
        assert share.status()["state"] == "waiting"
        html = tmp_path / "map.html"
        html.write_bytes(b"map")
        exports.last_html = (str(html), "City", 1)
        commands["startPhoneShare"]({"address": "127.0.0.1", "path": str(html)})
        assert share.file.closed and share.socket.fileno() == -1
        assert download(exports.phone, "/map", exports.phone.token) == (200, b"map")
    finally:
        commands["stopPhoneShare"]({})


def test_install_code_expires(tmp_path):
    apk = tmp_path / "CMM.apk"
    apk.write_bytes(b"PK")
    share = PhoneShare(apk, None, "127.0.0.1", apk=True, lifetime=0.05)
    share.worker.join(2)
    assert share.status()["state"] == "expired"
    assert share.file.closed and share.socket.fileno() == -1
