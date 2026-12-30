"""通过回环地址发布不可变场景资源。"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import secrets
import shutil
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from ._paths import icons_library_dir
from .preview_geojson import _json_bytes, _preview_3d_bridges, _traffic_collection


_TRANSFER_CHUNK = 1024 * 1024
_POI_APPEARANCES = ("light", "dark", "line")


def poi_atlas_dir(appearance: str) -> Path:
    if appearance not in _POI_APPEARANCES:
        raise ValueError(f"Unknown POI appearance: {appearance}")
    return icons_library_dir("cn_icons") / "preview" / appearance


@lru_cache(maxsize=len(_POI_APPEARANCES))
def poi_atlas(appearance):
    directory = poi_atlas_dir(appearance)
    return directory, json.loads((directory / "poi-sprite.json").read_bytes())


@dataclass
class PreviewSceneBundle:
    root: Path
    scene_id: str
    revision: int
    manifest: dict
    _lock: Any = field(default_factory=threading.Lock, repr=False)
    _readers: int = field(default=0, init=False, repr=False)
    _retired: bool = field(default=False, init=False, repr=False)
    navigation_session: Any = field(default=None, repr=False)
    road_intersections: bool = True
    _navigation_lock: Any = field(default_factory=threading.Lock, repr=False)
    _traffic_lock: Any = field(default_factory=threading.Lock, repr=False)

    _preview3d_lock: Any = field(default_factory=threading.Lock, repr=False)
    _preview3d: bytes | None = field(default=None, init=False, repr=False)

    _forest_lock: Any = field(default_factory=threading.Lock, repr=False)
    _trees_lock: Any = field(default_factory=threading.Lock, repr=False)
    _trees: bytes | None = field(default=None, init=False, repr=False)

    def trees3d_payload(self, bounds=None) -> bytes | None:
        from .preview_trees import pack_trees

        if "trees3d" not in self.manifest:
            return None
        trees = self.navigation_session.document.trees
        if bounds is not None:
            data = pack_trees(trees, bounds)
            return data.encode("ascii") if data else None
        with self._trees_lock:
            if self._trees is None:
                data = pack_trees(trees, self.manifest["world"]["bounds"])
                if not data:
                    raise ValueError("Empty 3D tree source")
                self._trees = data.encode("ascii")
            return self._trees

    def _build_preview3d(self, bounds) -> bytes:
        from .preview_terrain import preview_3d_grid

        session = self.navigation_session
        bridges = _preview_3d_bridges(session.road_scene())
        if bounds is not None:
            from .export_clip import clip_bridges
            bridges = clip_bridges(bridges, bounds)
        return _json_bytes({
            "terrain": preview_3d_grid(session.document.terrain, bounds or self.manifest["world"]["bounds"]),
            "bridges": bridges,
        })

    def preview3d_payload(self, bounds=None) -> bytes | None:
        if self.navigation_session is None or "preview3d" not in self.manifest:
            return None
        # 导出选区直接从原始高程裁剪，避免先抽稀全图再放大局部。
        if bounds is not None:
            return self._build_preview3d(bounds)
        with self._preview3d_lock:
            if self._preview3d is None:
                self._preview3d = self._build_preview3d(None)
            return self._preview3d

    def forest_path(self) -> Path:
        """首次显示或导出时才编译选定档位。"""
        path = self.root / "forest-surface.png"
        with self._forest_lock:
            if not path.exists():
                from .preview_terrain import encode_rg16
                from .services.forest import forest_surface
                level = self.manifest["surfaceFields"]["forest"]["coverage"]
                field, _ = forest_surface(self.navigation_session, level)
                temporary = path.with_suffix(".tmp")
                encode_rg16(field.data.astype("f4") + 32768).save(temporary, format="PNG", compress_level=3)
                temporary.replace(path)
        return path

    def traffic_path(self) -> Path:
        path = self.root / "traffic.geojson"
        with self._traffic_lock:
            if not path.exists():
                if self.navigation_session is None:
                    raise RuntimeError("Traffic source requires a document session")
                body = _json_bytes(_traffic_collection(self.navigation_session))
                temporary = path.with_suffix(".tmp")
                temporary.write_bytes(body)
                temporary.replace(path)
        return path

    def navigation_payload(self) -> dict | None:
        if self.navigation_session is None:
            return None
        with self._navigation_lock:
            return self.navigation_session.navigation()

    def retain(self) -> None:
        with self._lock:
            if self._retired:
                raise RuntimeError("Preview snapshot has already been released")
            self._readers += 1

    def release(self) -> None:
        with self._lock:
            self._readers -= 1
            remove = self._retired and self._readers == 0
        if remove:
            shutil.rmtree(self.root, ignore_errors=True)

    def close(self) -> None:
        with self._lock:
            self._retired = True
            remove = self._readers == 0
        if remove:
            shutil.rmtree(self.root, ignore_errors=True)


class _PreviewHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    # 重建画布会同时请求多个场景资源；默认的 5 个待接受连接会在 Windows 上拒绝突发请求。
    request_queue_size = 64

    def __init__(self, address, owner):
        self.owner = owner
        super().__init__(address, _PreviewRequestHandler)


class _PreviewRequestHandler(BaseHTTPRequestHandler):
    server_version = "CSLPreview/1"

    def do_GET(self) -> None:
        try:
            self._serve()
        except ConnectionError:
            # 换图时浏览器会取消还在传输的请求。
            pass

    def _serve(self):
        owner = self.server.owner
        parts = [unquote(item) for item in urlsplit(self.path).path.split("/") if item]
        if not parts or parts[0] != owner.token:
            return self.send_error(404)
        if len(parts) == 1 or parts[1] == "viewer":
            return self._file(owner.viewer_dir, parts[2:] or ["index.html"])
        if (len(parts) == 4 and parts[1] == "poi" and parts[2] in _POI_APPEARANCES
                and parts[3] in ("poi-sprite.png", "poi-sprite.json")):
            return self._file(poi_atlas_dir(parts[2]), parts[3:])
        if len(parts) == 3 and parts[1] == "growth":
            asset = owner.growth_replay.asset(parts[2])
            return self._data(*asset) if asset is not None else self.send_error(404)
        if len(parts) < 3 or parts[1] != "scene":
            return self.send_error(404)

        # 查找与保留必须在同一把锁内，避免展示确认在读取途中删除旧包。
        with owner._lock:
            bundle = owner._bundles.get(parts[2])
            if bundle is not None:
                bundle.retain()
        if bundle is None:
            return self.send_error(404)
        try:
            relative = parts[3:] or ["manifest.json"]
            if relative == ["forest-surface.png"]:
                if "forest" not in bundle.manifest.get("surfaceFields", {}):
                    return self.send_error(404)
                try:
                    bundle.forest_path()
                except Exception:
                    logging.getLogger(__name__).exception("Forest source generation failed")
                    return self.send_error(500, "Forest source generation failed")
            if relative == ["traffic.geojson"]:
                try:
                    source = bundle.traffic_path().open("rb")
                except Exception:
                    logging.getLogger(__name__).exception("生成交通状态图层失败")
                    return self.send_error(500, "Traffic source generation failed")
                with source:
                    self._data_headers(os.fstat(source.fileno()).st_size, "application/geo+json; charset=utf-8")
                    return shutil.copyfileobj(source, self.wfile, length=_TRANSFER_CHUNK)
            if relative in (["preview3d.json"], ["trees3d.json"]):
                try:
                    body = bundle.trees3d_payload() if relative[0] == "trees3d.json" else bundle.preview3d_payload()
                except ValueError:
                    logging.getLogger(__name__).exception("3D preview generation failed")
                    return self.send_error(500, "3D preview generation failed")
                if body is None:
                    return self.send_error(404)
                return self._data(body, "application/json; charset=utf-8")
            if relative == ["navigation.json"]:
                payload = bundle.navigation_payload()
                if payload is None:
                    return self.send_error(404)
                return self._data(_json_bytes(payload), "application/json; charset=utf-8")
            return self._file(bundle.root, relative, scene=True)
        finally:
            bundle.release()

    def _data(self, body, mime, encoding=None):
        self._data_headers(len(body), mime, encoding)
        self.wfile.write(body)

    def _data_headers(self, size, mime, encoding=None):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        if encoding:
            self.send_header("Content-Encoding", encoding)
        self.end_headers()

    def _file(self, root, relative, *, scene=False):
        try:
            target = root.joinpath(*relative).resolve()
            relative_path = target.relative_to(root.resolve())
        except (OSError, ValueError):
            return self.send_error(404)
        if not target.is_file():
            return self.send_error(404)
        with target.open("rb") as source:
            size = os.fstat(source.fileno()).st_size
            body = None
            # 每次发布均创建独立且不可变的场景目录。清单禁止存储，其余资源按 URL 标识。
            if target.name == "manifest.json":
                etag = None
            elif scene:
                identity = str(relative_path).encode()
                etag = f'"{root.name}-{hashlib.sha256(identity).hexdigest()[:24]}"'
            else:
                # Viewer 与图集按内容校验，小文件直接复用计算摘要的字节。
                if size <= _TRANSFER_CHUNK:
                    body = source.read(size)
                    digest = hashlib.sha256(body)
                else:
                    digest = hashlib.file_digest(source, "sha256")
                    source.seek(0)
                etag = '"' + digest.hexdigest()[:24] + '"'
            if etag and self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                return self.end_headers()
            mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix in (".json", ".geojson"):
                mime = "application/geo+json; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            if etag:
                self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-store" if target.name == "manifest.json"
                             else "private, max-age=31536000, immutable")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if body is not None:
                self.wfile.write(body)
            else:
                shutil.copyfileobj(source, self.wfile, length=_TRANSFER_CHUNK)

    def log_message(self, _format: str, *_args) -> None:
        return


class PreviewSceneServer:
    """在本地回环地址提供预览器资源和当前不可变场景包。"""

    def __init__(self, viewer_dir: str | os.PathLike[str]):
        from .growth_replay import GrowthReplay
        self.growth_replay = GrowthReplay()
        self.viewer_dir = Path(viewer_dir).resolve()
        self.token = secrets.token_urlsafe(24)
        self._bundle: PreviewSceneBundle | None = None
        self._server: _PreviewHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._bundles: dict[str, PreviewSceneBundle] = {}

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("preview scene server is not running")
        return f"http://127.0.0.1:{self._server.server_address[1]}/{self.token}"

    @property
    def viewer_url(self) -> str:
        return self.base_url + "/viewer/index.html"

    @property
    def manifest_url(self) -> str:
        with self._lock:
            if self._bundle is None:
                raise RuntimeError("No preview scene")
            return self.base_url + "/scene/" + self._bundle.root.name + "/manifest.json"

    def start(self) -> str:
        if not (self.viewer_dir / "index.html").is_file():
            raise FileNotFoundError(
                f"Viewer 构建产物不存在：{self.viewer_dir}；请先运行 "
                "python tools/renderer/build_preview_viewer.py")
        if self._server is None:
            self._server = _PreviewHTTPServer(("127.0.0.1", 0), self)
            self._thread = threading.Thread(
                target=self._server.serve_forever,
                name="preview-scene-http", daemon=True,
            )
            self._thread.start()
        return self.viewer_url

    def replace_bundle(self, bundle: PreviewSceneBundle) -> None:
        with self._lock:
            self._bundle = bundle
            # 当前预览器确认展示后才清理旧版本。
            self._bundles[bundle.root.name] = bundle

    def acknowledge_bundle(self, name: str) -> bool:
        with self._lock:
            if self._bundle is None or name != self._bundle.root.name:
                return False
            retired = [bundle for key, bundle in self._bundles.items() if key != name]
            self._bundles = {name: self._bundle}
        for bundle in retired:
            bundle.close()
        return True


    def clear_bundles(self) -> None:
        self.growth_replay.reset()
        with self._lock:
            self._bundle = None
            retired = list(self._bundles.values())
            self._bundles.clear()
        for bundle in retired:
            bundle.close()

    def close(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        self.clear_bundles()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
