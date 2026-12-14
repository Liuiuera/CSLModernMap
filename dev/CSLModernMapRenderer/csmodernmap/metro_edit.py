"""将旧版地铁编辑配置中的站点与环线设置应用于 RMP 草稿布局。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping


SCHEMA = "cslmodernmap.metro-edits"
VERSION = 1
STATION_TYPES = {"auto", "normal", "interchange", "terminal"}


def station_key(node_ids: Iterable[int]) -> str:
    """从源网络节点构造稳定的站点引用。"""
    values = sorted({int(value) for value in node_ids})
    if not values:
        raise ValueError("a station reference needs at least one source node")
    return "nodes:" + ",".join(str(value) for value in values)


def snap_cell(x: float, y: float) -> tuple[int, int]:
    """将指针位置吸附到最近的示意图网格。"""
    if not math.isfinite(float(x)) or not math.isfinite(float(y)):
        raise ValueError("grid coordinates must be finite")
    return int(round(float(x))), int(round(float(y)))


@dataclass
class EditIssue:
    code: str
    message: str
    severity: str = "warning"
    station_keys: tuple[str, ...] = ()
    line_ids: tuple[int, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "station_keys": list(self.station_keys),
            "line_ids": list(self.line_ids),
        }


@dataclass
class StationEdit:
    source_nodes: tuple[int, ...]
    cell: tuple[int, int] | None = None
    station_type: str = "auto"

    @property
    def key(self) -> str:
        return station_key(self.source_nodes)

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "source_nodes": list(self.source_nodes),
            "station_type": self.station_type,
        }
        if self.cell is not None:
            value["cell"] = list(self.cell)
        return value


@dataclass
class LineEdit:
    line_id: int
    loop: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {"line_id": self.line_id}
        if self.loop is not None:
            value["loop"] = self.loop
        return value


@dataclass
class CompiledEdits:
    station_cells: dict[Any, tuple[int, int]] = field(default_factory=dict)
    station_types: dict[Any, str] = field(default_factory=dict)
    line_loops: dict[int, bool] = field(default_factory=dict)
    issues: list[EditIssue] = field(default_factory=list)


@dataclass
class MetroEditDocument:
    """只保存手动地铁布局决定的版本化覆盖数据。"""

    stations: dict[str, StationEdit] = field(default_factory=dict)
    lines: dict[int, LineEdit] = field(default_factory=dict)
    source: str = ""
    identity_space: str = ""

    def move_station(self, source_nodes: Iterable[int], x: float, y: float) -> None:
        key = station_key(source_nodes)
        edit = self.stations.get(key) or StationEdit(
            tuple(sorted({int(value) for value in source_nodes})))
        edit.cell = snap_cell(x, y)
        self.stations[key] = edit

    def to_dict(self) -> dict[str, Any]:
        value = {
            "schema": SCHEMA,
            "version": VERSION,
            "source": self.source,
            "stations": [self.stations[key].to_dict()
                         for key in sorted(self.stations)],
            "lines": [self.lines[key].to_dict() for key in sorted(self.lines)],
        }
        if self.identity_space:
            value["identity_space"] = self.identity_space
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> "MetroEditDocument":
        value = value or {}
        if value and value.get("schema", SCHEMA) != SCHEMA:
            raise ValueError("not a CSLModernMap metro edit document")
        if int(value.get("version", VERSION)) != VERSION:
            raise ValueError(f"unsupported metro edit version: {value.get('version')}")
        identity_space = value.get("identity_space", "")
        if identity_space not in {"", "cs2-stop"}:
            raise ValueError(f"unsupported metro edit identity space: {identity_space!r}")
        result = cls(source=str(value.get("source", "") or ""), identity_space=identity_space)
        for raw in value.get("stations", ()):
            nodes = tuple(sorted({int(item) for item in raw.get("source_nodes", ())}))
            key = station_key(nodes)
            raw_cell = raw.get("cell")
            cell = snap_cell(*raw_cell) if raw_cell is not None else None
            kind = str(raw.get("station_type", "auto")).strip().lower()
            if kind not in STATION_TYPES:
                raise ValueError(f"unknown station type: {kind!r}")
            result.stations[key] = StationEdit(nodes, cell, kind)
        for raw in value.get("lines", ()):
            line_id = int(raw["line_id"])
            loop = raw.get("loop")
            if loop is not None and not isinstance(loop, bool):
                raise ValueError("line loop override must be true, false, or null")
            result.lines[line_id] = LineEdit(line_id, loop)
        return result

    def for_map(self, mapdata) -> "MetroEditDocument":
        """旧二代编辑只在同一源文件且节点唯一对应站台时于内存中转换。"""
        from .services.transit.native import cs2_document
        document = cs2_document(mapdata)
        if document is None or self.identity_space == "cs2-stop":
            return self
        if not (self.stations or self.lines):
            return replace(self, identity_space="cs2-stop")
        source = getattr(mapdata, "_source_path", None)
        if not self.source or not source or Path(self.source).resolve() != Path(source).resolve():
            raise ValueError("旧二代地铁编辑与源文件不匹配，请重新指定；原编辑已保留")
        candidates = {}
        for stop in document.stops:
            if stop.kind.value == "METRO":
                candidates.setdefault(stop.network_node_id, set()).add(stop.id)

        def convert_nodes(nodes):
            if any(len(candidates.get(node, ())) != 1 for node in nodes):
                raise ValueError("旧二代地铁编辑对应多个或缺失站台，请重新指定；原编辑已保留")
            return tuple(sorted({next(iter(candidates[node])) for node in nodes}))

        stations = [replace(edit, source_nodes=convert_nodes(edit.source_nodes))
                    for edit in self.stations.values()]
        return replace(self, identity_space="cs2-stop",
                       stations={edit.key: edit for edit in stations})

    def compile(self, merged_stations: Iterable[Any], transports: Iterable[Any]) -> CompiledEdits:
        """针对新加载的存档解析源引用；缺失或过期引用只报告问题，不阻止地图渲染。"""
        result = CompiledEdits()
        station_ids: dict[str, Any] = {}
        for station in merged_stations:
            keys = getattr(station, "member_stop_keys", None) or ()
            if keys:
                from .cmm import StopKey
                nodes = [StopKey.parse(str(key)).node_id for key in keys]
            else:
                nodes = [int(stop.node_id) for stop in getattr(station, "stops", ())]
            if nodes:
                station_ids[station_key(nodes)] = station.id
        line_ids = {int(line.id) for line in transports}
        for key, edit in self.stations.items():
            group_id = station_ids.get(key)
            if group_id is None:
                result.issues.append(EditIssue(
                    "station_missing", "编辑引用的站点已不在当前地图中",
                    station_keys=(key,)))
                continue
            if edit.cell is not None:
                # 自动合并未识别的换乘站可手动共址；保留全部锚点，路由器支持同格站点间零长度连接。
                result.station_cells[group_id] = edit.cell
            if edit.station_type != "auto":
                result.station_types[group_id] = edit.station_type
        for line_id, edit in self.lines.items():
            if line_id not in line_ids:
                result.issues.append(EditIssue(
                    "line_missing", "编辑引用的线路已不在当前地图中",
                    line_ids=(line_id,)))
            elif edit.loop is not None:
                result.line_loops[line_id] = edit.loop
        return result
