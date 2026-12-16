"""实现标注位置选择策略。

旧版基础文字放置算法被移入统一流程，其采样常量和碰撞规则保持一致。"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Callable, Iterable

from ..cmm.model import RoadLevel
from ..path_model import normalize_angle
from ..road_hierarchy import visible_at_abstract_level
from .model import FilteredLabel, Label, LabelKind, PlacedLabel


class PlaceSpace:
    """保存一次标注流程中的共享占位信息。"""

    def __init__(self) -> None:
        self._points: dict[str, list[tuple[float, float]]] = defaultdict(list)
        self._bboxes: dict[str, list[tuple[float, float, float, float]]] = defaultdict(list)

    def add_point(self, group: str, x: float, y: float) -> None:
        self._points[str(group)].append((float(x), float(y)))

    def points(self, group: str) -> tuple[tuple[float, float], ...]:
        return tuple(self._points.get(str(group), ()))

    def report_occupancy(self, group: str, bbox: tuple[float, float, float, float]) -> None:
        self._bboxes[str(group)].append(tuple(float(v) for v in bbox))

    def overlaps(self, bbox) -> bool:
        return any(bbox[0] < other[2] and other[0] < bbox[2]
                   and bbox[1] < other[3] and other[1] < bbox[3]
                   for boxes in self._bboxes.values() for other in boxes)


def _resolve_size(value, raster_scale: float) -> float:
    return float(value) * raster_scale


class BaseTextPlacer:
    """为行政区和道路文字分配位置，避免道路文字覆盖已占用区域。"""

    def __init__(self, context: Any, mapdata: Any,
                 measure_text: Callable[[str, float, str | None], float]):
        self.ctx = context
        self.abstract_level = context.detail_policy.abstract_level
        self.has_highways = self.abstract_level > 2 and any(
            item.level is RoadLevel.HIGHWAY for item in mapdata.networks)
        self.measure_text = measure_text

    def _in_canvas(self, x: float, y: float) -> bool:
        width, height = self.ctx.image.size
        return 0 <= x <= width and 0 <= y <= height

    def _style(self, item: FilteredLabel) -> dict:
        return dict(item.style)

    def _point(self, label: Label) -> tuple[float, float] | None:
        if label.position.x is None or label.position.z is None:
            return None
        return self.ctx.transform(label.position.x, label.position.z)

    def _place_district(self, item: FilteredLabel, space: PlaceSpace) -> PlacedLabel | None:
        point = self._point(item.label)
        if point is None or not self._in_canvas(*point):
            return None
        space.add_point("base_text", *point)
        bbox = None
        metrics = getattr(self.ctx, 'shared', {}).get('base_text_metrics')
        if metrics is not None:
            cfg = item.style
            size = _resolve_size(cfg.get('size', 20), self.ctx.zoom / self.ctx.final_zoom)
            stroke = _resolve_size(cfg.get('stroke_width', 2), self.ctx.zoom / self.ctx.final_zoom)
            width, height = metrics(item.label.text, size, cfg, stroke)
            scale = self.ctx.style.get('labels.padding', 4) / 4
            pad = (round(stroke*4) + math.ceil(16*scale)
                   + math.ceil(12*float(cfg.get('stroke_blur', 0))))/4
            bbox = (point[0]-width/2-pad, point[1]-height/2-pad,
                    point[0]+width/2+pad, point[1]+height/2+pad)
            space.report_occupancy('base_text', bbox)
        return PlacedLabel(item.label, point[0], point[1], bbox=bbox, style=self._style(item))

    def _place_road(self, item: FilteredLabel, space: PlaceSpace) -> list[PlacedLabel]:
        label = item.label
        chain = self.ctx.shared["street_chains"][label.ref_id]
        level = chain.level
        if not visible_at_abstract_level(level, self.abstract_level, has_highways=self.has_highways):
            return []

        cfg = item.style
        sizes = cfg.get('by_level', {}).get(level, cfg)
        aa = self.ctx.zoom / self.ctx.final_zoom
        size = float(sizes['size']) * aa
        stroke = float(sizes['stroke_width']) * aa
        labels_cfg = self.ctx.style.get
        scale_step = float(labels_cfg('labels.road_repeat', 400)) * aa
        repeat_ratio = float(labels_cfg('labels.road_repeat_ratio', 3))
        padding_px = labels_cfg('labels.padding', 4) * aa
        metrics = self.ctx.shared.get('base_text_metrics')
        if metrics is not None:
            text_width, height = metrics(label.text, size, cfg, stroke)
            padding = padding_px + math.ceil(12*float(cfg.get('stroke_blur', 0)))/4
        else:
            text_width = self.measure_text(label.text, size, cfg.get("font")) + 2 * round(stroke)
            height, padding = size*1.5, 4
        spacing = max(scale_step, text_width * repeat_ratio)
        from .road_paths import text_path
        pixel_points = [self.ctx.transform(point.x, point.z) for point in chain.points]
        result: list[PlacedLabel] = []
        straight = metrics is None and self.ctx.shared.get("artwork_capture") is None
        for middle, strips, box in text_path(pixel_points, text_width, spacing, stroke, height,
                                            padding=padding, straight=straight):
            x, y, angle = middle
            if box[0] < 0 or box[1] < 0 or box[2] > self.ctx.image.width or box[3] > self.ctx.image.height:
                continue
            if space.overlaps(box):
                continue
            if any(math.hypot(x-qx, y-qy) < max(text_width, size) for qx, qy in space.points("base_text")):
                continue
            space.report_occupancy("base_text", box)
            result.append(PlacedLabel(label, x, y, angle=normalize_angle(angle), bbox=box, style=self._style(item),
                metadata={"size": size, "stroke_width": stroke, "text_run": strips}))
        return result

    def place_all(self, items: Iterable[FilteredLabel], space: PlaceSpace) -> list[PlacedLabel]:
        # 先为行政区预留空间，同类标注保持原来的优先级顺序。
        ordered = sorted(items, key=lambda item: item.label.type != LabelKind.DISTRICT_NAME)
        result: list[PlacedLabel] = []
        for item in ordered:
            if item.label.type == LabelKind.DISTRICT_NAME:
                placed = self._place_district(item, space)
                if placed is not None:
                    result.append(placed)
            elif item.label.type == LabelKind.ROAD_NAME:
                result.extend(self._place_road(item, space))
        return result
