"""系统 API 选择字体族和字重，Pillow 按同一文件与字面索引测量、绘制。"""
from __future__ import annotations

import os
import re
import struct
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


_USER_FONT_EXTS = (".ttf", ".otf", ".ttc", ".otc")
_BOLD_SUB_RE = re.compile(r"\b(bold|semibold|demibold|heavy|black)\b", re.IGNORECASE)


@lru_cache(maxsize=1)
def _custom_fonts(directory, mtime):
    """仅解析用户放入 custom_fonts 的文件，目录变化后刷新。"""
    from fontTools.ttLib import TTFont, TTLibError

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
        except (TTLibError, OSError, KeyError, ValueError, struct.error):
            continue
        labels.setdefault(_norm(family), (family, display))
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


class FontPicker:
    """同一份本机字体表用于下拉选项、当前值与缺失字体的默认值。"""

    def __init__(self):
        self._names = {}
        self.options = []
        system = _system_families()
        labels = dict(COMMON_FONT_OPTIONS)
        for name in dict.fromkeys((_DEFAULT, *labels)):
            if _norm(name) in system:
                self._add(name, labels.get(name, name))
        for family, label in _custom_font_records()[1].values():
            self._add(family, label)
        for name in system.values():
            self._add(name, name)

    def _add(self, name, label):
        key = _norm(name)
        if key and key not in self._names:
            self._names[key] = name
            self.options.append({"value": name, "label": label})

    def select(self, name):
        match = self._names.get(_norm(name))
        if match:
            return match
        # 主题也可以显式指定本机字体文件。
        if isinstance(name, str) and Path(name).suffix.lower() in _USER_FONT_EXTS:
            face = resolve_font_face(name)
            if face and not face.substituted:
                self._add(name, name)
                return name
        return self.options[0]["value"] if self.options else ""

    def fields(self, values):
        from .ribbon_schema import FIELDS
        for key, value in values.items():
            if FIELDS[key].kind == "font":
                values[key] = self.select(value)
        return values

    def apply(self, data):
        """仅用于已经复制出的编辑数据，不在打开主题时写回磁盘。"""
        for key, value in data.items():
            if key == "font" and isinstance(value, str):
                data[key] = self.select(value)
            elif isinstance(value, dict):
                self.apply(value)
        return data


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


def load_pillow_font(size, font_name=None, bold=False, *, minimum_size=6, cache=None):
    size_px = max(round(float(size)), minimum_size)
    key = (font_name, bold, size_px)
    if cache is not None and key in cache:
        return cache[key]
    face = resolve_font_face(font_name, bold)
    font = (ImageFont.truetype(str(face.path), size_px, index=face.index)
            if face else ImageFont.load_default())
    if cache is not None:
        cache[key] = font
    return font
