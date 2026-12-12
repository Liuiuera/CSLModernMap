"""个人主题的名称、预设差异与旧版快照迁移。"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unicodedata
import uuid

from .i18n import tr
from .style import Style, strip_retired_region_palette_fields


class ThemeReadError(ValueError):
    """当前主题不可用；不能用其他外观代替它进行预览或导出。"""


def read_records(values: dict) -> tuple[dict, dict]:
    records = values.get("user_themes", {})
    imports = values.get("theme_file_imports", {})
    if not isinstance(records, dict) or not isinstance(imports, dict):
        raise ValueError("user_themes and theme_file_imports must be objects")
    for identity, record in records.items():
        if not isinstance(record, dict) or not identity.startswith("user_"):
            raise ValueError(f"Invalid theme record: {identity}")
        validate_name(record.get("name"))
    return dict(records), dict(imports)


def choices(records, presets, directory, *, migration_aborted):
    from .pixel_sizes import is_pixel_theme
    from .theme_thumbnail import preview_url

    options = []
    for identity, record in records.items():
        data = record.get("data", {})
        if migration_aborted and not is_pixel_theme(data):
            continue
        options.append({"id": identity, "name": record["name"], "builtin": False,
                        "preview": preview_url(directory, identity, data), "legacy": bool(record.get("sourceFile"))})
    options.extend({"id": stem, "name": tr(label), "builtin": True, "preview": stem} for label, stem in presets)
    return options


def defaults(identity: str, record: dict | None, load_preset) -> dict:
    import yaml
    from ._paths import resource_dir

    if record is not None:
        if record["base"] is None:
            if "data" in record:
                return Style(copy.deepcopy(record["data"])).data
            # 未迁移的源文件保留原始字段，不补入当前预设的默认值。
            path = record["sourceFile"]
            try:
                data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
                if not isinstance(data, dict):
                    raise ValueError("Expected a theme object")
                return data
            except (OSError, UnicodeError, yaml.YAMLError, ValueError, TypeError) as error:
                raise ThemeReadError(f"{path}: {error}") from error
        if "presetData" in record:
            return copy.deepcopy(record["presetData"])
        if record.get("size_contract") != "pixel-v2":
            raise ThemeReadError("Old preset changes require their original presetData baseline before Update Theme")
        identity = record["base"]
    path = resource_dir("styles") / f"{identity}.yaml"
    try:
        return load_preset(str(path)).data
    except (OSError, UnicodeError, yaml.YAMLError, ValueError, TypeError) as error:
        raise ThemeReadError(f"{path}: {error}") from error


def comparison_value(value, path=()):
    from .theme_metadata import field_kind
    from .style import hex_to_rgba
    if isinstance(value, dict):
        return {key: comparison_value(child, (*path, key)) for key, child in value.items()}
    if isinstance(value, list):
        return [comparison_value(child, (*path, str(index))) for index, child in enumerate(value)]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.startswith('#') and field_kind(path) == 'color':
        return list(hex_to_rgba(value))
    return value


def comparison_data(data: dict) -> dict:
    """忽略展示信息和等价写法，保留未知字段。"""
    from .theme_contract import normalize_theme
    from .pixel_sizes import is_pixel_theme
    data = Style(copy.deepcopy(data)).data
    data = normalize_theme(data) if is_pixel_theme(data) else copy.deepcopy(data)
    data.pop("name", None)
    data.pop("description", None)
    return comparison_value(data)


def content_digest(data: dict) -> str:
    encoded = json.dumps(comparison_data(data), ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def preset_update(previous: dict, personal: dict, current: dict) -> tuple[dict, list, list]:
    """只应用发行方相对旧基准的修改；同项冲突采用新版，列表整体更新。"""
    from .theme_contract import normalize_theme
    from .pixel_sizes import is_pixel_theme
    if len({is_pixel_theme(value) for value in (previous, personal, current)}) != 1:
        raise ValueError('Update the old theme and preset baseline to the same size contract before merging')
    before, user, after = (comparison_data(value) for value in (previous, personal, current))
    result = normalize_theme(Style(copy.deepcopy(personal)).data)
    new_values = normalize_theme(Style(copy.deepcopy(current)).data)
    missing = object()
    changes, preserved = [], []

    def walk(old, edited, new, raw_new, path=()):
        if isinstance(old, dict) and isinstance(new, dict):
            keys = old.keys() | new.keys() | (edited.keys() if isinstance(edited, dict) else set())
            for key in sorted(keys):
                walk(old.get(key, missing), edited.get(key, missing) if isinstance(edited, dict) else missing,
                     new.get(key, missing), raw_new.get(key, missing), (*path, key))
            return
        if old == new:
            if old != edited:
                preserved.append(list(path))
            return
        if edited == new:
            return
        parent = result
        for key in path[:-1]:
            if not isinstance(parent.get(key), dict):
                parent[key] = {}
            parent = parent[key]
        if new is missing:
            parent.pop(path[-1], None)
        else:
            parent[path[-1]] = copy.deepcopy(raw_new)
        changes.append({"path": list(path), "conflict": edited != old})

    walk(before, user, after, new_values)
    return result, changes, preserved


def validate_name(value, names=()) -> str:
    if not isinstance(value, str):
        raise ValueError(tr("gui.theme.error.name"))
    name = value.strip()
    if not name or len(name) > 64 or any(unicodedata.category(c).startswith("C") for c in name):
        raise ValueError(tr("gui.theme.error.name"))
    if name.casefold() in {n.casefold() for n in names}:
        raise ValueError(tr("gui.theme.error.duplicate"))
    return name


def unique_name(value: str, names) -> str:
    name = "".join(c for c in value if not unicodedata.category(c).startswith("C")).strip()[:64] or tr("gui.theme.personal")
    used = {n.casefold() for n in names}
    candidate = name
    index = 2
    while candidate.casefold() in used:
        suffix = f" ({index})"
        candidate = name[:64 - len(suffix)] + suffix
        index += 1
    return candidate


def new_id() -> str:
    return "user_" + uuid.uuid4().hex


def difference(base: dict, data: dict, path=()) -> tuple[dict, list]:
    """列表整体覆盖；删除单独记录，避免把 null 与删除混为一谈。"""
    changed, removed = {}, []
    for key in base.keys() - data.keys():
        removed.append([*path, key])
    for key, value in data.items():
        if key in base and isinstance(value, dict) and isinstance(base[key], dict):
            child, deleted = difference(base[key], value, (*path, key))
            if child:
                changed[key] = child
            removed.extend(deleted)
        elif key not in base or value != base[key]:
            changed[key] = copy.deepcopy(value)
    return changed, removed


def resolve(record: dict, base: dict | None) -> dict:
    if base is None:
        data = copy.deepcopy(record["data"])
    else:
        from .style import _deep_merge
        data = copy.deepcopy(base)
        _deep_merge(data, record["overrides"])
        for path in record["removed"]:
            parent = data
            for key in path[:-1]:
                parent = parent.get(key)
                if not isinstance(parent, dict):
                    break
            else:
                if isinstance(parent, dict):
                    parent.pop(path[-1], None)
    data["name"] = record["name"]
    return data


def make_record(name: str, data: dict, base_id: str | None, base: dict | None) -> dict:
    if base is None:
        return {"name": name, "base": None, "data": copy.deepcopy(data)}
    changes, removed = difference(base, data)
    changes.pop("name", None)
    return {"name": name, "base": base_id, "size_contract": "pixel-v2", "overrides": changes, "removed": removed}


def export_file(path: str, data: dict) -> None:
    import yaml
    from ._paths import resource_dir
    target = Path(path).resolve()
    if target.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError(tr("gui.theme.error.file"))
    if target.is_relative_to(resource_dir("styles").resolve()):
        raise ValueError(tr("gui.theme.error.builtin"))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent,
                                         prefix=target.name + ".", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            yaml.safe_dump(data, stream, allow_unicode=True, sort_keys=False)
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
