"""系统 API 选择字体族和字重，Pillow 按同一文件与字面索引测量、绘制。"""
from __future__ import annotations

import os
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from PIL import ImageFont

from ._paths import user_fonts_dir

if sys.platform == "darwin":
    from . import _fonts_macos as _native
    _DEFAULT = "PingFang SC"
elif sys.platform == "win32":
    from . import _fonts_windows as _native
    _DEFAULT = "Microsoft YaHei"
else:
    _native = None
    _DEFAULT = ""

# value 是写入 YAML 的稳定名称，label 是主题编辑器中的可读名称。
# macOS 苹方为系统自带字体；其他平台需用户自备（程序不内附专有字体）。
_PINGFANG_LABEL = (
    "苹方 (PingFang SC · macOS 系统自带)"
    if sys.platform == "darwin"
    else "苹方 (PingFang SC · 需自备字体)"
)
COMMON_FONT_OPTIONS = (
    ("SimHei", "黑体 (SimHei)"),
    ("Microsoft YaHei", "微软雅黑 (Microsoft YaHei)"),
    ("Microsoft YaHei UI", "微软雅黑 UI (Microsoft YaHei UI)"),
    ("PingFang SC", _PINGFANG_LABEL),
    ("SimSun", "宋体 (SimSun)"),
    ("KaiTi", "楷体 (KaiTi)"),
    ("FangSong", "仿宋 (FangSong)"),
    ("Arial", "Arial"),
    ("Segoe UI", "Segoe UI"),
)


def _norm(value: str) -> str:
    return " ".join(str(value or "").strip().casefold().split())


# ---------------------------------------------------------------- 用户字体
# 用户把自行获取的字体文件放入 exe 旁的 custom_fonts/，程序按族名自动
# 识别并优先生效。mtime 缓存：目录内容变化时重扫，运行中放入也生效。

_USER_FONT_EXTS = (".ttf", ".otf", ".ttc", ".otc")
_BOLD_SUB_RE = re.compile(r"\b(bold|semibold|demibold|heavy|black)\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def _custom_fonts(directory, mtime):
    """仅解析用户放入 custom_fonts 的文件，目录变化后刷新。"""
    from fontTools.ttLib import TTFont

    by_name, labels = {}, {}
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return by_name, labels
    for path in entries:
        if path.suffix.lower() not in _USER_FONT_EXTS:
            continue
        try:
            with TTFont(path, fontNumber=0, lazy=True) as face:
                name = face["name"]
                display = name.getDebugName(1) or path.stem
                family = name.getDebugName(16) or display
                bold = bool(_BOLD_SUB_RE.search(name.getDebugName(2) or ""))
        except Exception:  # 单个损坏的用户文件不影响系统字体。
            continue
        labels.setdefault(_norm(family), display)
        for alias in (family, display, path.stem, path.name):
            by_name.setdefault(_norm(alias), {}).setdefault(bold, path)
    return by_name, dict(sorted(labels.items()))


def _custom_font_records():
    directory = user_fonts_dir()
    try:
        mtime = directory.stat().st_mtime_ns
    except OSError:
        mtime = None
    return _custom_fonts(directory, mtime)


def custom_font_path(name, bold=False):
    variants = _custom_font_records()[0].get(_norm(name))
    if variants:
        return variants.get(bold) or variants[not bold]


@lru_cache(maxsize=1)
def _system_families():
    return {_norm(name): name for name in sorted(_native.families(), key=_norm)} if _native else {}


def available_font_options(current: str | None = None) -> list[tuple[str, str]]:
    choices = {_norm(value): (value, label) for value, label in COMMON_FONT_OPTIONS}
    for families in (_system_families(), _custom_font_records()[1]):
        for key, name in families.items():
            choices.setdefault(key, (name, name))
    current = str(current or "").strip()
    if current and _norm(current) not in choices:
        return [(current, f"当前字体 ({current})"), *choices.values()]
    return list(choices.values())


@lru_cache(maxsize=128)
def _system_match(name, bold):
    if _native:
        if sys.platform == "darwin":
            name = _system_families().get(_norm(name))
        if name:
            return _native.match(name, bold)


class FontFace(NamedTuple):
    path: Path
    index: int
    substituted: bool = False


def _match(name, bold):
    name = name or _DEFAULT
    if not name:
        return None
    path = custom_font_path(name, bold)
    if path:
        return FontFace(path, 0)
    path = Path(name)
    if path.suffix.lower() in _USER_FONT_EXTS:
        # 保留显式路径和旧主题的 Windows 字体文件名。
        if path.is_file():
            return FontFace(path, 0)
        if sys.platform == "win32" and path.name == name:
            path = Path(os.environ["WINDIR"]) / "Fonts" / name
            if path.is_file():
                return FontFace(path, 0)
    matched = _system_match(name, bold)
    if matched:
        return FontFace(*matched)
    if name != _DEFAULT:
        matched = _system_match(_DEFAULT, bold)
        if matched:
            return FontFace(*matched, substituted=True)


_RENDER_CANDIDATES = ContextVar('render_font_candidates', default=None)


@contextmanager
def font_resolution_scope():
    """一次绘制内复用字体匹配结果，下次绘制重新检查用户字体。"""
    if _RENDER_CANDIDATES.get() is not None:
        yield
        return
    token = _RENDER_CANDIDATES.set({})
    try:
        yield
    finally:
        _RENDER_CANDIDATES.reset(token)


def resolve_font_face(font_name=None, bold=False) -> FontFace | None:
    key = (str(font_name or "").strip(), bold)
    cache = _RENDER_CANDIDATES.get()
    if cache is None:
        return _match(*key)
    if key not in cache:
        cache[key] = _match(*key)
    return cache[key]


def resolve_text_font(font_name=None, bold=False) -> Path | None:
    face = resolve_font_face(font_name, bold)
    return face.path if face else None


def load_pillow_font(size, font_name=None, bold=False, *, minimum_size=6, cache=None):
    size_px = max(round(float(size)), minimum_size)
    face = resolve_font_face(font_name, bold)
    key = (face, size_px)
    if cache is not None and key in cache:
        return cache[key]
    font = (ImageFont.truetype(str(face.path), size_px, index=face.index)
            if face else ImageFont.load_default())
    if cache is not None:
        cache[key] = font
    return font


def font_family_label(value: str, options: list[tuple[str, str]] | None = None) -> str:
    """将 YAML 中的字体值转换为编辑器显示值。"""
    value = str(value or "").strip()
    norm = _norm(value)
    for option_value, label in options or available_font_options(value):
        if _norm(option_value) == norm:
            return label
    return value


def font_value_from_label(label: str, options: list[tuple[str, str]]) -> str:
    """将编辑器显示值还原为写入 YAML 的稳定字体名。"""
    for value, option_label in options:
        if option_label == label:
            return value
    return str(label or "").strip()
