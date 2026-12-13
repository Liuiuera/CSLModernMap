"""主题编辑只作用于当前 CLI 会话，共用桌面编辑器的字段说明和校验。"""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import threading

from .. import pixel_sizes, theme_library
from ..engine.file_jobs import FileJob
from ..engine.theme_catalog import PRESET_LABELS
from ..engine.themes import parse_theme_file, validate_theme_draft
from ..theme_metadata import HEX_RE, SECTION_ORDER, describe_theme
from .arguments import CliError
from .queries import backend_for, check_target


def editable_fields(data):
    fields = describe_theme(data, font_choices=False)
    for path, spec in fields.items():
        if spec["hidden"] or spec["kind"] == "object" or "*" in path:
            continue
        if path.split(".")[0] not in SECTION_ORDER and path not in {"name", "description"}:
            continue
        if path.startswith("transports.enabled."):
            spec = dict(spec, kind="choice", choices=fields["transports.enabled"]["choices"])
        yield path, spec


def field_value(data, path):
    for key in path.split("."):
        data = data[int(key)] if isinstance(data, list) else data[key]
    return data


def parse_value(raw, spec, current):
    kind = spec["kind"]
    if kind in ("color", "choice", "font", "text"):
        value = raw
        if kind == "color" and (not HEX_RE.fullmatch(raw) or not spec["allowAlpha"] and len(raw) != 7):
            raise ValueError("需要十六进制颜色，如 #FF8800")
        if kind == "font":
            from ..fonts import available_font_options
            if value not in {key for key, _ in available_font_options()}:
                raise ValueError("请使用 cmm list fonts 中的字体 ID")
    else:
        value = json.loads(raw)
        if kind == "number":
            if type(value) not in (int, float) or value != current and not spec["low"] <= value <= spec["high"]:
                raise ValueError(f"数值范围为 {spec['low']}–{spec['high']}")
        elif kind == "toggle":
            if type(value) is not bool:
                raise ValueError("开关值应为 true 或 false")
        elif not isinstance(value, list):
            raise ValueError("需要 JSON 数组")
        elif kind == "colors" and not all(isinstance(c, str) and HEX_RE.fullmatch(c) for c in value):
            raise ValueError("需要十六进制颜色数组")
        elif kind == "numbers" and not all(type(n) in (int, float) for n in value):
            raise ValueError("需要数字数组")
    if "choices" in spec:
        choices = [option["value"] for option in spec["choices"]]
        if any(item not in choices for item in (value if isinstance(value, list) else [value])):
            raise ValueError("可选值为 " + ", ".join(map(str, choices)))
    return value


def apply_theme(backend, source, updates):
    custom = Path(source).suffix.lower() in {".yaml", ".yml"}
    if custom:
        path = Path(source)
        try:
            data = parse_theme_file(path.read_bytes(), str(path), require_section=True)
            data["name"] = theme_library.validate_name(data.get("name", path.stem))
            json.dumps(data, allow_nan=False)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError) as exc:
            raise CliError(3, "INVALID_THEME", f"无法读取主题 {path}。{exc}", path=str(path)) from exc
    else:
        if source not in PRESET_LABELS:
            raise CliError(2, "UNKNOWN_THEME", f"未知主题 {source}，用 cmm list themes 查看可用 ID",
                           option="--theme", value=source)
        if not backend.set_theme(source, persist=False) or backend.theme_load_error:
            raise CliError(5, "THEME_LOAD_FAILED", f"无法加载主题 {source}。{backend.theme_load_error}")
        raw = backend.current_style_data()
        data = validate_theme_draft(raw, raw)
    changes = {}
    if updates:
        baseline = deepcopy(data)
        specs = dict(editable_fields(data))
        for assignment in updates:
            key, separator, raw = assignment.partition("=")
            if not separator or key not in specs:
                raise CliError(2, "UNKNOWN_THEME_FIELD", f"无法设置 {key}，用 cmm theme get 查看可编辑字段",
                               option="--set", field=key)
            if any(key.startswith(prev + ".") or prev.startswith(key + ".") for prev in changes):
                raise CliError(2, "THEME_FIELD_CONFLICT", f"不能同时覆盖数组及其子项 {key}", field=key)
            try:
                changes[key] = parse_value(raw, specs[key], field_value(baseline, key))
                pixel_sizes.put(data, key, changes[key])
            except (ValueError, TypeError, IndexError, OverflowError, RecursionError) as exc:
                raise CliError(2, "INVALID_THEME_VALUE", f"{key} 的值无效。{exc}", field=key) from exc
        try:
            data["name"] = theme_library.validate_name(data["name"])
            data = validate_theme_draft(data, baseline)
            if "name" in changes:
                changes["name"] = data["name"]
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise CliError(2, "INVALID_THEME_VALUE", f"主题校验失败。{exc}", option="--set") from exc
    if updates or custom:
        backend.style_overrides[backend.theme_stem] = data
    return data, changes


def theme_command(args):
    with closing(backend_for()) as backend:
        data, changes = apply_theme(backend, args.theme, args.set)
    result = dict(theme=args.theme, name=data["name"], themeOverrides=changes)
    if args.catalog == "get":
        fields = {key: dict(spec, value=field_value(data, key)) for key, spec in editable_fields(data)
                  if not args.section or key == args.section or key.startswith(args.section + ".")}
        if not fields:
            raise CliError(2, "UNKNOWN_THEME_FIELD", f"没有可编辑的主题字段 {args.section}", field=args.section)
        return dict(result, fields=fields)

    from .._paths import resource_dir

    target = Path(args.output).absolute()
    if target.suffix.lower() not in {".yaml", ".yml"}:
        raise CliError(2, "INVALID_FORMAT", "主题文件扩展名应为 .yaml 或 .yml", option="--output")
    if target.resolve().is_relative_to(resource_dir("styles").resolve()):
        raise CliError(4, "INVALID_TARGET", "不能写入内置主题目录", path=str(target))
    try:
        check_target(target, [Path(args.theme)], args.overwrite)
        result.update(status="planned", target=str(target))
        if not args.dry_run:
            task = FileJob("yaml", lambda job: theme_library.export_file(job.output, data),
                           None, {}, threading.Event(), None)
            task.stage(target)
            size, _ = task.run_sync(overwrite=args.overwrite)
            result.update(status="written", bytes=size)
        return result
    except FileExistsError as exc:
        raise CliError(4, "OUTPUT_EXISTS", f"目标已存在 {target}", path=str(target)) from exc
    except OSError as exc:
        raise CliError(4, "OUTPUT_WRITE_FAILED", f"无法写入 {target}。{exc}", path=str(target)) from exc
