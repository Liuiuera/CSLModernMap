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
                        "preview": preview_url(directory, identity, data)})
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
    return comparison_value({key: value for key, value in Style(data).data.items()
                             if key not in {"name", "description"}})


def content_digest(data: dict) -> str:
    encoded = json.dumps(comparison_data(data), ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def make_record(name: str, data: dict) -> dict:
    """个人主题保存完整快照，历史差分只在读取时还原。"""
    return {"name": name, "base": None, "data": copy.deepcopy(data)}


def dump_theme(data: dict) -> str:
    import yaml
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def export_file(path: str, data: dict) -> None:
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
            stream.write(dump_theme(data))
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
