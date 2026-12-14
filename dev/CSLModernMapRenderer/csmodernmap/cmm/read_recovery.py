"""文件读取时隔离坏记录；模型的内部构造仍保持严格。"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager

from .file_format import CITY_KINDS, DERIVED_KINDS
from .model import MapIssue, ObjectRef, Route, RouteLeg, _growth_field_error


COLLECTION_KINDS = {**CITY_KINDS, **DERIVED_KINDS}
_STRING_IDS = {"station", "poi", "facility_group"}
_OBJECT_FIELDS = {"network": ("lane_summary",),
                  "poi": ("primary_ref", "source"), "label": ("ref",)}
_CHILD_FIELDS = {"issue": "refs", "station": "facilities", "route": "legs"}


def _record_shape(kind, value):
    """只处理模型用键直接取值的嵌套对象，坐标由 Vec2 和 Vec3 读取。"""
    for key in _OBJECT_FIELDS.get(kind, ()):
        if key not in value or isinstance(value[key], dict):
            continue
        if value[key] is not None or key in {"primary_ref", "ref"} or (key == "source" and "primary_ref" not in value):
            raise ValueError(f"{key} must be an object")
    if kind == "label" and value.get("position") is not None and not isinstance(value["position"], (dict, str)):
        raise ValueError("label position must be an object or anchor kind")
    if kind == "water_body" and "depth_range" in value:
        depth = value["depth_range"]
        if not isinstance(depth, list) or len(depth) < 2:
            raise ValueError("depth_range must contain two values")
    key = _CHILD_FIELDS.get(kind)
    if key and value.get(key) is not None:
        if not isinstance(value[key], list) or any(not isinstance(child, dict) for child in value[key]):
            raise ValueError(f"{key} must be an array of objects")


def _recover_route(raw):
    """区间端点仍可定位时，保留站序，并在损坏的路径处断开。"""
    legs = []
    for leg in raw["legs"]:
        try:
            legs.append(RouteLeg.from_dict(leg))
        except (KeyError, ValueError, TypeError, OverflowError):
            legs.append(RouteLeg(leg.get("from_stop_index"), leg.get("to_stop_index"), []))
    return Route.from_dict({**raw, "legs": legs, "path_segment_ids": []})


class ReadRecovery:
    def __init__(self):
        self.issues = []
        self.removed = defaultdict(set)

    def skip(self, kind, object_id, location, reason, *, dependency=False):
        refs = []
        if object_id is not None:
            if kind in _STRING_IDS:
                self.removed[kind].add(str(object_id))
            # 非数值的损坏 ID 仍保留在位置说明中，不能伪造成可引用的对象。
            try:
                ref = ObjectRef(kind, object_id)
            except (ValueError, TypeError, OverflowError):
                pass
            else:
                refs.append(ref)
                if kind not in _STRING_IDS:
                    self.removed[kind].add(ref.id)
        self.issues.append(MapIssue("info", "READ_DEPENDENCY_SKIPPED" if dependency else "READ_RECORD_SKIPPED",
                                    f"{location} (id={object_id!r}): {reason}", refs))

    @contextmanager
    def record(self, kind, object_id, location):
        try:
            yield
        except (ValueError, TypeError, OverflowError) as error:
            self.skip(kind, object_id, location, str(error))

    def read(self, name, values, model):
        result = []
        kind = COLLECTION_KINDS[name]
        for index, raw in enumerate(values):
            location = f"{name}[{index}]"
            if not isinstance(raw, dict):
                self.skip(kind, None, location, "record must be an object")
                continue
            object_id = raw.get("id")
            try:
                _record_shape(kind, raw)
                reason = None
                try:
                    item = model.from_dict(raw)
                except (KeyError, ValueError, TypeError, OverflowError):
                    # 只在原记录读取失败时尝试恢复可选字段。
                    if kind == "route" and raw.get("legs"):
                        item = _recover_route(raw)
                        self.issues.append(MapIssue("info", "READ_RECORD_SKIPPED",
                            f"{location}: incomplete path omitted", [ObjectRef("route", item.id)]))
                    elif kind in {"network", "building"} and (reason := _growth_field_error(raw)):
                        item = model.from_dict({**raw, "build_index": None, "growth_initial": False})
                    else:
                        raise
                result.append(item)
                if kind == "network" and item.is_road and item.level is None:
                    self.issues.append(MapIssue("info", "MISSING_LEVEL",
                        f"{location} (id={item.id}): road level missing; classified for rendering only",
                        [ObjectRef(kind, item.id)]))
                if reason:
                    self.issues.append(MapIssue("info", "READ_GROWTH_UNKNOWN",
                        f"{location} (id={object_id!r}): {reason}; construction order unknown",
                        [ObjectRef(kind, item.id)]))
            except (ValueError, TypeError, OverflowError) as error:
                self.skip(kind, object_id, location, str(error))
        return result

    def finish(self, document):
        if not self.issues:
            return
        for name, kind in COLLECTION_KINDS.items():
            if name in {"issues", "forests"} or not self.removed.get(kind):
                continue
            # 坏记录与好记录同 ID 时，引用仍能解析到好记录。
            owner = document if name in CITY_KINDS else document.derived
            self.removed[kind].difference_update(
                str(item.id) if kind in _STRING_IDS else item.id for item in getattr(owner, name))
        if any(self.removed.values()):
            self._remove_dependencies(document)
        for name in document.metadata.counters.keys() & CITY_KINDS.keys():
            if name != "issues":
                document.metadata.counters[name] = len(getattr(document, name))
        for issue in self.issues:
            document._append_issue(issue)

    def _remove_dependencies(self, document):
        removed = self.removed
        derived = document.derived

        def lost(kind, key):
            return (str(key) if kind in _STRING_IDS else key) in removed[kind]

        def discard(items, kind, affected):
            while True:
                kept = []
                for item in items:
                    if affected(item):
                        self.skip(kind, item.id, kind, "required data was skipped", dependency=True)
                    else:
                        kept.append(item)
                # 这三类记录可能依赖同一集合中排在后面的记录。
                if len(kept) == len(items) or kind not in {"network", "facility_group", "poi"}:
                    return kept
                items = kept

        nodes, paths = removed["node"], removed["network"]
        stops, lines, buildings = removed["stop"], removed["line"], removed["building"]
        document.networks = discard(document.networks, "network", lambda item:
            item.start_id in nodes or item.end_id in nodes or not paths.isdisjoint(item.path_segment_ids))
        if document.metadata.origin.game == "cs2":
            # 二代站台以自身实体和坐标定位，道路锚点可缺省。
            for stop in document.stops:
                if stop.network_node_id in nodes:
                    stop.network_node_id = None
        else:
            document.stops = discard(document.stops, "stop", lambda item: item.network_node_id in nodes)
        document.routes = discard(document.routes, "route", lambda item:
            item.line_id in lines or not stops.isdisjoint(item.stop_ids))
        if paths:
            for route in document.routes:
                # 受损区间整段留空，不能把缺口两边拼在一起。站序和其他区间仍有效。
                broken = not paths.isdisjoint(route.path_segment_ids)
                for leg in route.legs or ():
                    if not paths.isdisjoint(leg.path_segment_ids):
                        leg.path_segment_ids.clear()
                        broken = True
                if broken:
                    route.path_segment_ids.clear()
                    self.issues.append(MapIssue("info", "READ_DEPENDENCY_SKIPPED",
                        f"route {route.id}: incomplete path omitted", [ObjectRef("route", route.id)]))
        derived.stations = discard(derived.stations, "station", lambda item:
            not stops.isdisjoint(item.member_stop_ids) or item.building_id in buildings
            or any(not buildings.isdisjoint(link.building_ids) for link in item.facilities))
        derived.facility_groups = discard(derived.facility_groups, "facility_group", lambda item:
            not buildings.isdisjoint(item.member_building_ids) or not buildings.isdisjoint(item.root_building_ids)
            or not removed["district"].isdisjoint(item.source_zone_ids)
            or item.parent_group_id in removed["facility_group"])
        derived.pois = discard(derived.pois, "poi", lambda item:
            lost(item.primary_ref.kind, item.primary_ref.id) or item.group_id in removed["facility_group"]
            or item.parent_poi_id in removed["poi"])
        derived.labels = discard(derived.labels, "label", lambda item: lost(item.ref_kind, item.ref_id))

        for item in document.districts:
            if item.owner_building_id in buildings:
                item.owner_building_id = None
        for item in document.buildings:
            if item.parent_id in buildings:
                item.parent_id = None
            if buildings:
                item.child_ids = [key for key in item.child_ids if key not in buildings]
            if str(item.station_id) in removed["station"]:
                item.station_id = None
            if item.area_id in removed["district"]:
                item.area_id = None
        if lines:
            for items in (document.stops, derived.stations, derived.pois):
                for item in items:
                    item.serving_line_ids = [key for key in item.serving_line_ids if key not in lines]
