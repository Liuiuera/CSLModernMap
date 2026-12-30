"""将独立于主题的 CMM 数据编译为共享表面模型。"""
from __future__ import annotations

from ..performance import measured

import hashlib
import json
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

from ..built_area import (
    DEFAULT_EXCLUDE_SERVICES,
    _build_mask,
)
from ..cmm.model import District, MapDocument
from ..cmm.surface_model import (
    SURFACE_SCHEMA_VERSION,
    SurfaceField,
    SurfaceModel,
    WorldTransform,
)
from ..map_extent import hundred_tiles_bounds, layer_grid_bounds
from ..natural_landscape import is_natural_landscape
from ..ground_model import _chamfer_distance
from .surface_cache import SurfaceCache


BUILDING_RULES_VERSION = "building-rules-v3-natural-landscape"
DISTRICT_RULES_VERSION = "district-rules-v1"


@dataclass(frozen=True)
class SurfaceCompileOptions:
    cell_meters: float = 8.0
    distance_clamp_meters: float = 32767.0
    include_water: bool = True
    include_buildings: bool = True
    include_parks: bool = False
    include_districts: bool = True
    building_rules_version: str = BUILDING_RULES_VERSION
    district_rules_version: str = DISTRICT_RULES_VERSION
    exclude_services: tuple[str, ...] = DEFAULT_EXCLUDE_SERVICES
    built_area_buffer_meters: float = 0.0

    def normalized(self) -> "SurfaceCompileOptions":
        cell = min(max(float(self.cell_meters), 4.0), 64.0)
        clamp = min(max(float(self.distance_clamp_meters), cell), 32767.0)
        return SurfaceCompileOptions(
            cell_meters=cell,
            distance_clamp_meters=clamp,
            include_water=bool(self.include_water),
            include_buildings=bool(self.include_buildings),
            include_parks=bool(self.include_parks),
            include_districts=bool(self.include_districts),
            building_rules_version=str(self.building_rules_version),
            district_rules_version=str(self.district_rules_version),
            exclude_services=tuple(str(v) for v in self.exclude_services),
            built_area_buffer_meters=max(0.0, float(self.built_area_buffer_meters)),
        )


def _update_array(digest, value: np.ndarray | None) -> None:
    if value is None:
        digest.update(b"none")
        return
    array = np.ascontiguousarray(value)
    digest.update(str(array.shape).encode("ascii"))
    digest.update(array.dtype.str.encode("ascii"))
    digest.update(array.view(np.uint8))


@measured("surface.fingerprint")
def document_surface_fingerprint(document: MapDocument) -> str:
    """计算影响表面编译结果的数据指纹。"""
    digest = hashlib.sha256()
    digest.update(document.schema_version.encode("utf-8"))
    digest.update(str(document.metadata.origin.source_name).encode("utf-8"))
    digest.update(str(document.metadata.exported_at).encode("utf-8"))
    digest.update(np.asarray(layer_grid_bounds(document), dtype="<f8").tobytes())
    _update_array(digest, document.terrain.water_depth.values)
    game = document.metadata.origin.game.lower()
    for building in document.buildings:
        digest.update(str(building.id).encode("ascii"))
        digest.update(str(building.service).encode("utf-8"))
        digest.update(b"\x01" if is_natural_landscape(building, game) else b"\x00")
        for point in building.footprint.points:
            digest.update(np.asarray((point.x, point.z), dtype="<f8").tobytes())
    for district in document.districts:
        if district.is_background:
            continue
        digest.update(str(district.id).encode("ascii"))
        digest.update(str(district.kind).encode("utf-8"))
        digest.update(str(district.zone_kind).encode("utf-8"))
        digest.update(np.asarray((district.grid_cell,), dtype="<f8").tobytes())
        if district.grid_outline:
            digest.update(b"grid_outline")
            digest.update(np.asarray(district.grid_outline.origin, dtype="<f8").tobytes())
            for ring in district.grid_outline.rings:
                digest.update(len(ring).to_bytes(4, "little"))
                digest.update(np.asarray(ring, dtype="<i8").tobytes())
        for point in district.grid_points:
            digest.update(np.asarray((point.x, point.z), dtype="<f8").tobytes())
        if district.boundary is not None:
            for point in district.boundary.points:
                digest.update(np.asarray((point.x, point.z), dtype="<f8").tobytes())
    return digest.hexdigest()


def surface_cache_key(document: MapDocument, options: SurfaceCompileOptions, *, fingerprint: str | None = None) -> str:
    if fingerprint is None:
        fingerprint = document_surface_fingerprint(document)
    return _surface_key(options.normalized(), fingerprint, keep_occupancy=True)


def _surface_key(options: SurfaceCompileOptions, fingerprint: str, *, keep_occupancy: bool) -> str:
    shape_params = {
        "schema": SURFACE_SCHEMA_VERSION,
        "document": fingerprint,
        "keep_occupancy": keep_occupancy,
        "cell": options.cell_meters,
        "distance_clamp": options.distance_clamp_meters,
        "water": options.include_water,
        "buildings": options.include_buildings,
        "parks": options.include_parks,
        "districts": options.include_districts,
        "building_rules": options.building_rules_version,
        "district_rules": options.district_rules_version,
        "exclude_services": options.exclude_services,
        "built_area_buffer_meters": options.built_area_buffer_meters,
    }
    payload = json.dumps(shape_params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@measured("surface.resample_water")
def _resample_scalar(document: MapDocument, transform: WorldTransform) -> np.ndarray | None:
    grid = document.terrain.water_depth
    source = grid.values
    if source is None or source.size == 0 or grid.cell <= 0:
        return None
    source = np.asarray(source, dtype=np.float32)
    # 在目标网格中心进行双线性采样，数组轴对应 CMM 的正 Z 和正 X 方向。
    x = transform.origin_x + (np.arange(transform.cols) + 0.5) * transform.cell_meters
    z = transform.origin_z + (np.arange(transform.rows) + 0.5) * transform.cell_meters
    sx = (x - grid.origin.x) / grid.cell
    sz = (z - grid.origin.z) / grid.cell
    if hundred_tiles_bounds(document) is not None:
        sx -= 0.5
        sz -= 0.5
    x0 = np.clip(np.floor(sx).astype(np.int32), 0, source.shape[1] - 1)
    z0 = np.clip(np.floor(sz).astype(np.int32), 0, source.shape[0] - 1)
    x1 = np.minimum(x0 + 1, source.shape[1] - 1)
    z1 = np.minimum(z0 + 1, source.shape[0] - 1)
    fx = np.clip(sx - x0, 0.0, 1.0).astype(np.float32)
    fz = np.clip(sz - z0, 0.0, 1.0).astype(np.float32)
    top = source[z0[:, None], x0[None, :]] * (1.0 - fx)[None, :]
    top += source[z0[:, None], x1[None, :]] * fx[None, :]
    bottom = source[z1[:, None], x0[None, :]] * (1.0 - fx)[None, :]
    bottom += source[z1[:, None], x1[None, :]] * fx[None, :]
    return (top * (1.0 - fz)[:, None] + bottom * fz[:, None]).astype(np.float16)


@measured("surface.buildings_distance")
def _building_fields(document: MapDocument, transform: WorldTransform,
                     options: SurfaceCompileOptions) -> tuple[np.ndarray, np.ndarray]:
    got = _build_mask(
        document, transform.cell_meters, options.exclude_services,
        *transform.bounds,
    )
    # _build_mask 使用同一世界范围和网格，整图掩膜与 transform 对齐。
    inside = (np.asarray(got[0], dtype=np.uint8) > 127 if got is not None else
              np.zeros((transform.rows, transform.cols), dtype=bool))
    signed = _signed_distance(inside, transform.cell_meters, options.distance_clamp_meters)
    if options.include_parks:
        # 仅建筑扩张，公园保持原轮廓。
        signed -= options.built_area_buffer_meters
        parks = document.park_zones
        if parks:
            park_mask = Image.new("L", (transform.cols, transform.rows), 0)
            park_draw = ImageDraw.Draw(park_mask)
            for district in parks:
                _draw_district(park_draw, district, transform, 1)
            park_inside = np.asarray(park_mask, dtype=np.uint8) > 0
            park_signed = _signed_distance(park_inside, transform.cell_meters, options.distance_clamp_meters)
            np.minimum(signed, park_signed, out=signed)
    return inside, np.rint(signed).clip(-32767, 32767).astype(np.int16)


def _signed_distance(inside: np.ndarray, cell: float, clamp: float) -> np.ndarray:
    if not inside.any():
        return np.full(inside.shape, clamp, dtype=np.float32)
    outside_distance = _chamfer_distance(inside, cell, clamp)
    inside_distance = _chamfer_distance(~inside, cell, clamp)
    return np.where(inside, -inside_distance, outside_distance)


def _draw_district(draw: ImageDraw.ImageDraw, district: District, transform: WorldTransform,
                   fill: int) -> None:
    cell = transform.cell_meters
    x, z = transform.origin_x, transform.origin_z
    if district.grid_outline:
        for x0, z0, x1, z1 in district.grid_outline.rectangles(district.grid_cell):
            draw.rectangle(((x0-x)/cell, (z0-z)/cell, (x1-x)/cell, (z1-z)/cell), fill=fill)
        return
    if district.boundary is not None:
        pixels = [((point.x - x) / cell, (point.z - z) / cell) for point in district.boundary.points]
        if len(pixels) >= 3:
            draw.polygon(pixels, fill=fill)
        return
    radius = max(float(district.grid_cell or cell) * 0.5, 0.5)
    for point in district.grid_points:
        draw.rectangle(((point.x - radius - x) / cell, (point.z - radius - z) / cell,
                        (point.x + radius - x) / cell, (point.z + radius - z) / cell), fill=fill)


@measured("surface.districts")
def _district_field(document: MapDocument, transform: WorldTransform
                    ) -> tuple[np.ndarray, dict[int, int]]:
    image = Image.new("I", (transform.cols, transform.rows), 0)
    draw = ImageDraw.Draw(image)
    label_to_id: dict[int, int] = {}
    for label, district in enumerate(document.districts, start=1):
        if district.is_background:
            continue
        if label > 65535:
            break
        label_to_id[label] = district.id
        _draw_district(draw, district, transform, label)
    return np.asarray(image, dtype=np.uint16), label_to_id


class SurfaceCompiler:
    """同步编译表面模型，调用方可安排到会话工作线程。"""

    def __init__(self, cache: SurfaceCache | None = None) -> None:
        self.cache = cache

    def compile(self, document: MapDocument,
                options: SurfaceCompileOptions | None = None, *, fingerprint: str | None = None,
                keep_occupancy: bool = True) -> SurfaceModel:
        options = (options or SurfaceCompileOptions()).normalized()
        fingerprint = fingerprint if fingerprint is not None else document_surface_fingerprint(document)
        key = _surface_key(options, fingerprint, keep_occupancy=keep_occupancy)
        cached = self.cache.get(key) if self.cache is not None else None
        if cached is not None:
            return cached
        x, z, east, north = layer_grid_bounds(document)
        transform = WorldTransform(x, z, options.cell_meters,
                                   round((north - z) / options.cell_meters),
                                   round((east - x) / options.cell_meters))
        water = _resample_scalar(document, transform) if options.include_water else None
        occupancy = distance = None
        if options.include_buildings:
            inside, distance = _building_fields(document, transform, options)
            if keep_occupancy:
                occupancy = inside.view(np.uint8)
        districts = label_to_id = None
        if options.include_districts:
            districts, label_to_id = _district_field(document, transform)
        model = SurfaceModel(
            world_transform=transform,
            cache_key=key,
            water_field=(None if water is None else SurfaceField(
                water, "water_depth", "linear", "source-depth")),
            building_occupancy=(None if occupancy is None else SurfaceField(
                occupancy, "building_occupancy", "nearest", "boolean")),
            built_area_distance=(None if distance is None else SurfaceField(
                distance, "built_area_signed_distance", "linear", "meters")),
            district_labels=(None if districts is None else SurfaceField(
                districts, "district_labels", "nearest", "label-id")),
            metadata={
                "document_fingerprint": fingerprint,
                "building_rules_version": options.building_rules_version,
                "district_rules_version": options.district_rules_version,
                "district_label_to_id": label_to_id or {},
            },
        )
        return self.cache.put(model) if self.cache is not None else model
