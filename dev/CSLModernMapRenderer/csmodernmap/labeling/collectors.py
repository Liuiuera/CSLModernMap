"""收集首批迁移的地图标注候选对象。

收集器只读取 MapData，并在进入渲染器专属的放置及绘制流程前统一处理名称回退。"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from .model import Label, LabelAnchor, LabelKind, LabelSource, stable_label_id
from .style_resolver import style_ref_for
from ..layers.district_layer import visible_administrative_districts


INVALID_POS = -4915.2


def _text(value: Any) -> str:
    return str(value or "").strip()


def _valid_point(point: Any) -> bool:
    if point is None:
        return False
    try:
        x, z = float(point.x), float(point.z)
    except (AttributeError, TypeError, ValueError):
        return False
    return x != INVALID_POS or z != INVALID_POS


def _first_point(entity: Any) -> Any | None:
    points = getattr(entity, "points", ()) or ()
    point = points[0] if points else None
    return point if _valid_point(point) else None


def _make(kind: str, source: str, text: str, ref_kind: str, ref_id: int,
          position: LabelAnchor, *, priority: int, detail_max: int = 3) -> Label:
    return Label(
        id=stable_label_id(kind, ref_kind, ref_id, text),
        type=kind,
        source=source,
        text=text,
        ref_kind=ref_kind,
        ref_id=ref_id,
        position=position,
        priority=priority,
        layer="label",
        visibility="AUTO",
        detail_min=0,
        detail_max=detail_max,
        collision_group="base_text",
        style_ref=style_ref_for(kind),
    )


def collect_district_names(mapdata: Any, params: Mapping[str, Any] | None = None) -> list[Label]:
    labels: list[Label] = []
    for district in visible_administrative_districts(mapdata):
        text = _text(getattr(district, "name", ""))
        point = _first_point(district)
        if not text or point is None:
            continue
        labels.append(_make(
            LabelKind.DISTRICT_NAME, LabelSource.GAME, text, "district",
            district.id, LabelAnchor("POINT", point.x, point.z), priority=60,
        ))
    return labels


def collect_road_names(mapdata: Any, params: Mapping[str, Any] | None = None, *, chains=None) -> list[Label]:
    labels: list[Label] = []
    params = params or {}
    show_player = bool(params.get("road_player_names", True))
    from .road_paths import street_chains
    for chain in (street_chains(mapdata) if chains is None else chains):
        if (chain.source == "CUSTOM" and not show_player) or (
                chain.source == "GAME" and not params.get("use_game_names", False)):
            continue
        labels.append(_make(LabelKind.ROAD_NAME, chain.source, chain.text, "segment", chain.id,
                            LabelAnchor("LINE"), priority=40))
    return labels


DEFAULT_COLLECTORS: dict[str, Callable] = {
    LabelKind.DISTRICT_NAME: collect_district_names,
    LabelKind.ROAD_NAME: collect_road_names,
}


def collect_labels(mapdata: Any, params: Mapping[str, Any] | None = None,
                   registry: Mapping[str, Callable] | None = None) -> list[Label]:
    """使用本次排版指定的收集器，默认收集行政区名和道路名。"""
    active = DEFAULT_COLLECTORS if registry is None else registry
    labels: list[Label] = []
    for collector in active.values():
        labels.extend(collector(mapdata, params))
    return sorted(labels, key=lambda item: (item.type, item.ref_id, item.id))
