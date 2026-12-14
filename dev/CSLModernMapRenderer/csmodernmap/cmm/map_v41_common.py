"""统一地图版本 4.1 的数据语义与诊断适配。"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .model import BuildingRole, DisplayName, NetworkKind, StopKind, TransitKind, ZoneKind
from .transit_domain import normalize_stop_kind


_LINE_KEYWORDS = (
    ("cable car line", TransitKind.CABLECAR),
    ("cablecar line", TransitKind.CABLECAR),
    ("monorail line", TransitKind.MONORAIL),
    ("metro line", TransitKind.METRO),
    ("train line", TransitKind.TRAIN),
    ("tram line", TransitKind.TRAM),
    ("bus line", TransitKind.BUS),
)


# 同时包含多种车道时按此顺序选取主类型。
_NETWORK_FLAGS = (
    ("metro", NetworkKind.METRO), ("monorail", NetworkKind.MONORAIL),
    ("cablecar", NetworkKind.CABLECAR), ("tram", NetworkKind.TRAM),
    ("rail", NetworkKind.RAIL), ("beautification", NetworkKind.BEAUTIFICATION),
    ("road", NetworkKind.ROAD), ("highway", NetworkKind.ROAD),
)


_BUILDING_ROLE_TERMS = (
    (BuildingRole.AIRPORT, ("airport", "airplane", "blimp")),
    (BuildingRole.TRANSIT_STATION, ("publictransport", "station", "metro", "train", "tram", "monorail")),
    (BuildingRole.EDUCATION, ("school", "university", "education")),
    (BuildingRole.HEALTHCARE, ("hospital", "healthcare", "clinic")),
    (BuildingRole.EMERGENCY, ("police", "fire", "emergency")),
    (BuildingRole.PARK_SERVICE, ("park", "zoo", "amusement")),
    (BuildingRole.RESIDENTIAL, ("residential", "house", "apartment")),
    (BuildingRole.COMMERCIAL, ("commercial", "shop")),
    (BuildingRole.INDUSTRIAL, ("industrial", "industry", "factory")),
    (BuildingRole.OFFICE, ("office",)),
    (BuildingRole.INFRASTRUCTURE, ("power", "water", "sewage", "sewer", "garbage", "transport")),
    (BuildingRole.LEISURE, ("leisure", "stadium", "park")),
)


_ZONE_TERMS = (
    (ZoneKind.FARMING, ("farm",)),
    (ZoneKind.FORESTRY, ("forest",)),
    (ZoneKind.ORE, ("ore",)),
    (ZoneKind.OIL, ("oil",)),
    (ZoneKind.HIGH_DENSITY, ("high",)),
    (ZoneKind.RESIDENTIAL, ("residential",)),
    (ZoneKind.COMMERCIAL, ("commercial",)),
    (ZoneKind.INDUSTRIAL, ("industrial",)),
    (ZoneKind.OFFICE, ("office",)),
    (ZoneKind.CAMPUS, ("campus", "university", "tradeschool", "liberalarts")),
    (ZoneKind.AIRPORT, ("airport",)),
    (ZoneKind.INDUSTRY, ("industry",)),
    (ZoneKind.ZOO, ("zoo",)),
    (ZoneKind.AMUSEMENT, ("amusement",)),
    (ZoneKind.NATURE_RESERVE, ("nature", "reserve")),
    (ZoneKind.PARK, ("park", "generic")),
)


@dataclass(frozen=True)
class AdapterCapabilities:
    source_version: str = "4.1"
    bidirectional: bool = False
    platforms: bool = False
    unknown_types: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _compact(value: str) -> str:
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def _display_name(value: str) -> DisplayName:
    text = (value or "").strip()
    return DisplayName(text, "game" if text else "empty")


def _stop_kind(raw: str, fallback: TransitKind | None = None) -> StopKind:
    service = _compact(raw)
    if service.startswith("publictransport"):
        kind = normalize_stop_kind(service.removeprefix("publictransport"))
        if kind is not StopKind.OTHER:
            return kind
    return normalize_stop_kind(fallback)


def _network_kind(segment, segment_type) -> tuple[NetworkKind, TransitKind | None]:
    name = (segment.name or "").casefold()
    for keyword, transit_kind in _LINE_KEYWORDS:
        if keyword in name:
            return NetworkKind.STOP_LINE, transit_kind
    if segment_type is not None:
        for flag, kind in _NETWORK_FLAGS:
            if getattr(segment_type, flag, False):
                return kind, None
    return NetworkKind.OTHER, None


def _building_role(service: str, sub_service: str, icls: str) -> BuildingRole:
    text = _compact(" ".join((service, sub_service, icls)))
    for role, terms in _BUILDING_ROLE_TERMS:
        if any(term in text for term in terms):
            return role
    return BuildingRole.OTHER


def _zone_kind(raw: str) -> ZoneKind:
    text = _compact(raw)
    if not text or text == "none":
        return ZoneKind.ORDINARY
    for kind, terms in _ZONE_TERMS:
        if any(term in text for term in terms):
            return kind
    return ZoneKind.OTHER
