"""One exported HTML per short-lived phone transfer."""

import base64
import gzip
import ipaddress
import json
from pathlib import Path
import socket
import struct
import sys
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from csmodernmap.engine.exports import Exports
from csmodernmap.engine.phone_share import PhoneShare, _broadcast_address, _connection_code
from csmodernmap.task_error import TaskFailure, error_payload


def test_busy_port_shows_port_number_and_can_retry():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        host, port = listener.getsockname()
        with pytest.raises(TaskFailure) as failed:
            PhoneShare(host, port=port)
        payload = error_payload(failed.value)
        assert payload["category"] == "phone_port_busy"
        assert str(port) in payload["message"]
    share = PhoneShare(host, port=port)
    share.cancel()


def test_phone_bind_denied_is_not_a_file_error(monkeypatch):
    def denied(self):
        raise PermissionError(10013, "bind denied")

    monkeypatch.setattr(PhoneShare, "server_bind", denied)
    with pytest.raises(TaskFailure) as failed:
        PhoneShare("127.0.0.1")
    payload = error_payload(failed.value)
    assert payload["category"] == "phone_port_denied"
    assert "6868" in payload["message"]
    assert error_payload(PermissionError("file"))["category"] == "permission"


def test_open_phone_uses_backup_if_default_is_busy(monkeypatch, tmp_path):
    from csmodernmap.engine import phone_share

    path = tmp_path / "map.html"
    path.write_bytes(b"<!DOCTYPE html><html></html>")
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        default = blocker.getsockname()[1]
        monkeypatch.setattr(phone_share, "PHONE_PORT", default)
        monkeypatch.setattr(phone_share, "PHONE_FALLBACK_PORT", 0)
        share = PhoneShare.open("127.0.0.1")
        try:
            share.publish(path, "Map")
            assert share.server_port != default
            assert f":{share.server_port}/install" in share.url
            assert download(share)[1] == path.read_bytes()
        finally:
            share.cancel()


def download(share, path="/map"):
    client = HTTPConnection(*share.server_address, timeout=3)
    try:
        client.request("GET", path)
        result = client.getresponse()
        return result.status, result.read()
    finally:
        client.close()


@pytest.mark.parametrize("address,prefix,expected", [
    ("192.168.0.104", 24, "192.168.0.255"),
    ("10.42.12.18", 23, "10.42.13.255"),
    ("172.25.0.205", 28, "172.25.0.207"),
    ("192.168.1.1", 15, None),  # would span public addresses
    ("192.168.1.1", 31, None),
    ("127.0.0.1", 8, None),
])
def test_discovery_uses_only_selected_subnet(address, prefix, expected):
    assert _broadcast_address(ipaddress.IPv4Address(address), prefix) == expected


@pytest.mark.parametrize("address,prefix", [
    ("10.0.0.0", "AAAAA"), ("10.42.12.18", "C9SQP"), ("10.255.255.255", "VFFCS"),
    ("172.16.0.0", "VFFCT"), ("172.31.255.255", "WKNGT"),
    ("192.168.0.0", "WKNGU"), ("192.168.0.104", "WKNK7"), ("192.168.255.255", "WNUPV"),
])
def test_connection_code_encodes_whole_private_address(address, prefix):
    code = _connection_code(ipaddress.IPv4Address(address))
    assert len(code) == 6 and code[:5] == prefix and code[5] in "23456789"


def test_current_export_can_be_downloaded_repeatedly(tmp_path):
    html = tmp_path / "city.html"
    html.write_bytes(b"<html>" + b"x" * 400000 + b"</html>")
    document = SimpleNamespace(city_name="泉都", issues=[], buildings=[1, 2],
                               metadata=SimpleNamespace(counters={"population": 0}))
    backend = SimpleNamespace(busy=False, document=document)
    epoch = 3
    exports = Exports(backend, lambda: epoch, tmp_path, None, None, lambda *_: None, None)
    commands = exports.commands()
    params = {"path": str(html)}
    with pytest.raises(ValueError):
        commands["startPhoneShare"](params)
    welcome = commands["openPhoneShare"]({"address": "127.0.0.1"})
    assert json.loads(download(exports.phone, "/info")[1])["code"] is None
    exports._begin({}, "normal", "HTML", html)
    from csmodernmap.web_export_v2 import city_summary
    exports.callbacks()["file_done"](html, {"city": document.city_name, "summary": city_summary(document)})
    with pytest.raises(ValueError):
        commands["startPhoneShare"]({**params, "path": str(tmp_path / "other.html")})
    try:
        state = commands["startPhoneShare"](params)
        assert base64.b64decode(welcome["qr"]).startswith(b"\x89PNG")
        assert state["state"] == "waiting" and "seconds" not in state
        # Android emulator reaches the loopback server through 10.0.2.2.
        assert state["code"][:5] == "AAATV" and state["code"][5] in "23456789"
        info = json.loads(download(exports.phone, "/info")[1])
        release = json.loads((Path(__file__).parents[2] / "version.json").read_text("utf-8"))
        assert info["androidVersion"] == release["android_version"]
        assert info["androidVersionCode"] == release["android_version_code"]
        assert info["iosVersion"] == release["ios_version"]
        assert info["code"] == state["code"]
        assert (info["city"], info["population"], info["buildings"]) == ("泉都", 0, 2)
        share = exports.phone
        assert download(share, "/other")[0] == 404
        assert download(share) == (200, html.read_bytes())
        assert download(share) == (200, html.read_bytes())
        status = commands["phoneShareStatus"]({})
        assert status["state"] == "sent" and status["bytes"] == html.stat().st_size
        assert share.socket.fileno() != -1 and not share.file.closed
    finally:
        commands["stopPhoneShare"]({})
    epoch += 1
    with pytest.raises(ValueError):
        commands["startPhoneShare"](params)


def test_map_route_does_not_require_pairing_header(tmp_path):
    html = tmp_path / "map.html"
    html.write_bytes(b"map")
    share = PhoneShare("127.0.0.1", port=0)
    share.publish(html, "City")
    try:
        assert download(share) == (200, b"map")
    finally:
        share.cancel()

def test_cancel_releases_the_export(tmp_path):
    html = tmp_path / "city.html"
    html.write_bytes(b"local")
    with pytest.raises(ValueError):
        PhoneShare("0.0.0.0")
    cancelled = PhoneShare("127.0.0.1", port=0)
    cancelled.publish(html, "City")
    cancelled.cancel()
    assert cancelled.status()["state"] == "cancelled"
    assert cancelled.file.closed and cancelled.socket.fileno() == -1


def test_gzip_stream_preserves_html_and_reports_original_bytes(tmp_path):
    html = tmp_path / "city.html"
    content = ("<script>window.__CSL_SCENE__=[" + '"泉都",' * 90000 + 'null];</script>').encode()
    html.write_bytes(content)
    share = PhoneShare("127.0.0.1", port=0)
    share.publish(html, "泉都")
    client = HTTPConnection(*share.server_address, timeout=3)
    try:
        client.request("GET", "/map", headers={"Accept-Encoding": "gzip"})
        response = client.getresponse()
        assert response.status == 200 and response.getheader("Content-Encoding") == "gzip"
        assert response.getheader("Content-Length") is None
        compressed = response.read()
        assert len(compressed) < len(content)
        assert gzip.decompress(compressed) == content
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
    commands["openPhoneShare"](params)
    try:
        assert download(exports.phone, "/CMM.apk")[0] == 404
        assert download(exports.phone, "/install")[0] == 200
    finally:
        commands["stopPhoneShare"]({})
    content = b"PK" + bytes(range(256)) * 4000
    (tmp_path / "CMM.apk").write_bytes(content)
    info = commands["openPhoneShare"](params)
    share = exports.phone
    try:
        assert info["url"] == share.origin + "/install"
        assert json.loads(download(share, "/info")[1])["apkSize"] == len(content)
        assert base64.b64decode(info["qr"]).startswith(b"\x89PNG")
        guide = "/install"
        client = HTTPConnection(*share.server_address, timeout=3)
        try:
            client.request("GET", guide)
            response = client.getresponse()
            page = response.read().decode("utf-8")
            assert response.status == 200 and "下载 Android 版" in page
            assert "/CMM.apk" in page and "安装方法" in page
        finally:
            client.close()
        for path in ("/map", "/wrong/CMM.apk", "/favicon.ico"):
            assert download(share, path)[0] == 404
        for method in ("HEAD", "GET", "GET"):
            client = HTTPConnection(*share.server_address, timeout=3)
            try:
                client.request(method, "/CMM.apk", headers={"Accept-Encoding": "gzip"})
                response = client.getresponse()
                assert response.status == 200
                assert response.getheader("Content-Type") == "application/vnd.android.package-archive"
                assert response.getheader("Content-Disposition") == 'attachment; filename="CMM.apk"'
                assert response.getheader("Content-Length") == str(len(content))
                assert response.getheader("Content-Encoding") is None
                assert response.read() == (b"" if method == "HEAD" else content)
            finally:
                client.close()
        assert share.status()["state"] == "preparing"
        html = tmp_path / "map.html"
        html.write_bytes(b"map")
        exports.last_html = (str(html), "City", 1, {})
        commands["startPhoneShare"]({"address": "127.0.0.1", "path": str(html)})
        assert share is exports.phone and share.socket.fileno() != -1
        assert download(share, "/CMM.apk") == (200, content)
        assert download(exports.phone, "/map") == (200, b"map")
    finally:
        commands["stopPhoneShare"]({})


def test_interrupted_download_restarts_from_first_byte(tmp_path):
    path = tmp_path / "city.html"
    payload = bytes(range(256)) * 65536
    path.write_bytes(payload)
    share = PhoneShare("127.0.0.1", port=0)
    try:
        share.publish(path, "泉都")
        first = HTTPConnection(*share.server_address, timeout=3)
        first.request("GET", "/map")
        fmt = "hh" if sys.platform == "win32" else "ii"
        first.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(fmt, 1, 0))
        with first.getresponse() as response:
            assert response.read(1024) == payload[:1024]
        first.close()
        assert json.loads(download(share, "/info")[1])["state"] == "failed"
        assert download(share) == (200, payload)
        assert share.status()["bytes"] == len(payload)
    finally:
        share.cancel()
