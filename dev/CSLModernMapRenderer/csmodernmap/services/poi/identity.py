"""在邻近聚合前解析 POI 的实体归属。

保留来源引用用于诊断，不以图标资源相同作为实体相同的依据。"""
from copy import copy

from .merge import strong_name_key, _pick_representative


def _compatible(a, b):
    left, right = strong_name_key(a), strong_name_key(b)
    return a.kind == b.kind and (not left or not right or left == right)


def _combine(primary, members):
    if len(members) == 1:
        return primary
    result = copy(primary)
    result.name = _pick_representative(members).name
    result.derived_from = sorted({ref for item in members for ref in item.derived_from})
    result.dedupe_group = "identity"
    return result


def resolve_identities(buildings, parent_ids):
    """按结构解析建筑身份，站点独立参与后续聚合。"""
    pois = {item.source.id: item for item in buildings}
    groups = {}
    for child_id, poi in pois.items():
        root = child_id
        trail = [root]
        while root in parent_ids:
            parent = parent_ids.get(root)
            if parent not in pois or not _compatible(poi, pois[parent]):
                break
            if parent in trail:
                root = min(trail[trail.index(parent):])
                break
            trail.append(parent)
            root = parent
        groups.setdefault(root, []).append(poi)
    return [_combine(pois[root], members) for root, members in sorted(groups.items())]
