"""Addresses & Names 的分段路名。查看时覆盖路名，归档时保留原路网。"""
from dataclasses import dataclass

MEMBER = "an-road-names.json"


@dataclass
class AnRoadNames:
    roads: list[dict]
    original: dict[int, tuple[str, str]]

    @classmethod
    def apply(cls, document, data):
        if document.metadata.origin.game.lower() != "cs2" or document.schema_version != "cmm1.2":
            raise ValueError(f"{MEMBER} requires a CS2 CMM 1.2 archive")
        if (not isinstance(data, dict) or type(data.get("version")) is not int
                or data["version"] != 1 or not isinstance(data.get("roads"), list) or not data["roads"]):
            raise ValueError(f"Invalid {MEMBER} version or roads")
        overrides = {}
        for road in data["roads"]:
            if (not isinstance(road, dict) or road.get("source") not in ("custom", "game")
                    or not isinstance(road.get("name"), str) or not road["name"].strip()
                    or not isinstance(road.get("segments"), list) or not road["segments"]):
                raise ValueError(f"Invalid road in {MEMBER}")
            names = (road["name"], "") if road["source"] == "custom" else ("", road["name"])
            for key in road["segments"]:
                if type(key) is not int or key in overrides:
                    raise ValueError(f"Invalid or duplicate segment in {MEMBER}")
                overrides[key] = names
        original = {}
        for segment in document.networks:
            if segment.id not in overrides:
                continue
            if segment.kind != "ROAD" or segment.id in original:
                raise ValueError(f"Invalid road segment {segment.id} in {MEMBER}")
            original[segment.id] = segment.display_name, segment.game_name
            segment.display_name, segment.game_name = overrides[segment.id]
        if len(original) != len(overrides):
            raise ValueError(f"Missing road segment in {MEMBER}")
        return cls(data["roads"], original)

    def restore(self, raw):
        raw["an_road_names"] = MEMBER
        for segment in raw["networks"]:
            names = self.original.get(segment["id"])
            if names is not None:
                segment["display_name"], segment["game_name"] = names
