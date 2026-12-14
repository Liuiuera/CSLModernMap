"""POI 映射注册表：区分导出的 ItemClass/Service 与 BuildingAI 类型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Mapping

import yaml


@dataclass(frozen=True)
class MappingEntry:
    """单条映射记录。"""
    poi_kind: str
    display: str = "visible"
    parent: str = "standalone"
    ai_type: str = ""


@dataclass(frozen=True)
class PoiKindDef:
    """POI 语义类型定义。"""
    label_zh: str
    icon_key: str
    priority: int
    min_zoom: float
    display: str = "visible"


@dataclass(frozen=True)
class PoiMappingRegistry:
    """完整的 POI 映射注册表，从 poi_mapping.yaml 加载。"""
    poi_kinds: Mapping[str, PoiKindDef] = field(default_factory=dict)
    mappings: tuple[MappingEntry, ...] = ()
    item_classes: Mapping[str, str | None] = field(default_factory=dict)
    sub_services: Mapping[str, str] = field(default_factory=dict)
    services: Mapping[str, str] = field(default_factory=dict)

    # ---- 查找索引 ----
    _by_ai_type: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        by_ai = {}
        for entry in self.mappings:
            if entry.ai_type:
                by_ai[entry.ai_type] = entry
        object.__setattr__(self, "_by_ai_type", by_ai)
        object.__setattr__(self, "_folded_item_classes", {k.casefold(): v for k, v in self.item_classes.items()})
        object.__setattr__(self, "_folded_sub_services", {k.casefold(): v for k, v in self.sub_services.items()})
        object.__setattr__(self, "_folded_services", {k.casefold(): v for k, v in self.services.items()})

    def lookup(self, *, ai_type: str) -> MappingEntry | None:
        return self._by_ai_type.get(ai_type)

    def lookup_building(self, item_class: str, service: str,
                        sub_service: str) -> MappingEntry | None:
        # 精确的设施分类优先于服务枚举；显式 null 表示装饰/轨道等不显示。
        if item_class.casefold() in self._folded_item_classes:
            kind = self._folded_item_classes[item_class.casefold()]
            return MappingEntry(kind or "other", display="visible" if kind else "hidden")
        entry = self.lookup(ai_type=item_class)
        if entry is not None:
            return entry
        kind = self._folded_sub_services.get(sub_service.casefold()) or self._folded_services.get(service.casefold())
        return MappingEntry(kind) if kind else None

    def get_kind(self, poi_kind: str) -> PoiKindDef | None:
        return self.poi_kinds.get(poi_kind)

    def require_kind(self, poi_kind: str) -> PoiKindDef:
        value = self.get_kind(poi_kind)
        if value is None:
            raise KeyError(f"unknown POI kind: {poi_kind!r}")
        return value


def _parse_kinds(raw: dict) -> dict[str, PoiKindDef]:
    result = {}
    for kind, spec in (raw or {}).items():
        result[kind] = PoiKindDef(
            label_zh=str(spec.get("label_zh", kind)),
            icon_key=str(spec.get("icon_key", kind)),
            priority=int(spec.get("priority", 5)),
            min_zoom=float(spec.get("min_zoom", 0.8)),
            display=str(spec.get("display", "visible")),
        )
    return result


def _parse_mappings(raw: list) -> tuple[MappingEntry, ...]:
    entries = []
    for item in (raw or ()):
        entries.append(MappingEntry(
            poi_kind=str(item.get("poi_kind", "other")),
            display=str(item.get("display", "visible")),
            parent=str(item.get("parent", "standalone")),
            ai_type=str(item.get("ai_type", "")),
        ))
    return tuple(entries)


@lru_cache(maxsize=1)
def load_mapping_registry() -> PoiMappingRegistry:
    """加载内置建筑分类表。用户图标映射由 direct_mapping 单独处理。"""
    with Path(__file__).with_name("poi_mapping.yaml").open(encoding="utf-8") as stream:
        raw = yaml.safe_load(stream) or {}
    return PoiMappingRegistry(
        poi_kinds=_parse_kinds(raw.get("poi_kinds", {})),
        mappings=_parse_mappings(raw.get("mappings", [])),
        item_classes=raw.get("item_classes", {}),
        sub_services=raw.get("sub_services", {}),
        services=raw.get("services", {}),
    )


def clear_cache() -> None:
    load_mapping_registry.cache_clear()
