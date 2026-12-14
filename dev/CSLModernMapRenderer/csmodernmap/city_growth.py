"""Surviving-object chronology shared by the map preview and PNG renderer."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field

from .cmm.model import NetworkKind

GROWTH_LAYERS = {"terrain", "water", "road", "building", "railway", "label", "poi", "watermark"}
GROWTH_GIF_SIZES = (512, 1024, 2048)
GROWTH_GIF_DEFAULT_SIZE = 1024
DEFAULT_PLAYBACK = (0, 100, 3000)
DURATION_MIN, DURATION_MAX, DURATION_STEP = 500, 60000, 100


class GrowthParameterError(ValueError):
    """城市发展阶段或播放参数无效。"""


def stage_visibility(layers, stage):
    if stage == 100:
        return layers
    return {key: value and key in GROWTH_LAYERS for key, value in layers.items()}


def validate_stage(value):
    if type(value) is not int or not 0 <= value <= 100:
        raise GrowthParameterError("City growth stage must be an integer between 0 and 100")
    return value


def validate_playback(value):
    if value is None:
        return DEFAULT_PLAYBACK
    if not isinstance(value, dict):
        raise GrowthParameterError("City growth playback must be an object")
    start = validate_stage(value.get("start"))
    end = validate_stage(value.get("end"))
    if start >= end:
        raise GrowthParameterError("City growth start must be before end")
    duration = value.get("durationMs")
    if type(duration) is not int or not DURATION_MIN <= duration <= DURATION_MAX or duration % DURATION_STEP:
        raise GrowthParameterError("City growth duration must be 0.5 to 60 seconds in 0.1 second steps")
    return start, end, duration


def _sequence(item):
    if item.growth_initial:
        return 0
    return item.build_index or None


@dataclass(frozen=True)
class GrowthIndex:
    buildings: dict[int, int]
    segments: dict[int, int]
    road_nodes: dict[int, int] = field(default_factory=dict)

    @property
    def available(self):
        return bool(self.buildings or self.segments)

    @classmethod
    def for_session(cls, session):
        return session.service_cache.get_or_compute("city_growth", {}, lambda: cls.build(session.document))

    @classmethod
    def build(cls, document):
        if document.metadata.origin.game.lower() not in {"cs1", "cs2"}:
            return cls({}, {})
        parents = {b.id: b.parent_id for b in document.buildings}
        roots = {}
        families = defaultdict(list)
        for b in document.buildings:
            current = b.id
            path = set()
            while current not in roots and parents.get(current) in parents and current not in path:
                path.add(current)
                current = parents[current]
            root = None if current in path else roots.get(current, current)
            roots.update(dict.fromkeys(path, root))
            if root is not None:
                families[root].append(b)
        buildings, segments, ordered = {}, {}, []
        for family in families.values():
            if any(item.build_index is None and not item.growth_initial for item in family):
                continue
            if any(item.growth_initial for item in family):
                value = 0
            else:
                value = min(item.build_index for item in family)
                if value == 0:
                    continue
            buildings.update((item.id, value) for item in family)
            if value:
                ordered.append(value)
        for item in document.networks:
            if item.kind != NetworkKind.ROAD and not item.is_track:
                continue
            value = _sequence(item)
            if value is not None:
                segments[item.id] = value
                if value:
                    ordered.append(value)
        # Rank families and segments together; equal construction indices enter the same frame.
        ordered.sort()
        thresholds = [ordered[(len(ordered) * p + 99) // 100 - 1] for p in range(1, 101)] if ordered else []
        for table in (buildings, segments):
            for key, value in table.items():
                table[key] = 1 + bisect_left(thresholds, value) if value else 0
        road_nodes = {}
        for road in document.networks:
            if not road.is_road:
                continue
            for node in (road.start_id, road.end_id):
                road_nodes[node] = max(road_nodes.get(node, 0), segments.get(road.id, 100))
        return cls(buildings, segments, road_nodes)

    def poi_stage(self, kind, source_id):
        if kind == "building":
            return self.buildings.get(source_id, 100)
        if kind == "segment":
            return self.segments.get(source_id, 100)
        if kind in {"traffic_light", "highway_gate"}:
            return self.road_nodes.get(source_id, 100)
        return 100

    def street_chains(self, session):
        from .labeling.road_paths import street_chains
        return session.service_cache.get_or_compute("growth_streets", {}, lambda: street_chains(
            session._legacy_view(), road_ids={s.id for s in session.document.networks if s.is_road},
            stages=self.segments))
