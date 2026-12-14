"""写出 Rail Map Generator 单线路工程。

字段结构参考 Rail Map Generator 6.0.4 的常量和默认参数，不捆绑其源代码。"""
from __future__ import annotations

import json
from collections import defaultdict, deque
from concurrent.futures import CancelledError
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from .model import ExternalExportRequest, ExternalExportResult, ExportSnapshot, safe_name, unique_directory

RMG_TARGET_VERSION = "6.0.4"
RAIL_KINDS = {"METRO", "TRAIN", "MONORAIL"}


def _color(line) -> str:
    color = getattr(line, "user_color", None)
    if color and len(color) >= 3:
        return "#%02X%02X%02X" % tuple(max(0, min(255, int(v))) for v in color[:3])
    return "#E2231A"


def _station_info(name: str, number: int = 0) -> dict:
    return {
        "localisedName": {"zh": name, "en": name},
        "num": f"{number:02d}", "services": ["local"],
        "parents": [], "children": [],
        "transfer": {"groups": [{}], "tick_direc": "r", "paid_area": True},
        "loop_pivot": False, "one_line": True,
        "int_padding": 355, "character_spacing": 75,
    }


def _oriented_route(topology):
    sequence = topology.simple_sequence
    if sequence is not None:
        if len(sequence) < 2:
            raise ValueError("线路无有效站点或存在不支持的复杂分支")
        # RMG 用 loop_pivot 表示闭环，末站仍接 lineend。
        loop = topology.kind == "cycle"
        if loop:
            sequence = sequence[:-1]
        return sequence, zip(sequence, sequence[1:]), sequence[0], loop

    graph = defaultdict(set)
    for left, right in topology.edges:
        graph[left].add(right)
        graph[right].add(left)
    if any(len(neighbors) > 3 for neighbors in graph.values()):
        raise ValueError("线路无有效站点或存在不支持的复杂分支")
    if len(topology.edges) != len(graph) - 1:
        raise ValueError("无法确定线路拓扑")
    endpoints = [key for key, neighbors in graph.items() if len(neighbors) == 1]
    if not endpoints:
        raise ValueError("无法确定线路端点")
    first = topology.sequence[0]
    root = first if first in endpoints else min(endpoints)
    result: list[tuple[str, str]] = []
    seen = {root}
    queue = deque([root])
    while queue:
        parent = queue.popleft()
        children = sorted(graph[parent] - seen)
        if len(children) > 2:
            raise ValueError("不支持的复杂分支")
        for child in children:
            seen.add(child)
            result.append((parent, child))
            queue.append(child)
    if len(seen) != len(graph):
        raise ValueError("线路拓扑不连通")
    return graph, result, root, False


def _indexes(snapshot):
    return ({str(station.id): station for station in snapshot.stations},
            {line.id: line for line in snapshot.document.transit_lines})


def build_rmg_param(snapshot: ExportSnapshot, line, *, indexes=None) -> dict:
    """把线路和站点转换为 RMG 工程参数。"""
    ids, edges, root, loop = _oriented_route(snapshot.transit.physical_topologies[line.id])
    station_by_id, lines_by_id = indexes or _indexes(snapshot)
    stations = {}
    for index, station_id in enumerate(sorted(ids), 1):
        source = station_by_id[station_id]
        info = _station_info(source.name.text or f"Station {index}", index)
        other_lines = [lines_by_id[value] for value in source.serving_line_ids
                       if value != line.id and value in lines_by_id]
        if other_lines:
            info["transfer"]["groups"] = [{"lines": [
                {"theme": ["other", "other", _color(other), "#FFFFFF"],
                 "name": [other.name or str(other.id), other.name or str(other.id)]}
                for other in other_lines]}]
        stations[station_id] = info
    for parent, child in edges:
        stations[parent]["children"].append(child)
        stations[child]["parents"].append(parent)
    if loop:
        stations[root]["loop_pivot"] = True
    start = _station_info("LEFT END")
    end = _station_info("RIGHT END")
    start["children"] = [root]
    stations[root]["parents"].insert(0, "linestart")
    leaves = sorted(station_id for station_id, value in stations.items()
                    if not value["children"])
    if len(leaves) > 2:
        raise ValueError("超过两个支线终点，无法可靠映射到 RMG 拓扑")
    for leaf in leaves:
        stations[leaf]["children"].append("lineend")
    end["parents"] = leaves
    stations = {"linestart": start, **stations, "lineend": end}
    for info in stations.values():
        if len(info["children"]) == 2:
            info["branch"] = {"right": ["through", info["children"][1]]}
        if len(info["parents"]) == 2:
            info.setdefault("branch", {})["left"] = ["through", info["parents"][1]]
    name = line.name or f"Line {line.id}"
    return {
        "svgWidth": {key: 1200 for key in
                     ("destination", "runin", "railmap", "indoor", "platform")},
        "svg_height": 300, "style": "shmetro" if loop else "mtr", "y_pc": 50, "padding": 10,
        "branchSpacingPct": 33, "direction": "l", "platform_num": "1",
        "theme": ["other", "other", _color(line), "#FFFFFF"],
        "line_name": [name, name], "current_stn_idx": root,
        "stn_list": stations,
        "namePosMTR": {"isStagger": True, "isFlip": True},
        "customiseMTRDest": {"isLegacy": False, "terminal": False},
        "line_num": str(line.id), "spanLineNum": True,
        "psd_num": "1", "psdLabel": "platform", "coachNum": "1",
        "info_panel_type": "sh" if loop else "gz1", "direction_gz_x": 40,
        "direction_gz_y": 70, "coline": {}, "loop": loop,
        "loop_info": {"bank": True, "left_and_right_factor": 1,
                      "bottom_factor": 1},
        "version": RMG_TARGET_VERSION,
    }


def prepare_rmg(snapshot: ExportSnapshot, request: ExternalExportRequest, *, check_cancel=None):
    """预检和写入共用线路拓扑、文件名和跳过原因。"""
    warnings: list[str] = []
    projects = []
    allowed = set(request.line_ids) if request.line_ids is not None else None
    indexes = _indexes(snapshot)
    _, lines_by_id = indexes
    for line_id in sorted(lines_by_id):
        if check_cancel and check_cancel():
            raise CancelledError()
        line = lines_by_id[line_id]
        if line.kind.value not in RAIL_KINDS or (allowed is not None and line.id not in allowed):
            continue
        try:
            param = build_rmg_param(snapshot, line, indexes=indexes)
        except ValueError as exc:
            warnings.append(f"{line.name or line.id}: {exc}")
            continue
        filename = f"{safe_name(line.name or str(line.id))}-{line.id}.rmg.json"
        projects.append(({"line_id": line.id, "name": line.name, "file": filename}, param))
    return projects, warnings


def export_rmg(snapshot: ExportSnapshot, request: ExternalExportRequest, *, check_cancel=None,
               prepared=None) -> ExternalExportResult:
    projects, warnings = prepared if prepared is not None else prepare_rmg(snapshot, request, check_cancel=check_cancel)
    directory = unique_directory(request.output_root, snapshot.city_name + "-RailMapGen")
    files: list[Path] = []
    records: list[dict] = []
    skipped = len(warnings)
    for record, param in projects:
        if check_cancel and check_cancel():
            raise CancelledError()
        path = directory / record["file"]
        path.write_text(json.dumps(param, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        files.append(path)
        records.append(record)
    if not records:
        warnings = [*warnings, "没有可导出的轨道线路；查看 manifest.json 中的逐线原因"]
    manifest = {
        "schema_version": "cmm-external-v1", "generator": "CSLModernMap",
        "generator_version": __version__, "source_game": snapshot.source_game,
        "city_name": snapshot.city_name,
        "cmm_schema_version": snapshot.document.schema_version,
        "rmg_target_version": RMG_TARGET_VERSION,
        "export_time": datetime.now(timezone.utc).isoformat(),
        "lines": records, "warnings": warnings,
    }
    manifest_path = directory / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    files.append(manifest_path)
    return ExternalExportResult(directory, tuple(files), tuple(warnings), skipped)
