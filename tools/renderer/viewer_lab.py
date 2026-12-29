"""Run the manual Viewer lab with python tools/renderer/viewer_lab.py."""

import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RENDERER = ROOT / "dev/CSLModernMapRenderer"
DIST = RENDERER / "viewer/dist"
IOS = RENDERER / "resources/ios"
SAMPLES = {
    key: ROOT / f".tmp/viewer-hig-{key}.html"
    for key in ("satellite", "city", "paired", "single")
}
HOST, PORT = "127.0.0.1", 8791


def scene(path):
    # Read only the embedded JSON. Never execute the export's old scripts.
    data = path.read_bytes()
    marker = b"<script>window.__CSL_SCENE__="
    start = data.index(marker) + len(marker)
    return data[start:data.index(b";</script>", start)]


def frame(style):
    template = (DIST / "index.html").read_text(encoding="utf-8")
    template, count = re.subn(
        r'src="[.]/assets/(index-[\w-]+[.]js)"',
        r'src="/frame.js" data-viewer="/assets/\1"', template,
    )
    if count != 1:
        raise ValueError("无法确定 Viewer 的脚本入口")
    if style == "ios":
        template = template.replace("</head>", '<link rel="stylesheet" href="/skin.css"></head>')
    if style != "native":
        pointer = "mouse" if style in ("win", "mac") else "touch"
        template = template.replace('.css"', f'.css?{pointer}=1"')
    return template.encode()


def sheet(path, query):
    css = path.read_text(encoding="utf-8")
    if "touch" in query or "mouse" in query:
        touch = "touch" in query
        for feature, active in (("pointer:coarse", touch), ("hover:none", touch), ("hover:hover", not touch)):
            css = css.replace(f"({feature})", "(min-width:0px)" if active else "(max-width:0px)")
    css = re.sub(r"env\(safe-area-inset-(\w+)\)", r"var(--lab-\1, 0px)", css)
    return css.encode()


def resource(path, query):
    if path == "/":
        return "text/html", (HERE / "viewer_lab.html").read_bytes()
    if path == "/frame":
        return "text/html", frame(query.get("style", ["native"])[0])
    if path == "/frame.js":
        return "text/javascript", (HERE / "viewer_lab_frame.js").read_bytes()
    if path == "/lab.js":
        return "text/javascript", (HERE / "viewer_lab.js").read_bytes()
    if path == "/skin.js":
        icons = (IOS / "ionicons.json").read_bytes()
        return "text/javascript", (IOS / "viewer.js").read_bytes().replace(b"'{{ionicons}}'", icons)
    if path == "/skin.css":
        return "text/css", sheet(IOS / "viewer.css", query)
    if path == "/preview-errors.js" or re.fullmatch(r"/assets/(index-[\w-]+|maplibre-gl-csp-worker)\.js", path):
        return "text/javascript", (DIST / path[1:]).read_bytes()
    if re.fullmatch(r"/assets/index-[\w-]+\.css", path):
        return "text/css", sheet(DIST / path[1:], query)
    if path.startswith("/scene/") and path[7:] in SAMPLES:
        return "application/json", scene(SAMPLES[path[7:]])
    raise FileNotFoundError(path)


class Lab(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") != f"{HOST}:{PORT}":
            self.send_error(403)
            return
        url = urlsplit(self.path)
        try:
            mime, data = resource(url.path, parse_qs(url.query))
            status = 200
        except FileNotFoundError as error:
            status, mime, data = 404, "text/plain", f"找不到文件 {error.filename or url.path}".encode()
        except (OSError, ValueError) as error:
            status, mime, data = 500, "text/plain", f"无法读取 Viewer 或场景数据。{error}".encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass  # Switched to another sample while the previous one was loading.


if __name__ == "__main__":
    with ThreadingHTTPServer((HOST, PORT), Lab) as server:
        print(f"CMM Viewer Lab  http://{HOST}:{PORT}/", flush=True)
        server.serve_forever()
