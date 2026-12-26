"""在分享窗口中临时提供安装包或一次性地图下载。"""
import base64
import gzip
import hashlib
import ipaddress
import os
import secrets
import shutil
import socket
import sys
import threading
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from urllib.parse import urlencode

_LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class _Download(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, format, *args):
        pass

    def do_HEAD(self):
        session = self.server
        if session.apk and self._path_matches(self.path, session.guide_path):
            return self._guide(head=True)
        self._apk()

    def _path_matches(self, path, expected):
        return path.isascii() and secrets.compare_digest(path, expected)

    def _guide(self, *, head=False):
        session = self.server
        if time.monotonic() >= session.deadline or session.cancelled.is_set():
            self.send_error(410)
            return
        body = session.guide.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _apk(self):
        session = self.server
        if not session.apk or not self._path_matches(self.path, session.apk_path):
            self.send_error(404)
            return
        if time.monotonic() >= session.deadline or session.cancelled.is_set():
            self.send_error(410)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.android.package-archive")
        self.send_header("Content-Disposition", 'attachment; filename="CMM.apk"')
        self.send_header("Content-Length", str(session.size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "GET":
            # 浏览器可能预取或重试。串行处理，每次从头发送，保留监听。
            session.file.seek(0)
            shutil.copyfileobj(session.file, self.wfile)

    def do_GET(self):
        session = self.server
        if session.apk:
            if self._path_matches(self.path, session.guide_path):
                return self._guide()
            return self._apk()
        auth = self.headers.get("Authorization", "")
        if (self.path != "/map" or not auth.isascii()
                or not secrets.compare_digest(auth, "Bearer " + session.token)):
            self.send_error(404)
            return
        if time.monotonic() >= session.deadline or session.cancelled.is_set():
            self.send_error(410)
            return
        # HTTPServer 串行处理，领取后不再接受任何新连接。
        session.state = "sending"
        session.server_close()
        compress = self.headers.get("Accept-Encoding") == "gzip"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        if compress:
            self.send_header("Content-Encoding", "gzip")
        else:
            self.send_header("Content-Length", str(session.size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        # 进度和二维码中的大小均按原始 HTML 字节计。
        stream = (gzip.GzipFile(fileobj=self.wfile, mode="wb", compresslevel=1)
                  if compress else nullcontext(self.wfile))
        with stream as output:
            while session.sent < session.size and not session.cancelled.is_set():
                chunk = session.file.read(min(256 * 1024, session.size - session.sent))
                if not chunk:
                    raise OSError("Export changed during transfer")
                output.write(chunk)
                session.sent += len(chunk)
        session.state = "sent" if session.sent == session.size else "cancelled"


class PhoneShare(HTTPServer):
    allow_reuse_address = False
    timeout = .25

    def __init__(self, path, city, address, *, lifetime=120, apk=False):
        import segno
        ip = ipaddress.IPv4Address(address)
        if str(ip) != "127.0.0.1" and not any(ip in subnet for subnet in _LAN):
            raise ValueError("Expected a private IPv4 address")
        self.token = secrets.token_urlsafe(24)
        self.apk = apk
        self.cancelled = threading.Event()
        self.state = "waiting"
        self.sent = 0
        self.client = None
        self.file = path.open("rb")
        try:
            self.size = os.fstat(self.file.fileno()).st_size
            super().__init__((str(ip), 0), _Download)
            host = "10.0.2.2" if ip.is_loopback else str(ip)
            if apk:
                self.apk_path = f"/{self.token}/CMM.apk"
                self.guide_path = f"/{self.token}/"
                self.guide = self._installation_guide(self.apk_path, self.size)
                url = f"http://{host}:{self.server_port}{self.guide_path}"
            else:
                digest = hashlib.file_digest(self.file, "sha256").hexdigest()
                self.file.seek(0)
                query = urlencode({"name": (city or path.stem)[:80], "size": self.size,
                                   "sha256": digest, "token": self.token})
                url = f"cmm://{host}:{self.server_port}/map?{query}"
            code = segno.make_qr(url, error="m")
            png = BytesIO()
            code.save(png, kind="png", scale=6)
            self.qr = base64.b64encode(png.getvalue()).decode("ascii")
            self.deadline = time.monotonic() + lifetime
            self.worker = threading.Thread(target=self._serve, name="phone-share", daemon=True)
            self.worker.start()
        except Exception:
            self.file.close()
            if hasattr(self, "socket"):
                self.server_close()
            raise

    def process_request(self, request, client_address):
        self.client = request
        try:
            super().process_request(request, client_address)
        finally:
            self.client = None

    def handle_error(self, request, client_address):
        if self.state == "sending":
            self.state = "cancelled" if self.cancelled.is_set() else "failed"
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)

    def _serve(self):
        with self.file, self:
            while self.state == "waiting":
                if self.cancelled.is_set():
                    self.state = "cancelled"
                elif time.monotonic() >= self.deadline:
                    self.state = "expired"
                else:
                    self.handle_request()

    @staticmethod
    def _installation_guide(download_url, size):
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>安装 CMM</title>
<style>
:root {{ color-scheme: light dark; font: 16px system-ui,sans-serif; }}
body {{ margin: 0; background: Canvas; color: CanvasText; }}
main {{ box-sizing: border-box; max-width: 520px; min-height: 100svh; margin: auto;
        padding: 24px 20px 20px; display: flex; flex-direction: column; }}
header {{ text-align: center; }}
.logo {{ width: 64px; height: 64px; margin: 0 auto 10px; border-radius: 16px;
        background: #69b7e6; }}
h1 {{ margin: 0; font-size: 26px; }}
.subtitle {{ margin: 5px 0 18px; color: GrayText; }}
.download {{ display: block; padding: 13px 16px; border-radius: 10px; text-align: center;
            background: #1675b8; color: white; font-weight: 700; text-decoration: none; }}
.meta {{ margin: 9px 0 18px; text-align: center; color: GrayText; font-size: 14px; }}
section {{ border-top: 1px solid GrayText; padding-top: 14px; }}
h2 {{ margin: 0 0 10px; font-size: 19px; }}
ol {{ margin: 0; padding-left: 25px; }}
li {{ margin: 0 0 9px; line-height: 1.4; }}
.note {{ margin: auto 0 0; padding-top: 12px; color: GrayText; font-size: 13px;
         text-align: center; }}
</style>
</head>
<body><main>
<header><svg class="logo" viewBox="0 0 1024 1024" aria-hidden="true">
<path fill="white" d="M430,145h65l-20,245h-73zM529,145h65l28,245h-73zM396,468h76l-32,397H275zM552,468h76l121,397H584zM150,390h724v78H150zM235,468h48v45h-48zM488,468h48v45h-48zM741,468h48v45h-48z"/>
</svg><h1>CMM</h1>
<p class="subtitle">随时随地浏览你的城市</p></header>
<a class="download" href="{download_url}" download>下载 Android 版</a>
<p class="meta">Android 10 及以上 · {size / 1048576:.2f} MiB</p>
<section><h2>安装指引</h2><ol>
<li>下载后，在浏览器的下载列表中打开 <b>CMM.apk</b>。</li>
<li>如系统提示，请在设置中允许此浏览器安装应用，再点「安装」。</li>
<li>打开 CMM，点击「扫码连接电脑」，扫描电脑上的地图二维码。</li>
</ol></section>
<p class="note">安装包由你的电脑通过局域网提供</p>
</main></body></html>"""

    def status(self):
        return {"state": self.state, "bytes": self.sent, "size": self.size,
                "seconds": max(0, int(self.deadline - time.monotonic() + .999))}

    def cancel(self):
        self.cancelled.set()
        client = self.client
        if client is not None:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # 请求已关闭。
        self.worker.join(timeout=1)
