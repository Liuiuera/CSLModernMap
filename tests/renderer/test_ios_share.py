"""The installation and Home Screen pages use the same LAN origin."""
import base64
import gzip
import json
import shutil
from http.client import HTTPConnection
from io import BytesIO

from pathlib import Path

import pytest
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
        assert b'id="diagnostics"' not in html and b'cmmMetrics' not in html
        assert b"{{icon." not in html and b"{{ionicons}}" not in html
        assert "max-age" in headers["Cache-Control"]
        assert request("GET", "/", Host="other.example")[0] == 404
        assert request("GET", "/map", Origin="http://other.example")[0] == 404
        assert request("POST", "/map", Origin="http://other.example")[0] == 404
        with Image.open(BytesIO(request("GET", "/icon.png")[2])) as icon:
            icon.verify()
        for i in range(1, 5):
            assert request("GET", f"/install-{i}.png")[1]["Content-Type"] == "image/png"
        for _ in range(2):
            status, headers, data = request("POST", "/map", Origin=share.origin)
            assert status == 200 and data == payload
            assert headers["Cache-Control"] == "no-store"
    finally:
        share.cancel()
    assert share.file.closed and not share.worker.is_alive()


def test_file_picker_reads_chunk_in_sandbox(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    chunk = base64.b64encode(gzip.compress('"泉都"'.encode())).decode()
    path = tmp_path / "city.html"
    path.write_text(f"""<!DOCTYPE html><html><body>
<script type="application/json" id="cmm-scene">{{"format":"cmm-chunks-v1","manifest":{{}}}}</script>
<script type="application/octet-stream" data-cmm-chunk="source:city">{chunk}</script>
<script type="module">
document.body.dataset.city = await window.__CSL_CHUNK_TRANSPORT__.readJson("source:city");
</script></body></html>""", encoding="utf8")
    with playwright.sync_playwright() as pw:
        executable = pw.chromium.executable_path
        if not Path(executable).exists() and not (executable := shutil.which("chromium")):
            pytest.skip("Chromium is required for the iOS file picker")
        share = PhoneShare("127.0.0.1", port=0)
        try:
            browser = pw.chromium.launch(headless=True, executable_path=executable)
            page = browser.new_page(locale="zh-CN", viewport={"width": 390, "height": 844})
            page.goto(share.origin)
            page.set_default_timeout(5000)
            page.click('[data-open="settings"]')
            hint = page.inner_text('#settings [data-i18n="ios.phone.cache_hint"]')
            assert "系统可能自动清理缓存" in hint
            page.click('[data-open="about"]')
            assert page.inner_text("#aboutTitle") == "关于"
            release = json.loads((Path(__file__).parents[2] / "version.json").read_text("utf-8"))
            assert page.inner_text("#aboutVersion") == "v" + release["ios_version"]
            assert "Liuiuera" in page.inner_text("#about")
            assert page.locator("#about a").count() == 2
            page.click("#aboutNotes summary")
            assert page.text_content("#aboutNotes p") == release["changenote_zh"]
            page.click("#checkUpdate")
            assert page.is_visible("#cancelUpdate")
            share.publish(path, "泉都")
            page.fill("#code", share.code)
            page.wait_for_selector("#update[open]")
            assert "已是最新版本" in page.inner_text("#updateStatus")
            assert share.sent == 0
            page.click("#update .close")
            page.click('[data-open="settings"]')
            page.click('[data-open="about"]')
            status = share.status()
            share.status = lambda: {**status, "iosVersion": "10.0"}
            page.click("#checkUpdate")
            page.wait_for_selector("#reloadApp")
            assert "→ v10.0" in page.inner_text("#updateStatus")
            assert share.sent == 0
            page.click("#update .close")
            page.click('[data-open="settings"]')
            page.locator("#autoOpen").uncheck()
            page.click("#settings .close")
            page.fill("#code", share.code)
            page.wait_for_selector("#reloadApp")
            page.click("#update .close")
            page.locator("#receivedNote").wait_for(state="visible")
            assert page.inner_text("#receivedNote") == hint
            assert page.locator("#download").get_attribute("href").startswith("blob:")
            page.click("#again")
            page.set_input_files("#picker", path)
            page.frame_locator("iframe").locator('body[data-city="泉都"]').wait_for(state="attached", timeout=5000)
            browser.close()
        finally:
            share.cancel()
