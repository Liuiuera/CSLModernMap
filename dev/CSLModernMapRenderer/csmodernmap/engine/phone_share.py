"""One LAN window serves the installation guide and its selected export."""
import base64
from contextlib import nullcontext
import errno
import gzip
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import ipaddress
import json
import logging
import os
import random
import shutil
import socket
import threading
from urllib.parse import quote

from ..task_error import TaskFailure, capture_error
from .ios_share import _assets, phone_release

_LAN = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
PHONE_PORT, PHONE_FALLBACK_PORT = 6868, 6869


# Pack the three RFC 1918 ranges in _LAN order, without the public gaps.
# Five base-31 characters always start with a letter. The last digit varies
# by share so clients can notice a changed map on the same computer.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _connection_code(ip):
    offset = 0
    for subnet in _LAN:
        if ip in subnet:
            value = offset + int(ip) - int(subnet.network_address)
            code = random.choice("23456789")
            for _ in range(5):
                value, digit = divmod(value, len(_ALPHABET))
                code = _ALPHABET[digit] + code
            return code
        offset += subnet.num_addresses
    raise ValueError("Expected a private IPv4 address")


def _broadcast_address(ip, prefix):
    if prefix is None or ip.is_loopback or prefix > 30:
        return None
    subnet = ipaddress.IPv4Network((ip, prefix), strict=False)
    if any(subnet.subnet_of(net) for net in _LAN):
        return str(subnet.broadcast_address)
    return None


class _Download(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def handle_route(self):
        s = self.server
        if s.cancelled.is_set():
            return self.send_error(410)
        if self.headers.get("Host") not in s.hosts:
            return self.send_error(404)
        path = self.path.partition("?")[0]
        if self.command == "POST":
            if path != "/map" or self.headers.get("Origin") != s.origin:
                return self.send_error(404)
            return self.send_map()
        if path == "/map" and self.command == "GET" and not self.headers.get("Origin"):
            return self.send_map()
        if path == "/CMM.apk" and s.apk_size:
            with s.apk.open("rb") as file:
                self.send_response(200)
                self.send_header("Content-Disposition", 'attachment; filename="CMM.apk"')
                self.headers_for("application/vnd.android.package-archive", s.apk_size)
                if self.command == "GET":
                    shutil.copyfileobj(file, self.wfile)
            return
        if path == "/info":
            body = json.dumps(s.status()).encode()
            mime = "application/json"
        elif path in s.assets:
            mime, body = s.assets[path]
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; "
                         "img-src 'self' blob: data:; frame-src blob:; worker-src blob: data:; "
                         "connect-src 'self' blob: data:; font-src data:; manifest-src 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.headers_for(mime, len(body), cache=path in s.assets and path != "/install")
        if self.command == "GET":
            self.wfile.write(body)

    do_GET = do_HEAD = do_POST = handle_route

    def headers_for(self, mime, length, cache=False):
        self.send_header("Content-Type", mime)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "private, max-age=86400" if cache else "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()

    def send_map(self):
        s = self.server
        if s.file is None:
            return self.send_error(404)
        s.file.seek(0)
        s.sent = 0
        s.state = "sending"
        compress = self.command == "GET" and self.headers.get("Accept-Encoding") == "gzip"
        try:
            self.send_response(200)
            self.send_header("X-CMM-City", quote(s.city, safe=""))
            if compress:
                self.send_header("Content-Encoding", "gzip")
            self.headers_for("application/octet-stream", None if compress else s.size)
            stream = (gzip.GzipFile(fileobj=self.wfile, mode="wb", compresslevel=1)
                      if compress else nullcontext(self.wfile))
            with stream as output:
                while s.sent < s.size and not s.cancelled.is_set():
                    chunk = s.file.read(min(256 * 1024, s.size - s.sent))
                    if not chunk:
                        raise OSError("Export changed during transfer")
                    output.write(chunk)
                    s.sent += len(chunk)
        except OSError:
            s.state = "failed"
        else:
            s.state = "sent" if s.sent == s.size else "cancelled"


class PhoneShare(HTTPServer):
    allow_reuse_address = os.name != "nt"
    timeout = .25

    def __init__(self, address, *, prefix=None, port=PHONE_PORT, apk=None):
        import segno
        ip = ipaddress.IPv4Address(address)
        if str(ip) != "127.0.0.1" and not any(ip in subnet for subnet in _LAN):
            raise ValueError("Expected a private IPv4 address")
        self.broadcast = _broadcast_address(ip, prefix)
        self.assets = _assets()
        self.apk = apk
        self.apk_size = apk.stat().st_size if apk and apk.is_file() else 0
        self.cancelled = threading.Event()
        self.state = "preparing"
        self.sent = self.size = 0
        self.city = self.code = None
        self.summary = {}
        self.client = self.file = None
        self.computer = socket.gethostname()
        try:
            super().__init__((str(ip), port), _Download)
        except OSError as error:
            if error.errno in (errno.EADDRINUSE, 10048):
                category = "phone_port_busy"
            elif error.errno in (errno.EACCES, 10013):
                # Windows can deny a bind for both exclusive use and reserved ports.
                category = "phone_port_denied"
            else:
                raise
            details = capture_error(error, stage="openPhoneShare")
            details.update(category=category, port=port)
            raise TaskFailure(details) from error
        self.host = f"{ip}:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.hosts = {self.host}
        if ip.is_loopback:
            self.hosts.add(f"10.0.2.2:{self.server_port}")
        self.url = self.origin + "/install"
        png = BytesIO()
        segno.make_qr(self.url, error="m").save(png, kind="png", scale=6)
        self.qr = base64.b64encode(png.getvalue()).decode("ascii")
        self.worker = threading.Thread(target=self._serve, name="phone-share", daemon=True)
        self.worker.start()

    @classmethod
    def open(cls, address, *, prefix=None, apk=None):
        try:
            return cls(address, prefix=prefix, port=PHONE_PORT, apk=apk)
        except TaskFailure as error:
            if error.diagnostic["category"] not in {"phone_port_busy", "phone_port_denied"}:
                raise
            return cls(address, prefix=prefix, port=PHONE_FALLBACK_PORT, apk=apk)

    def publish(self, path, city, *, summary=None):
        if self.file is not None:
            raise ValueError("A map is already being shared")
        file = path.open("rb")
        self.size = os.fstat(file.fileno()).st_size
        if not self.size:
            file.close()
            raise ValueError("Empty CMM map")
        self.city = (city or path.stem)[:80]
        self.summary = summary or {}
        address = self.server_address[0]
        host = "10.0.2.2" if address == "127.0.0.1" else address
        self.code = _connection_code(ipaddress.IPv4Address(host))
        self.file = file
        self.state = "waiting"
        if self.server_address[0] != "127.0.0.1":
            threading.Thread(target=self._announce, name="phone-discovery", daemon=True).start()

    def _announce(self):
        # Keep both packets on the selected link. Some access points filter multicast.
        address = self.server_address[0]
        payload = f"CMM/1 {self.code}".encode()
        destinations = ["239.255.68.68"]
        if self.broadcast:
            destinations.append(self.broadcast)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((address, 0))
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            failed = set()
            while not self.cancelled.is_set():
                for destination in destinations:
                    try:
                        sock.sendto(payload, (destination, self.server_port))
                        failed.discard(destination)
                    except OSError as error:
                        if destination not in failed:
                            logging.getLogger(__name__).warning("CMM discovery to %s: %s", destination, error)
                            failed.add(destination)
                self.cancelled.wait(2)

    def process_request(self, request, client_address):
        self.client = request
        try:
            if not self.cancelled.is_set():
                super().process_request(request, client_address)
            else:
                self.shutdown_request(request)
        finally:
            self.client = None

    def _serve(self):
        with self:
            while not self.cancelled.is_set():
                self.handle_request()
            if self.file:
                self.file.close()
            self.state = "cancelled"

    def status(self):
        release = phone_release()
        return {"state": self.state, "bytes": self.sent, "size": self.size, "city": self.city, **self.summary,
                "androidVersion": release["android_version"], "androidVersionCode": release["android_version_code"],
                "iosVersion": release["ios_version"],
                "code": self.code, "computer": self.computer, "apkSize": self.apk_size}

    def cancel(self):
        self.cancelled.set()
        client = self.client
        if client is not None:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.worker.join()
