"""通过 DirectWrite 查询 Windows 系统字体族及本地字面。"""
from __future__ import annotations

from contextlib import ExitStack
from ctypes import (HRESULT, POINTER, WINFUNCTYPE, WinDLL, byref, c_int, c_ubyte,
                    c_void_p, c_wchar_p, create_unicode_buffer)
from ctypes.wintypes import BOOL, UINT, ULONG
from pathlib import Path
from uuid import UUID


_GUID = c_ubyte * 16
_FACTORY = _GUID.from_buffer_copy(UUID("b859ee5a-d838-4b5b-a2e8-1adc7d93db48").bytes_le)
_LOCAL_LOADER = _GUID.from_buffer_copy(UUID("b2d9f3ec-c9fe-4a11-a2ec-d86208f7c0a2").bytes_le)
_OUT = POINTER(c_void_p)
_SIZE = POINTER(UINT)
_create = WinDLL("dwrite.dll").DWriteCreateFactory
_create.argtypes = (c_int, POINTER(_GUID), _OUT)
_create.restype = HRESULT

# dwrite.h 的虚表索引包含继承的方法。ctypes 自动传入 COM 接口指针。
_query = WINFUNCTYPE(HRESULT, POINTER(_GUID), _OUT)(0, "QueryInterface")
_release = WINFUNCTYPE(ULONG)(2, "Release")
_system_fonts = WINFUNCTYPE(HRESULT, _OUT, BOOL)(3, "GetSystemFontCollection")
_count = WINFUNCTYPE(UINT)(3, "GetFontFamilyCount")
_family = WINFUNCTYPE(HRESULT, UINT, _OUT)(4, "GetFontFamily")
_find_family = WINFUNCTYPE(HRESULT, c_wchar_p, _SIZE, POINTER(BOOL))(5, "FindFamilyName")
_names = WINFUNCTYPE(HRESULT, _OUT)(6, "GetFamilyNames")
_match = WINFUNCTYPE(HRESULT, c_int, c_int, c_int, _OUT)(7, "GetFirstMatchingFont")
_find_locale = WINFUNCTYPE(HRESULT, c_wchar_p, _SIZE, POINTER(BOOL))(4, "FindLocaleName")
_name_length = WINFUNCTYPE(HRESULT, UINT, _SIZE)(7, "GetStringLength")
_name = WINFUNCTYPE(HRESULT, UINT, c_wchar_p, UINT)(8, "GetString")
_face = WINFUNCTYPE(HRESULT, _OUT)(13, "CreateFontFace")
_files = WINFUNCTYPE(HRESULT, _SIZE, _OUT)(4, "GetFiles")
_index = WINFUNCTYPE(UINT)(5, "GetIndex")
_key = WINFUNCTYPE(HRESULT, _OUT, _SIZE)(3, "GetReferenceKey")
_loader = WINFUNCTYPE(HRESULT, _OUT)(4, "GetLoader")
_path_length = WINFUNCTYPE(HRESULT, c_void_p, UINT, _SIZE)(4, "GetFilePathLengthFromKey")
_path = WINFUNCTYPE(HRESULT, c_void_p, UINT, c_wchar_p, UINT)(5, "GetFilePathFromKey")


def _acquire(stack, method, *args):
    interface = c_void_p()
    method(*args, byref(interface))
    stack.callback(_release, interface)
    return interface


def _collection(stack):
    factory = _acquire(stack, _create, 0, byref(_FACTORY))
    collection = c_void_p()
    _system_fonts(factory, byref(collection), False)
    stack.callback(_release, collection)
    return collection


def _string(length, read, *args):
    size = UINT()
    length(*args, byref(size))
    buffer = create_unicode_buffer(size.value + 1)
    read(*args, buffer, len(buffer))
    return buffer.value


def families() -> tuple[str, ...]:
    result = []
    with ExitStack() as stack:
        collection = _collection(stack)
        for i in range(_count(collection)):
            with ExitStack() as refs:
                family = _acquire(refs, _family, collection, i)
                names = _acquire(refs, _names, family)
                index, found = UINT(), BOOL()
                _find_locale(names, "en-us", byref(index), byref(found))
                result.append(_string(_name_length, _name, names, index.value if found.value else 0))
    return tuple(result)


def match(name: str, bold: bool) -> tuple[Path, int] | None:
    """按族名、字重、正常宽度和直立样式匹配，返回本地文件和集合内的索引。"""
    with ExitStack() as stack:
        collection = _collection(stack)
        index, found = UINT(), BOOL()
        _find_family(collection, name, byref(index), byref(found))
        if not found.value:
            return None
        family = _acquire(stack, _family, collection, index)
        font = _acquire(stack, _match, family, 700 if bold else 400, 5, 0)
        face = _acquire(stack, _face, font)
        count = UINT()
        _files(face, byref(count), None)
        if count.value != 1:
            return None
        file = _acquire(stack, _files, face, byref(count))
        loader = _acquire(stack, _loader, file)
        try:
            local = _acquire(stack, _query, loader, byref(_LOCAL_LOADER))
        except OSError:
            return None
        key, size = c_void_p(), UINT()
        _key(file, byref(key), byref(size))
        path = _string(_path_length, _path, local, key, size)
        return Path(path), _index(face)
