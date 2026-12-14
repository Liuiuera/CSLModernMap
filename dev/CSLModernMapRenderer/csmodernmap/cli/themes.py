"""主题编辑只作用于当前 CLI 会话，共用桌面编辑器的字段说明和校验。"""
from copy import deepcopy
import json
from pathlib import Path
import threading

from .. import pixel_sizes, theme_library
from ..engine.file_jobs import FileJob
from ..engine.theme_catalog import PRESET_LABELS
from ..engine.themes import parse_theme_file, validate_theme_draft
from ..style import load_style
from ..theme_contract import sanitize_theme_data
from ..theme_metadata import HEX_RE, SECTION_ORDER, describe_theme
from .arguments import CliError
from .queries import check_target


def editable_fields(data):
    fields = describe_theme(data, host="cli")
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


def parse_value(raw, spec):
    kind = spec["kind"]
    if kind in ("color", "choice", "font", "text"):
        value = raw
        if kind == "color" and (not HEX_RE.fullmatch(raw) or not spec["allowAlpha"] and len(raw) != 7):
            raise ValueError("需要十六进制颜色，如 #FF8800")
    else:
        value = json.loads(raw)
        if kind == "number":
            if type(value) not in (int, float):
                raise ValueError("需要数字")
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


def load_theme(source):
    path = Path(source)
    if path.suffix.lower() in {".yaml", ".yml"}:
        try:
            data = parse_theme_file(path.read_bytes(), require_section=True)
            data["name"] = theme_library.validate_name(data.get("name", path.stem))
            return data
        except (OSError, ValueError) as exc:
            raise CliError(3, "INVALID_THEME", f"无法读取主题 {path}。{exc}", path=str(path)) from exc
    if source not in PRESET_LABELS:
        raise CliError(2, "UNKNOWN_THEME", f"未知主题 {source}，用 cmm list themes 查看可用 ID",
                       option="--theme", value=source)
    try:
        return sanitize_theme_data(theme_library.defaults(source, None, load_style))
    except theme_library.ThemeReadError as exc:
        raise CliError(5, "THEME_LOAD_FAILED", f"无法加载主题 {source}。{exc}") from exc


def apply_theme(args):
    data = load_theme(args.theme)
    if not args.set:
        return data, {}, {}
    specs = dict(editable_fields(data))
    changes = {}
    baseline = deepcopy(data)
    font_ids = None
    for assignment in args.set:
        key, separator, raw = assignment.partition("=")
        if not separator or key not in specs:
            raise CliError(2, "UNKNOWN_THEME_FIELD", f"无法设置 {key}，用 cmm theme get 查看可编辑字段",
                           option="--set", field=key)
        if any(key.startswith(prev + ".") or prev.startswith(key + ".") for prev in changes):
            raise CliError(2, "THEME_FIELD_CONFLICT", f"不能同时覆盖数组及其子项 {key}", field=key)
        try:
            if specs[key]["kind"] == "font":
                if font_ids is None:
                    from ..fonts import FontPicker
                    font_ids = {option["value"] for option in FontPicker().options}
                if raw not in font_ids:
                    raise ValueError("请使用 cmm list fonts 中的字体 ID")
            changes[key] = parse_value(raw, specs[key])
            pixel_sizes.put(data, key, changes[key])
        except (ValueError, RecursionError) as exc:
            raise CliError(2, "INVALID_THEME_VALUE", f"{key} 的值无效。{exc}", field=key) from exc
    try:
        if "name" in changes:
            changes["name"] = data["name"] = theme_library.validate_name(data["name"])
        data = validate_theme_draft(data, baseline)
    except (ValueError, OverflowError) as exc:
        raise CliError(2, "INVALID_THEME_VALUE", f"主题校验失败。{exc}", option="--set") from exc
    return data, changes, specs


def theme_command(args):
    data, changes, specs = apply_theme(args)
    result = dict(theme=args.theme, name=data["name"], themeOverrides=changes)
    if args.catalog == "get":
        if not specs or any(isinstance(value, list) for value in changes.values()):
            specs = dict(editable_fields(data))
        fields = {}
        for key, spec in specs.items():
            if args.section and key != args.section and not key.startswith(args.section + "."):
                continue
            spec["value"] = field_value(data, key)
            if key in changes and spec["kind"] == "color":
                spec["alpha"] = len(spec["value"]) == 9
            fields[key] = spec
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
            def write_theme(job):
                job.output.write_text(theme_library.dump_theme(data), encoding="utf-8")

            task = FileJob("yaml", write_theme, None, {}, threading.Event(), None)
            task.stage(target)
            size, _ = task.run_sync(overwrite=args.overwrite)
            result.update(status="written", bytes=size)
        return result
    except FileExistsError as exc:
        raise CliError(4, "OUTPUT_EXISTS", f"目标已存在 {target}", path=str(target)) from exc
    except OSError as exc:
        raise CliError(4, "OUTPUT_WRITE_FAILED", f"无法写入 {target}。{exc}", path=str(target)) from exc
