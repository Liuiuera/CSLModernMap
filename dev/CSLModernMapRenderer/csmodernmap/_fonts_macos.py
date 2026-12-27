"""使用 macOS CoreText 枚举可见字体，并定位 Pillow 需要的文件和字面。"""
from __future__ import annotations

from contextlib import ExitStack
from ctypes import CDLL, c_char_p, c_double, c_long, c_ubyte, c_uint32, c_void_p, create_string_buffer
from pathlib import Path


def _bind(library, symbol, result, *args):
    fn = getattr(library, symbol)
    fn.restype, fn.argtypes = result, args
    return fn


_cf = CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_ct = CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
_ref = c_void_p
_UTF8 = 0x08000100
_ITALIC, _BOLD = 1, 2
_URL = _ref.in_dll(_ct, "kCTFontURLAttribute")
_NAME = _ref.in_dll(_ct, "kCTFontNameAttribute")
_descriptors = _bind(_ct, "CTFontManagerCreateFontDescriptorsFromURL", _ref, _ref)
_descriptor_attribute = _bind(_ct, "CTFontDescriptorCopyAttribute", _ref, _ref, _ref)
_release = _bind(_cf, "CFRelease", None, _ref)
_count = _bind(_cf, "CFArrayGetCount", c_long, _ref)
_at = _bind(_cf, "CFArrayGetValueAtIndex", _ref, _ref, c_long)
_string = _bind(_cf, "CFStringCreateWithCString", _ref, _ref, c_char_p, c_uint32)
_length = _bind(_cf, "CFStringGetLength", c_long, _ref)
_read = _bind(_cf, "CFStringGetCString", c_ubyte, _ref, _ref, c_long, c_uint32)
_path = _bind(_cf, "CFURLCopyFileSystemPath", _ref, _ref, c_long)
_families = _bind(_ct, "CTFontManagerCopyAvailableFontFamilyNames", _ref)
_create = _bind(_ct, "CTFontCreateWithName", _ref, _ref, c_double, _ref)
_family = _bind(_ct, "CTFontCopyFamilyName", _ref, _ref)
_traits = _bind(_ct, "CTFontCreateCopyWithSymbolicTraits", _ref, _ref, c_double, _ref, c_uint32, c_uint32)
_attribute = _bind(_ct, "CTFontCopyAttribute", _ref, _ref, _ref)
_postscript = _bind(_ct, "CTFontCopyPostScriptName", _ref, _ref)


def _text(value):
    # 一个 UTF-16 码元最多占三个 UTF-8 字节。
    buf = create_string_buffer(3 * _length(value) + 1)
    if not _read(value, buf, len(buf), _UTF8):
        raise ValueError("Invalid CoreText string")
    return buf.value.decode()


def families() -> tuple[str, ...]:
    names = _families()
    try:
        return tuple(_text(_at(names, i)) for i in range(_count(names)))
    finally:
        _release(names)


def match(name: str, bold: bool) -> tuple[Path, int] | None:
    with ExitStack() as stack:
        def own(ref):
            if ref:
                stack.callback(_release, ref)
            return ref

        base = own(_create(own(_string(None, name.encode(), _UTF8)), 0, None))
        # 按名称创建可能返回其他族的替代字体。
        if not base or _text(own(_family(base))) != name:
            return None
        face = own(_traits(base, 0, None, _BOLD if bold else 0, _BOLD | _ITALIC))
        if not face and bold:
            face = own(_traits(base, 0, None, 0, _BOLD | _ITALIC))
        url = face and own(_attribute(face, _URL))
        filename = url and own(_path(url, 0))
        if not filename:
            return None
        path = Path(_text(filename))
        if path.suffix.lower() not in (".ttc", ".otc"):
            return path, 0
        # 在同一个 TTC/OTC 文件内按 PostScript 名称区分语言和字重。
        postscript = own(_postscript(face))
        descriptors = own(_descriptors(url))
        if not postscript or not descriptors:
            return None
        wanted = _text(postscript)
        for index in range(_count(descriptors)):
            name = own(_descriptor_attribute(_at(descriptors, index), _NAME))
            if name and _text(name) == wanted:
                return path, index
    return None
