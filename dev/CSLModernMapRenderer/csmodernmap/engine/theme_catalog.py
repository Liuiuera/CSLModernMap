"""主题选择、个人副本、来源记录和预设更新。"""
from copy import deepcopy
import hashlib
import logging

from .. import i18n, pixel_sizes, theme_library, theme_preset_update, theme_thumbnail
from ..i18n import tr
from . import theme_pairing
from ..style import Style, canonical_theme_id, strip_retired_region_palette_fields


# 只存翻译键，显示时翻译；地铁图主题不参与选择。
THEME_CHOICES = tuple(("gui.theme.choice." + key, key) for key in (
    "modern", "modern_dark", "urban_white", "urban_white_dark", "bright", "bright_dark",
    "warm_natural", "warm_natural_dark", "satellite", "dark", "vintage", "vintage_dark",
))
DARK_BASES = {key: key.removesuffix("_dark") for _, key in THEME_CHOICES if key.endswith("_dark")}
BUILTIN_PAIRS = {light: dark for dark, light in DARK_BASES.items()}

# 旧配置可能保存任一语言的显示名，读取时不能依赖当前界面语言。
_LEGACY_THEME_NAMES = {
    "Apple Maps": "modern",
    "高德地图": "bright", "Amap": "bright",
    "Google": "warm_natural",
    "深色地图": "dark", "Dark": "dark",
    "纸质地图": "vintage", "Paper": "vintage",
    "轻简现代": "modern", "明亮地图": "bright", "暖色自然": "warm_natural",
    "暗黑风格": "dark", "复古风格": "vintage",
    "Minimal Modern": "modern", "Bright Map": "bright",
    "Warm Natural": "warm_natural", "Dark Style": "dark",
    "Vintage Style": "vintage",
    # 早期 stem
    "modern": "modern", "paper": "vintage",
    "Satellite Warm": "satellite",
    "卫星暖色": "satellite",
    "衛星暖色": "satellite",
    "Satellit warm": "satellite",
    "Satélite cálido": "satellite",
    "Satellite chaud": "satellite",
    "Satellite caldo": "satellite",
    "衛星・暖色": "satellite",
    "따뜻한 위성 지도": "satellite",
    "Satelitarny ciepły": "satellite",
    "Satélite quente": "satellite",
    "Спутник, тёплый": "satellite",
}

PRESET_LABELS = {stem: key for key, stem in THEME_CHOICES}
_SOURCE_FIELDS = ("legacyBase", "sourceFile", "sourceSetting", "presetUpdateRevision",
                  "presetUpdateDecision", "presetUpdateVersion", "presetUpdateFromVersion")


def _theme_stem_for(value: str) -> str | None:
    """兼容旧设置中的翻译键、显示名和旧版主题标识。"""
    value = canonical_theme_id(value)
    prefix = "gui.theme.choice."
    if value.startswith(prefix):
        value = prefix + canonical_theme_id(value.removeprefix(prefix))
    for key, stem in THEME_CHOICES:
        if value in (key, stem):
            return stem
    if value in _LEGACY_THEME_NAMES:
        return _LEGACY_THEME_NAMES[value]
    for key, stem in THEME_CHOICES:
        if any(value == i18n.tr_for(language, key) for language in i18n.AVAILABLE_LANGS):
            return stem
    return None


def theme_choice(backend, key):
    if key in PRESET_LABELS:
        name = tr(PRESET_LABELS[key])
        return {"id": key, "name": name, "builtin": True, "preview": key,
                "group": "dark" if key == "dark" or key in DARK_BASES else "light",
                "galleryName": tr(PRESET_LABELS[DARK_BASES[key]]) if key in DARK_BASES else name}
    record = backend.user_themes[key]
    return {"id": key, "name": record["name"], "builtin": False, "group": "personal",
            "galleryName": record["name"],
            "preview": theme_thumbnail.preview_url(backend._settings_dir, key, record.get("data", {}))}


def theme_choices(backend):
    personal = [theme_choice(backend, key) for key, record in backend.user_themes.items()
                if not backend._theme_migration_aborted or pixel_sizes.is_pixel_theme(record.get("data", {}))]
    return personal + [theme_choice(backend, key) for key in PRESET_LABELS]


def theme_display(backend):
    stem = backend.theme_stem
    if stem in backend.user_themes:
        return backend.user_themes[stem]["name"]
    return tr(PRESET_LABELS[stem]) if stem in PRESET_LABELS else stem


def set_theme(backend, value: str, persist: bool = True) -> bool:
    value = (value or "").strip()
    stem = value if value in backend.user_themes else _theme_stem_for(value)
    if stem is None:
        return False
    try:
        data = backend.theme_data(stem)
        if stem in backend.user_themes:
            pixel_sizes.validate(data)
    except (ValueError, TypeError, KeyError) as error:
        if persist:
            raise theme_library.ThemeReadError(str(error)) from error
        backend.theme_load_error = str(error)
    else:
        backend.theme_load_error = ""
    changed = backend.theme_stem != stem
    backend.theme_stem = stem
    if persist and changed:
        backend._schedule_settings_save()
    elif not persist and stem != backend._setting("style_var", "modern"):
        # 延迟选择仍应在退出时保存，包括旧主题迁移后的主动切换。
        backend._pending_save.dirty = True
    return True


def theme_defaults(backend, identity, load_style):
    identity = identity or backend.theme_stem
    return theme_library.defaults(identity, backend.user_themes.get(identity), load_style)


def theme_preset_origin(backend, identity):
    record = backend.user_themes.get(identity, {})
    for key in ("legacyBase", "base"):
        source = record.get(key)
        if isinstance(source, str):
            origin = canonical_theme_id(source)
            if origin in PRESET_LABELS:
                return origin
    return None


def theme_reset_defaults(backend, identity=None):
    identity = identity or backend.theme_stem
    record = backend.user_themes.get(identity)
    if record:
        if "resetDefaults" in record:
            return deepcopy(record["resetDefaults"])
        identity = theme_preset_origin(backend, identity) or identity
    return backend.theme_defaults(identity)


def theme_data(backend, identity):
    record = backend.user_themes.get(identity)
    if record is None:
        if identity not in PRESET_LABELS:
            raise ValueError(f"Unknown theme: {identity}")
        return backend.theme_defaults(identity)
    if "data" not in record and record["base"] is None:
        return backend.theme_defaults(identity)
    base = backend.theme_defaults(identity) if record["base"] else None
    return Style(theme_library.resolve(record, base)).data


def current_style_data(backend):
    identity = backend.theme_stem
    if backend.theme_load_error and identity in backend.user_themes:
        return backend.theme_defaults("modern")
    if identity in backend.style_overrides:
        data = deepcopy(backend.style_overrides[identity])
        return Style(strip_retired_region_palette_fields(data)).data
    try:
        return backend.theme_data(identity)
    except (ValueError, TypeError, KeyError) as error:
        backend.theme_load_error = str(error)
        return backend.theme_defaults("modern")


def imported_theme(backend, origin, digest):
    source = backend._theme_file_imports.get(origin, {})
    identity = source.get("theme")
    return identity if source.get("sha256") == digest and identity in backend.user_themes else None


def suggest_theme_name(backend, value):
    names = [record["name"] for record in backend.user_themes.values()]
    names.extend(tr(key) for key, _ in THEME_CHOICES)
    return theme_library.unique_name(value, names)


def personal_name(backend, name):
    return backend.suggest_theme_name(name + " · " + tr("gui.theme.personal"))


def validate_personal_name(backend, name, identity):
    others = (record["name"] for key, record in backend.user_themes.items() if key != identity)
    return theme_library.validate_name(name, others)


def personal_record(backend, name, data, base_id):
    record = theme_library.make_record(name, data)
    record["data"]["name"] = name
    if base_id:
        if backend._preset_updates is None:
            backend._preset_updates = theme_preset_update.release_manifest()
        manifest = backend._preset_updates
        record.update(legacyBase=base_id, presetUpdateRevision=manifest["revision"],
                      presetUpdateVersion=manifest["toVersion"])
    return record


def style_data_mut(backend):
    """迁移旧地形设置时，先为预设建立独立的个人副本。"""
    if backend.theme_stem not in backend.user_themes:
        data = backend.current_style_data()
        name = personal_name(backend, backend.theme_display())
        record = backend._personal_record(name, data, backend.theme_stem)
        backend.theme_stem = theme_library.new_id()
        backend.user_themes = {**backend.user_themes, backend.theme_stem: record}
        data["name"] = name
        backend.style_overrides[backend.theme_stem] = data
    elif backend.theme_stem not in backend.style_overrides:
        backend.style_overrides[backend.theme_stem] = backend.theme_data(backend.theme_stem)
    backend._style_dirty.add(backend.theme_stem)
    return strip_retired_region_palette_fields(backend.style_overrides[backend.theme_stem])


def saved_theme_records(backend):
    records = backend.user_themes.copy()
    for identity in backend._style_dirty:
        records[identity] = dict(records[identity], base=None, data=deepcopy(backend.style_overrides[identity]))
    return records


def _check_personal_theme(backend, identity, *, creating=False):
    if backend._theme_migration_aborted:
        raise ValueError(backend.theme_load_error or "\n".join(backend.theme_migration_issues))
    if not creating and identity not in backend.user_themes:
        raise ValueError(f"Unknown personal theme: {identity}")


def save_theme_library(backend, values, identity):
    # 保存成功后才切换当前主题和来源索引。
    if not backend._write_settings(values):
        raise OSError(tr("gui.error.theme_save_failed", error=tr("gui.theme.error.write")))
    backend._pending_save.committed()
    backend._settings["values"] = values
    backend.user_themes = values["user_themes"]
    backend._theme_file_imports = values["theme_file_imports"]
    backend.theme_stem = values["style_var"]
    backend.style_overrides.pop(identity, None)
    backend._style_dirty.clear()


def save_personal_theme(backend, data, *, identity, base_id, name, source=None, replay=None):
    _check_personal_theme(backend, identity, creating=identity is None)
    existing = backend.user_themes.get(identity)
    name = validate_personal_name(backend, name, identity)
    if base_id is not None and base_id not in PRESET_LABELS:
        raise ValueError(f"Unknown base theme: {base_id}")
    record = backend._personal_record(name, data, None if existing else base_id)
    if existing:
        record.update({key: existing[key] for key in _SOURCE_FIELDS if key in existing})
        if source is None and theme_preset_origin(backend, identity) is None:
            record["resetDefaults"] = existing.get("resetDefaults") or backend.theme_data(identity)
    identity = identity or theme_library.new_id()
    values = backend._collect_settings_values()
    if source is not None:
        path, digest = source
        record["sourceFile"] = path
        values["theme_file_imports"][path] = {"theme": identity, "sha256": digest}
    values["user_themes"][identity] = record
    if replay is not None:
        theme_pairing.replay_edit(values, identity, replay)
    elif source is None:
        theme_pairing.sync_edit(backend, values, identity, base_id, existing is None)
    values["style_var"] = identity
    backend._save_theme_library(values, identity)
    return identity


def delete_personal_theme(backend, identity):
    _check_personal_theme(backend, identity)
    values = backend._collect_settings_values()
    values["user_themes"].pop(identity)
    theme_pairing.unlink(values, identity)
    values["style_var"] = theme_preset_origin(backend, identity) or "modern"
    values["theme_file_imports"] = {key: item for key, item in values["theme_file_imports"].items()
                                    if item.get("theme") != identity}
    backend._save_theme_library(values, identity)


def commit_current_theme(backend, data, name=None, *, replay=None):
    current = backend.current_style_data()
    if name is None:
        name = data["name"]
    if name == current.get("name") and data == current:
        return False
    identity = backend.theme_stem if backend.theme_stem in backend.user_themes else None
    if identity is None and name in (current.get("name"), backend.theme_display()):
        name = personal_name(backend, name)
    backend.save_personal_theme(data, identity=identity, base_id=None if identity else backend.theme_stem,
                                name=name, replay=replay)
    return True


def theme_migration_issue(backend, path, error):
    message = f"{path}: {error}"
    backend.theme_migration_issues.append(message)
    logging.getLogger(__name__).warning("Theme migration skipped: %s", message)


def backup_theme(backend, name, raw, write_atomic):
    path = backend._settings_dir / "theme-backups" / name
    if not path.exists():
        write_atomic(path, raw)
    elif path.read_bytes() != raw:
        raise OSError(f"Theme backup has different contents: {path}")


def pending_preset_update(backend, identity=None, *, include_handled=False, data=None):
    if backend._theme_migration_aborted:
        return None
    return theme_preset_update.preview(backend, identity, include_handled=include_handled, data=data)


def acknowledge_theme_update(backend, apply, identity, revision, source_digest, write_settings):
    data = backend.current_style_data() if identity == backend.theme_stem else backend.theme_data(identity)
    notice = backend.pending_preset_update(identity, include_handled=True, data=data)
    if not notice or notice["revision"] != revision:
        raise ValueError("Preset update is no longer available")
    if notice["sourceDigest"] != source_digest:
        raise ValueError("Theme changed after the preset update preview")
    values = backend._collect_settings_values()
    records = values["user_themes"]
    record = records[identity] = records[identity].copy()
    if apply:
        import yaml
        raw = yaml.safe_dump(record.get("data", data), allow_unicode=True, sort_keys=False).encode("utf-8")
        record["data"] = theme_preset_update.apply_changes(data, notice["changes"])
        backend._backup_theme(f"preset-{hashlib.sha256(raw).hexdigest()}.yaml", raw)
        record["base"] = None
    record.update(presetUpdateRevision=revision, presetUpdateDecision="applied" if apply else "kept",
                  presetUpdateVersion=notice["toVersion"], presetUpdateFromVersion=notice["fromVersion"])
    write_settings(values, backend._settings_dir, backend._settings["version"])
    backend.user_themes = records
    backend.style_overrides.pop(identity, None)
    backend._style_dirty.discard(identity)
    backend._pending_save.committed()
    backend._settings["values"] = values
