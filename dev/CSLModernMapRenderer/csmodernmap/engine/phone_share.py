"""只在用户打开分享对话框期间提供本次导出的单个 HTML 文件。"""
import base64
import gzip
import hashlib
import ipaddress
import os
import secrets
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

    def do_GET(self):
        session = self.server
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

    def __init__(self, path, city, address, *, lifetime=120):
        import segno
        ip = ipaddress.IPv4Address(address)
        if str(ip) != "127.0.0.1" and not any(ip in subnet for subnet in _LAN):
            raise ValueError("Expected a private IPv4 address")
        self.token = secrets.token_urlsafe(24)
        self.cancelled = threading.Event()
        self.state = "waiting"
        self.sent = 0
        self.client = None
        self.file = path.open("rb")
        try:
            self.size = os.fstat(self.file.fileno()).st_size
            digest = hashlib.file_digest(self.file, "sha256").hexdigest()
            self.file.seek(0)
            super().__init__((str(ip), 0), _Download)
            host = "10.0.2.2" if ip.is_loopback else str(ip)
            query = urlencode({"name": (city or path.stem)[:80], "size": self.size,
                               "sha256": digest, "token": self.token})
            code = segno.make_qr(f"cmm://{host}:{self.server_port}/map?{query}", error="m")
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
