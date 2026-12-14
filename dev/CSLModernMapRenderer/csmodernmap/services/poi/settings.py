"""将界面快照转换为统一的 POI 合并配置。"""

from collections.abc import Mapping


def normalized_facility_hierarchy(cfg):
    """在设置入口统一旧的子图标缩放层级名称。"""
    raw = cfg.get("facility_hierarchy", {})
    hierarchy = dict(raw) if isinstance(raw, Mapping) else {}
    if "child_min_zoom" in hierarchy:
        hierarchy.setdefault("children_min_zoom", hierarchy.pop("child_min_zoom"))
    elif "facility_child_min_zoom" in cfg:
        hierarchy.setdefault("children_min_zoom", cfg["facility_child_min_zoom"])
    overrides = {}
    for key, state in (hierarchy.get("overrides", {}) or {}).items():
        state = dict(state)
        if "child_min_zoom" in state:
            state.setdefault("children_min_zoom", state.pop("child_min_zoom"))
        overrides[key] = state
    hierarchy["overrides"] = overrides
    return hierarchy
