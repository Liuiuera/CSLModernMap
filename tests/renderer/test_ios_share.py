"""The installation and Home Screen pages use the same LAN origin."""
from http.client import HTTPConnection
from io import BytesIO

from PIL import Image

from csmodernmap.engine.phone_share import PhoneShare


def test_scan_url_then_receive_repeatedly(tmp_path):
    path = tmp_path / "city.html"
    payload = b"<!DOCTYPE html><html>" + b"x" * 500000 + b"</html>"
    path.write_bytes(payload)
    share = PhoneShare("127.0.0.1", port=0)
    share.publish(path, "双湾市")

    def request(method, route, **headers):
        conn = HTTPConnection(*share.server_address, timeout=3)
        try:
            conn.request(method, route, headers=headers)
            result = conn.getresponse()
            return result.status, result.headers, result.read()
        finally:
            conn.close()

    try:
        assert request("GET", "/install?source=camera")[0] == 200
        status, headers, html = request("GET", "/")
        assert status == 200 and b'type="file"' in html and b'id="autoCache"' in html
        assert b"{{app." not in html and b"<!DOCTYPE html><html>" not in html
        assert b"{{icon." not in html and b"{{ionicons}}" not in html and b"Ionicons 8.1.1" in html
        assert "max-age" in headers["Cache-Control"]
        assert request("GET", "/", Host="other.example")[0] == 404
        assert request("GET", "/map", Origin="http://other.example")[0] == 404
        assert request("POST", "/map", Origin="http://other.example")[0] == 404
        assert b'"/icon.png?v=2"' in html
        with Image.open(BytesIO(request("GET", "/icon.png?v=2")[2])) as icon:
            assert icon.size == (180, 180) and icon.mode == "RGB"
            assert all(icon.getpixel((x, y)) == (105, 183, 230) for x in (0, 179) for y in (0, 179))
        for i in range(1, 5):
            assert request("GET", f"/install-{i}.png")[1]["Content-Type"] == "image/png"
        for _ in range(2):
            status, headers, data = request("POST", "/map", Origin=share.origin)
            assert status == 200 and data == payload
            assert headers["Cache-Control"] == "no-store"
    finally:
        share.cancel()
    assert share.file.closed and not share.worker.is_alive()
