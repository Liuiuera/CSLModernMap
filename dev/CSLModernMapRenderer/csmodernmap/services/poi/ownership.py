"""定义 POI 归属分组和图标可见性类别。"""

TRANSIT_POI_KINDS = frozenset({
    "airport", "train", "metro", "ship", "bus", "trolleybus", "tram",
    "monorail", "cable_car", "helicopter", "cargo_train", "cargo_harbor",
    "private_airport", "taxi", "tours",
})


POI_GROUPS = ("transit", "facility", "ordinary", "area")


def poi_group_for(poi) -> str:
    """返回候选对象的稳定语义分组；只有实际站点记录属于交通分组，设施归属由身份图确定。"""
    semantic_level = str(getattr(poi, "semantic_level", "")).upper()
    if semantic_level == "AREA":
        return "area"
    source = str(getattr(getattr(poi, "source", None), "kind", "")).casefold()
    if source == "stop":
        return "transit"
    if (semantic_level == "FACILITY"
            or str(getattr(poi, "group_id", "")).startswith("facility:")
            or str(getattr(poi, "parent_poi_id", "")).startswith("facility:")
            or source in {"building", "park"} and str(getattr(poi, "kind", "")).casefold() == "airport"):
        return "facility"
    return "ordinary"


def sublayer_for_group(group: str) -> str:
    return "transit" if group == "transit" else "building"


def sublayer_for(poi) -> str:
    """返回旧版双子图层主题控件使用的兼容归属。"""
    return sublayer_for_group(poi_visibility_group_for(poi))


def poi_visibility_group_for(poi, group=None) -> str:
    """按显示图标类别分类，独立于实体合并和归属分组。"""
    group = group or poi_group_for(poi)
    if group in {"area", "transit"}:
        return group
    return "transit" if str(getattr(poi, "kind", "")).casefold() in TRANSIT_POI_KINDS else group
