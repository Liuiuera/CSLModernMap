"""POI 视图配置、设施选择和映射编辑票据。"""
import copy
import hashlib
import logging
import math
import uuid

from ..i18n import tr
from ..poi_editor_bridge import PoiEditorBridge
from ..services.poi.direct_mapping import clear_cache
from ..poi_profiles import (
    PROFILE_SETTING_KEY, PoiProfileVersionError, canonical_profile_target,
    default_poi_profile, default_poi_profiles, default_poi_visibility,
    normalize_poi_profiles, normalize_poi_visibility_snapshot, overlay_profile,
    patch_poi_profile, policy_target, profile_side,
)


def mapping_saved(backend):
    """映射变化不影响原生几何、路况、城市增长和卫星文件。"""
    from ..services.poi.catalog import clear_catalog_cache
    from ..services.poi.mapping_registry import clear_cache as clear_mapping_cache

    clear_mapping_cache()
    clear_cache()
    clear_catalog_cache()
    if backend.session is not None:
        backend.session.service_cache.invalidate_except({
            "road_scene", "road_order", "traffic_snapshot", "city_growth",
            "satellite.export",
        })
    if backend.source_file and not backend._busy:
        backend.quick_preview()


class Profiles:
    def __init__(self):
        self.runtime = {"preview": {}, "png": {}}
        self.future = False
        self.recovered = {}

    def load(self, values):
        try:
            values = normalize_poi_profiles(values, recovered=self.recovered, runtime=self.runtime)
        except PoiProfileVersionError:
            # 未知版本的原始数据保留在设置中，编辑仅影响本次运行。
            self.future = True
            self.runtime = default_poi_profiles()
        try:
            visibility = normalize_poi_visibility_snapshot(values.get("poi_visibility", {}))
        except ValueError:
            self.recovered["poi_visibility"] = values["poi_visibility"]
            backup = values.get("poi_profiles_recovery")
            values["poi_profiles_recovery"] = {**(backup if isinstance(backup, dict) else {}), **self.recovered}
            visibility = default_poi_visibility()
        values["poi_visibility"] = visibility
        return values

    def warnings(self):
        messages = []
        if self.recovered:
            messages.append(tr("gui.poi.settings_recovered", fields=", ".join(sorted(self.recovered))))
        if self.future:
            messages.append(tr("gui.poi.settings_future"))
        return messages

    def get(self, target):
        return copy.deepcopy(self.runtime[profile_side(target)][canonical_profile_target(target)])

    def replace(self, values, target, profile):
        side, view = profile_side(target), canonical_profile_target(target)
        previous = self.runtime[side][view]
        current = copy.deepcopy(profile)
        self.runtime[side][view] = current
        if self.future:
            return False
        store = values[PROFILE_SETTING_KEY]
        old = store[side][view]
        saved = current if old is previous else overlay_profile(old, current)
        values[PROFILE_SETTING_KEY] = {**store, side: {**store[side], view: saved}}
        return True


def load_poi_settings(backend):
    backend._profiles = Profiles()
    backend._settings["values"] = backend._profiles.load(backend._settings["values"])
    for warning in backend._profiles.warnings():
        logging.getLogger(__name__).warning(warning)


def set_poi_profile(backend, target, profile):
    if backend._profiles.replace(backend._settings["values"], target, profile):
        backend._schedule_settings_save()
    return profile


def poi_visibility_snapshot(backend):
    return {key: groups.copy() for key, groups in backend._settings["values"]["poi_visibility"].items()}


def set_poi_visibility_snapshot(backend, raw):
    backend.commit_poi_visibility(normalize_poi_visibility_snapshot(raw))
    return backend.poi_visibility_snapshot()


def commit_poi_visibility(backend, snapshot):
    backend.layer_visibility["poi"] = any(snapshot["icons"].values())
    if backend._settings["values"]["poi_visibility"] != snapshot:
        backend._settings["values"]["poi_visibility"] = snapshot
        backend._schedule_settings_save()


def set_poi_category_enabled(backend, category, enabled):
    attr = {"building": "poi_building", "transit": "poi_transit"}.get(str(category))
    if attr is None:
        return False
    setattr(backend, attr, bool(enabled))
    backend._schedule_settings_save()
    return True


def set_decorative_poi_visibility(backend, enabled):
    if backend.show_decorative_pois != enabled:
        backend.show_decorative_pois = enabled
        backend._schedule_settings_save()


def poi_type_visible(backend, category):
    return str(category).strip() not in backend.poi_hidden_categories


def set_poi_type_visible(backend, category, enabled):
    category = str(category).strip()
    if not category:
        return False
    hidden = backend.poi_hidden_categories
    if enabled:
        hidden.discard(category)
    else:
        hidden.add(category)
    backend._schedule_settings_save()
    return True


def _merge_distance(value):
    if value is not None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None


def set_merge_options(backend, *, building=None, transit=None, building_distance=None, transit_distance=None):
    if building is not None:
        backend.building_merge_enabled = bool(building)
    if transit is not None:
        backend.transit_merge_enabled = bool(transit)
    if (distance := _merge_distance(building_distance)) is not None:
        backend.block_gap_m = distance
    if (distance := _merge_distance(transit_distance)) is not None:
        backend.hub_core_m = distance
    backend._schedule_settings_save()


def set_merge_override(backend, category, *, enabled=None, distance=None):
    current = backend.merge_overrides.setdefault(str(category), {
        "enabled": backend.merge_enabled, "distance": backend.merge_distance})
    if enabled is not None:
        current["enabled"] = bool(enabled)
    if (value := _merge_distance(distance)) is not None:
        current["distance"] = value
    backend._schedule_settings_save()


def facility_poi_catalog(backend):
    if backend.document is None:
        return []
    from ..services.poi import build_facility_groups
    catalog = (backend.session.facility_catalog() if backend.session is not None
               else build_facility_groups(backend.document))
    return facility_rows(catalog, backend.facility_poi_overrides)


def facility_rows(catalog, overrides):
    from ..cmm import SemanticLevel
    labels = {
        "airport": tr('ui.guir_backend.facility_poi_catalog.6a5347ac5f'),
        "campus": tr('ui.guir_backend.facility_poi_catalog.cf3e1046a3'),
        "university": tr('ui.guir_backend.facility_poi_catalog.4513bba543'),
        "park": tr('ui.guir_backend.facility_poi_catalog.e852dca995'),
        "zoo": tr('ui.guir_backend.facility_poi_catalog.0fd9e19000'),
        "amusement": tr('ui.guir_backend.facility_poi_catalog.82be57d9af'),
        "nature_reserve": tr('ui.guir_backend.facility_poi_catalog.b2c3ea6ae5'),
        "ship": tr('ui.guir_backend.facility_poi_catalog.a0cc394994'),
        "cargo_harbor": tr('ui.guir_backend.facility_poi_catalog.163ee5a292')
    }
    items = []
    for group in catalog.groups:
        if group.parent_group_id or group.semantic_level is SemanticLevel.COMPOSITE_BUILDING:
            continue
        if group.semantic_level is not SemanticLevel.FACILITY and not group.source_zone_ids:
            continue
        items.append({"id": group.id, "kind": group.kind, "name": group.name.text or group.kind,
                      "kindLabel": labels.get(group.kind, group.kind),
                      "enabled": overrides.get(group.id, {}).get("enabled", True)})
    return sorted(items, key=lambda item: (item["name"], item["id"]))


def current_visibility(backend):
    return backend.poi_visibility_snapshot() if backend.has_document else default_poi_visibility()


def _version(editor, *, contents=None):
    def version(path):
        if contents is None:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").digest()
        else:
            contents[path] = path.read_bytes()
            digest = hashlib.sha256(contents[path]).digest()
        return path, path.stat().st_mtime_ns, digest
    override = editor.override_path
    return version(editor.mapping_path), version(override) if override != editor.mapping_path and override.is_file() else None


class Poi:
    def __init__(self, backend, folder, epoch):
        self.backend = backend
        self.folder = folder
        self.epoch = epoch
        self.ticket = None

    def commands(self):
        return {
            "getPoiPolicy": self.policy,
            "setPoiPolicy": lambda p: self.policy(p, update=True),
            "setPoiVisibility": self.visibility,
            "setDecorativePoiVisibility": self.decorative,
            "getFacilityCatalog": lambda _: {"documentEpoch": self.epoch(),
                                              "facilities": self.backend.facility_poi_catalog()},
            "setFacilitySelection": self.select_facilities,
            "setMergeOverride": self.merge,
            "getPoiEditor": self.open_editor,
            "validatePoiMapping": self.validate,
            "savePoiMapping": self.save,
        }

    def merge_snapshot(self, fields, *, include_facilities=True):
        backend = self.backend
        result = {
            "global": bool(backend.merge_enabled), "building": bool(backend.building_merge_enabled),
            "transit": bool(backend.transit_merge_enabled), "facility": bool(backend.same_facility_merge),
            "facilityMinZoom": float(backend.facility_child_min_zoom), "poiDistance": fields["poi.distance"],
            "blockDistance": float(backend.block_gap_m), "hubDistance": float(backend.hub_core_m),
            "overrides": copy.deepcopy(backend.merge_overrides),
        }
        if include_facilities:
            result["facilityCategories"] = backend.facility_poi_catalog()
        return result

    def policy(self, params, update=False):
        target = policy_target(params["side"], params["view"])
        profile = self.backend.get_poi_profile(target)
        if update:
            self.backend.set_poi_profile(target, patch_poi_profile(profile, params["changes"]))
        return {"profile": profile, "defaults": default_poi_profile(target)}

    def visibility(self, params):
        visibility = self.backend.set_poi_visibility_snapshot(params.get("snapshot"))
        return {"poiVisibility": visibility, "layers": dict(self.backend.layer_visibility)}

    def decorative(self, params):
        enabled = params.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        self.backend.set_decorative_poi_visibility(enabled)
        return {"showDecorativePois": self.backend.show_decorative_pois}

    def select_facilities(self, params):
        ids = params.get("ids")
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise ValueError("facility ids must be an array of strings")
        catalog = self.backend.facility_poi_catalog()
        selected = set(ids)
        if selected.difference(str(item["id"]) for item in catalog):
            raise ValueError("unknown facility id")
        overrides = self.backend.facility_poi_overrides.copy()
        for item in catalog:
            key = str(item["id"])
            item["enabled"] = key in selected
            overrides[key] = {**overrides.get(key, {}), "enabled": item["enabled"]}
        self.backend.facility_poi_overrides = overrides
        return {"facilities": catalog}

    def merge(self, params):
        category = str(params["category"]).strip()
        if not category:
            raise ValueError("merge category is required")
        if params["useOverride"]:
            distance = float(params["distance"])
            if not math.isfinite(distance) or not 0 <= distance <= 500:
                raise ValueError("merge distance must be between 0 and 500")
            self.backend.set_merge_override(category, enabled=bool(params["enabled"]), distance=distance)
        else:
            self.backend.merge_overrides.pop(category, None)
            self.backend._schedule_settings_save()
        return {"overrides": copy.deepcopy(self.backend.merge_overrides)}

    def open_editor(self, params):
        editor = PoiEditorBridge(self.backend, self.folder)
        # 外部编辑器可保留时间戳。新票据必须与从磁盘重读的内容绑定。
        contents = {}
        version = _version(editor, contents=contents)
        data = editor.read(contents)
        token = uuid.uuid4().hex
        self.ticket = token, version, editor.entries
        return {**data, "token": token}

    def _editor(self, params):
        if self.ticket is None or params.get("token") != self.ticket[0]:
            raise RuntimeError(tr("ui.winui_engine.dispatch.b3dbf7b21a"))
        editor = PoiEditorBridge(self.backend, self.folder)
        if _version(editor) != self.ticket[1]:
            raise RuntimeError(tr("ui.winui_engine.dispatch.6f6dff2c57"))
        editor.entries = self.ticket[2]
        return editor

    def validate(self, params):
        return {"issues": self._editor(params).validate(params.get("changes"))}

    def save(self, params):
        count = self._editor(params).save(params.get("changes"))
        self.ticket = None
        return {"saved": count}
