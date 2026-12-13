"""管理地图文档会话及其派生服务缓存。

DocumentSession 封装 MapDocument，并按服务名和参数指纹缓存昂贵的派生结果。切换地图时释放整个会话，避免跨地图残留引用。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Callable
from uuid import uuid4

from .model import MapDocument
from .transit_domain import JobParams
from ..performance import current_recorder, perf_span, measured

if TYPE_CHECKING:
    from ..services.poi.model import POIJobParams


def _fingerprint(params: dict[str, Any] | Any) -> str:
    """按键排序后序列化参数以生成稳定指纹；不可序列化值使用其文本表示。"""
    if params is None:
        return "none"
    if isinstance(params, str):
        return params
    try:
        text = json.dumps(params, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        text = repr(params)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _road_order_params(accurate: bool):
    from ..preview_road_order import VERSION
    return {"version": VERSION, "accurate": accurate}


class ServiceCache:
    """按服务名和参数指纹缓存派生结果；会话对应单个文档，切换文档时整体释放。"""

    def __init__(self) -> None:
        self._store: dict[tuple[str, str], Any] = {}
        self._hits: int = 0
        self._misses: int = 0

    def get_or_compute(
        self,
        service: str,
        params: dict[str, Any] | Any,
        compute: Callable[[], Any],
    ) -> Any:
        """返回已有服务结果，缺失时按参数计算并缓存。"""
        key = (service, _fingerprint(params))
        result = self._store.get(key)
        if result is not None:
            self._hits += 1
            if (recorder := current_recorder()) is not None:
                recorder.add_counter(f"cache.{service}.hit")
            return result
        self._misses += 1
        if (recorder := current_recorder()) is not None:
            recorder.add_counter(f"cache.{service}.miss")
        with perf_span(recorder, f"service.{service}.compute"):
            result = compute()
        self._store[key] = result
        return result

    def get(self, service: str, params: dict[str, Any] | Any) -> Any | None:
        key = (service, _fingerprint(params))
        return self._store.get(key)

    def put(self, service: str, params: dict[str, Any] | Any, value: Any) -> None:
        key = (service, _fingerprint(params))
        self._store[key] = value

    def invalidate(self, service: str | None = None) -> None:
        """清除全部缓存项或指定服务的缓存项。"""
        if service is None:
            self._store.clear()
        else:
            keys_to_remove = [k for k in self._store if k[0] == service]
            for k in keys_to_remove:
                del self._store[k]

    def invalidate_except(self, services: set[str]) -> None:
        """只保留明确不受本次变更影响的服务，未知依赖仍失效。"""
        for key in tuple(self._store):
            if key[0] not in services:
                self._store.pop(key, None)

    def keep_only(self, service: str, params: dict[str, Any] | Any) -> None:
        """Keep a single slot for *service* + *params*, dropping variants.

        全图级大对象（山影等）在会话内反复调参时会按参数累积多份
        全网格数组；调用方可在写入新值前用它把该服务限制为 1 槽。
        """
        keep = (service, _fingerprint(params))
        for key in [k for k in self._store
                    if k[0] == service and k != keep]:
            del self._store[key]

    @property
    def stats(self) -> dict[str, int]:
        return {
            "entries": len(self._store),
            "hits": self._hits,
            "misses": self._misses,
        }

    def __contains__(self, key: tuple[str, Any]) -> bool:
        service, params = key
        return (service, _fingerprint(params)) in self._store

    def __len__(self) -> int:
        return len(self._store)


@dataclass
class DocumentSession:
    """A document together with its derived service cache.

    Create one session per open document.  All renders (full, spot,
    tile, SVG, 拼图) share the same session so that expensive derivations
    like road scenes, water geometry and hillshade are computed once.
    """

    document: MapDocument
    service_cache: ServiceCache = field(default_factory=ServiceCache)
    preview_id: str = field(default_factory=lambda: uuid4().hex, init=False, repr=False, compare=False)
    _pending_road_geometry: Any = field(default=None, init=False, repr=False, compare=False)
    _surface_cache: Any = field(default=None, init=False, repr=False)
    _surface_fingerprint: str | None = field(default=None, init=False, repr=False)

    # 常用派生服务的便捷访问入口。

    def for_background_render(self):
        """Share map records while isolating per-render, lazily generated data."""
        from copy import copy
        document = copy(self.document)
        document.__dict__.pop("_session", None)
        background = DocumentSession(document)
        # 只读取已发布的文档级几何，像素变换、可见性和生长阶段由任务单独处理。
        growth = self.service_cache.get("city_growth", {})
        if growth is not None:
            background.service_cache.put("city_growth", {}, growth)
        scene = self.service_cache.get("road_scene", {})
        if scene is not None:
            background.service_cache.put("road_scene", {}, scene)
            for accurate in (False, True):
                params = _road_order_params(accurate)
                order = self.service_cache.get("road_order", params)
                if order is not None:
                    background.service_cache.put("road_order", params, order)
        if self._surface_cache is not None:
            background._surface_cache = self._surface_cache.snapshot()
            background._surface_fingerprint = self._surface_fingerprint or self.preview_id
        return background

    def navigation(self) -> dict:
        from ..services.navigation import compile_navigation
        return self.service_cache.get_or_compute(
            "navigation", {"schema": 1}, lambda: compile_navigation(self.document))

    def road_scene(self, params: dict[str, Any] | None = None) -> Any:
        """返回当前文档缓存的 RoadScene。"""
        from ..road_geometry import build_road_scene
        return self.service_cache.get_or_compute(
            "road_scene", params or {},
            lambda: build_road_scene(self.document))

    def clear_road_cache(self):
        self._pending_road_geometry = None
        self.service_cache.invalidate("road_order")
        self.service_cache.invalidate("road_scene")

    def road_order(self, *, accurate: bool = True) -> Any:
        """在预览和 PNG 之间共享特定模式的道路等级和边界。"""
        from ..preview_road_order import build_road_order, prepare_road_geometry

        @measured("roads.build_order")
        def compute():
            scene = self.road_scene()
            # Qt 几何仅从基础预览移交给同一会话的精确阶段，不传入后台或瓦片进程。
            geometry, self._pending_road_geometry = self._pending_road_geometry, None
            if geometry is None or geometry.scene is not scene:
                geometry = prepare_road_geometry(scene)
            order = build_road_order(scene, accurate=accurate, geometry=geometry)
            if not accurate and self.service_cache.get("road_order", _road_order_params(True)) is None:
                self._pending_road_geometry = geometry
            return order

        return self.service_cache.get_or_compute("road_order", _road_order_params(accurate), compute)

    def water_geometry(self, params: dict[str, Any] | None = None) -> Any:
        """返回文档原生的缓存水域轮廓几何。"""
        from ..layers.water_layer import water_geometry_for_document
        return self.service_cache.get_or_compute(
            "water_geometry", params or {},
            lambda: water_geometry_for_document(self.document, **(params or {})))

    def ground_distance(self, params: dict[str, Any] | None = None) -> Any:
        """返回缓存的建成区距离字段。"""
        from ..ground_model import builtup_distance_field
        return self.service_cache.get_or_compute(
            "ground_distance", params or {},
            lambda: builtup_distance_field(self.document, **(params or {})))

    @measured("service.surface_model")
    def surface_model(self, params: dict[str, Any] | None = None) -> Any:
        """返回预览和导出共享的渲染器无关字段。"""
        from ..services.surface_compiler import (
            SurfaceCompileOptions,
            SurfaceCompiler,
        )
        options = SurfaceCompileOptions(**(params or {}))
        if self._surface_cache is None:
            from ..services.surface_cache import SurfaceCache
            self._surface_cache = SurfaceCache()
        # 缓存只属于当前文档。独立编译器跨文档复用时仍需内容指纹。
        return SurfaceCompiler(self._surface_cache).compile(
            self.document, options, fingerprint=self._surface_fingerprint or self.preview_id,
            keep_occupancy=False)

    def facility_catalog(self, *, legacy: bool = False) -> Any:
        from ..services.poi.facility import build_facility_groups
        return self.service_cache.get_or_compute(
            "facility_catalog", "legacy" if legacy else "native",
            lambda: build_facility_groups(self._legacy_view() if legacy else self.document))

    def hillshade(self, params: dict[str, Any] | None = None) -> Any:
        """返回缓存的地形晕渲数组。"""
        return self.service_cache.get_or_compute(
            "hillshade", params or {},
            lambda: self._compute_hillshade(params or {}))

    def traffic_snapshot(self) -> Any:
        """返回缓存的类型化交通快照，缺失时为 None。"""
        from ..traffic import ensure_snapshot
        return self.service_cache.get_or_compute(
            "traffic_snapshot", {},
            lambda: ensure_snapshot(self.document.traffic))

    def station_name_index(self) -> Any:
        from ..services.transit.name import StationNameIndex
        return self.service_cache.get_or_compute(
            "station_name_index", {}, lambda: StationNameIndex(self._legacy_view()))

    def transit_model(self, params: JobParams | None = None) -> Any:
        """返回缓存的交通渲染上下文。"""
        params = params or JobParams()
        return self.service_cache.get_or_compute(
            "transit_model", asdict(params),
            lambda: self._build_transit_model(params))

    def poi_catalog(self, params: POIJobParams | None = None, *, override_path: str | None = None) -> Any:
        """同一份映射即使冻结到不同的临时文件也共用目录。"""
        from ..services.poi.service import produce
        from ..services.poi.direct_mapping import load_mapping_snapshot
        from ..services.poi.model import POIJobParams
        params = params or POIJobParams()
        mapping = load_mapping_snapshot(override_path)
        return self.service_cache.get_or_compute(
            "poi_catalog", f"{params.fingerprint}:{mapping.fingerprint}",
            lambda: produce(self._legacy_view(), params, direct=mapping.entries, session=self))

    def labels(self, params: dict[str, Any] | None = None) -> Any:
        """返回缓存的标注流程结果。"""
        return self.service_cache.get_or_compute(
            "labels", params or {},
            lambda: self._build_labels(params or {}))

    # 内部辅助入口。

    @measured("service._legacy_view")
    def _legacy_view(self) -> Any:
        """返回由标准文档支持的延迟 MapData 兼容视图；字段按需读取并在同文档渲染中共享。"""
        from .document_view import MapDocumentView
        return self.service_cache.get_or_compute(
            "_legacy_view", {},
            lambda: MapDocumentView(self.document))

    def _compute_hillshade(self, params: dict) -> Any:
        from ..terrain import hillshade as _hillshade
        terrain = self.document.terrain
        height = terrain.height.values
        if height is None:
            return None
        cell = terrain.cell or 16.0
        return _hillshade(height, cell, **{
            k: v for k, v in params.items()
            if k in ("azimuth", "altitude", "exaggeration")
        })

    def _build_transit_model(self, params: JobParams) -> Any:
        from ..services.transit import build_transit_model
        return build_transit_model(self._legacy_view(), params,
                                   name_index_factory=self.station_name_index, facilities=False)

    def _build_labels(self, params: dict) -> Any:
        from ..labeling import LabelPipeline
        return LabelPipeline().run(self._legacy_view(), params)

    # 会话生命周期管理。

    def release(self) -> None:
        """清除所有缓存的派生结果。"""
        self._pending_road_geometry = None
        self.service_cache.invalidate()
        if self._surface_cache is not None:
            self._surface_cache.clear()

    def __getstate__(self) -> dict[str, Any]:
        """从分块工作进程载荷中排除进程局部表面缓存及其锁，避免无效且昂贵的序列化。"""
        state = dict(self.__dict__)
        state["_pending_road_geometry"] = None
        state["_surface_cache"] = None
        return state

    def __del__(self) -> None:
        self.release()
