"""CMM 归档只在内存中读取指定成员。"""
from __future__ import annotations

import gzip
import io
import json
import math
import tempfile
import zipfile
import zlib
from collections import Counter
from itertools import chain
from pathlib import Path

from PIL import Image

try:
    import msgspec
except ModuleNotFoundError:  # 兼容尚未更新依赖的源码安装。
    msgspec = None

from ..performance import perf_span
from .an_road_names import MEMBER as AN_MEMBER
from .file_format import check_cmm, check_cmm_version
from .trees import MAX_BYTES as MAX_TREE_BYTES, MEMBER as TREE_MEMBER, TreeData

_LAYERS = ("land", "water", "water_color_reference", "water_black_reference", "water_white_reference")
_LIMITS = {"city.json": 512 << 20, "edits.json": 64 << 20, "satellite.png": 256 << 20,
           TREE_MEMBER: MAX_TREE_BYTES, AN_MEMBER: 32 << 20,
           **{f"satellite/{name}.png": 256 << 20 for name in _LAYERS}}
_MAX_SIDE = 8192
_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError)


def read_document(path: Path, *, on_warning=None):
    """一份输入只打开一次。旧 gzip 和明文 JSON 不带外部附件。"""
    with path.open("rb") as source:
        if source.peek(2).startswith(b"PK"):
            return _read_zip(source, on_warning)
        with perf_span(None, "load.read_decompress_decode"):
            if path.suffix.casefold() == ".gz":
                with gzip.open(source, "rt", encoding="utf-8-sig") as stream:
                    text = stream.read()
            else:
                text = source.read().decode("utf-8-sig")
    with perf_span(None, "load.json_parse"):
        raw = json.loads(text)
    check_cmm(raw, recover_records=on_warning is not None)
    return raw, None


def read_archive(path, *, on_warning=None):
    """保留归档工具使用的原文与附件接口。"""
    with open(path, "rb") as source:
        if source.peek(2).startswith(b"PK"):
            text, media = _read_zip(source, on_warning, as_text=True)
            return text, *media[:4]


def _check_size(name, size):
    if size > _LIMITS[name]:
        raise ValueError("CMM member exceeds size limit: " + name)


def _city_json(member, *, as_text):
    """Keep the member size and CRC checks outside the decoder."""
    with perf_span(None, "load.read_decompress_decode"):
        payload = member("city.json")
    with perf_span(None, "load.json_parse"):
        if not as_text and msgspec is not None:
            try:
                return None, msgspec.json.decode(payload.removeprefix(b"\xef\xbb\xbf"))
            except (msgspec.DecodeError, RecursionError):
                # 旧文件可含 NaN 等非标准数字。沿用原解码器的诊断及逐条恢复规则。
                pass
        text = payload.decode("utf-8-sig")
        return text if as_text else None, json.loads(text)


def _read_zip(source, on_warning, *, as_text=False):
    try:
        with zipfile.ZipFile(source) as archive:
            names = Counter(item.filename for item in archive.infolist() if item.filename in _LIMITS)

            def member(name):
                if not names[name]:
                    raise ValueError("CMM archive is missing " + name)
                if names[name] > 1:
                    raise ValueError("Duplicate CMM member: " + name)
                _check_size(name, archive.getinfo(name).file_size)
                try:
                    return archive.read(name)
                except (*_ZIP_ERRORS, RuntimeError) as error:
                    raise ValueError(f"{name}: {error}") from error

            city, raw = _city_json(member, as_text=as_text)
            if as_text:
                check_cmm_version(raw, archived=True)
            else:
                check_cmm(raw, archived=True, recover_records=on_warning is not None)
                city = raw

            trees = None
            if "trees" in raw or TREE_MEMBER in names:
                if "trees" not in raw or TREE_MEMBER not in names:
                    raise ValueError("CMM trees require both a manifest and trees.bin")
                trees = TreeData.read(raw["trees"], archive.getinfo(TREE_MEMBER).file_size, member)

            an_names = None
            if "an_road_names" in raw or AN_MEMBER in names:
                if raw.get("an_road_names") != AN_MEMBER:
                    raise ValueError(f"Missing or invalid declaration for {AN_MEMBER}")
                try:
                    an_names = json.loads(member(AN_MEMBER).decode("utf-8-sig"))
                except (ValueError, RecursionError) as error:
                    raise ValueError(f"{AN_MEMBER}: {error}") from error

            edits = None
            if "edits.json" in names:
                try:
                    edits = json.loads(member("edits.json").decode("utf-8-sig"))
                    if not isinstance(edits, dict):
                        raise ValueError("Expected an edits object")
                except (ValueError, RecursionError) as error:
                    if on_warning is None:
                        raise
                    edits = None
                    on_warning("READ_EDITS_SKIPPED", f"edits.json: {error}")
            try:
                png, info, layers = _satellite(raw.get("satellite"),
                                               names.keys() - {"city.json", "edits.json", TREE_MEMBER, AN_MEMBER}, member)
            except (ValueError, OSError, SyntaxError, OverflowError, Image.DecompressionBombError) as error:
                if on_warning is None:
                    raise
                on_warning("READ_SATELLITE_SKIPPED", str(error))
                png, info, layers = None, None, {}
            return city, (png, info, edits, layers, trees, an_names)
    except _ZIP_ERRORS as error:
        raise ValueError("Invalid CMM archive") from error


def _image_size(data, *, water=False):
    with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
        if max(image.size) > _MAX_SIDE:
            raise ValueError("CMM satellite PNG exceeds size limit")
        # 合成器按水层透明度覆盖陆地。带透明表的调色板 PNG 也可用。
        if water and "A" not in image.getbands() and "transparency" not in image.info:
            raise ValueError("CMM water layer has no transparency")
        image.verify()
        return image.size


def _satellite(info, names, member):
    if info is None and not names:
        return None, None, {}
    bounds = info.get("world_bounds_xz") if isinstance(info, dict) else None
    if (not isinstance(bounds, list) or len(bounds) != 4
            or not all(type(v) in (int, float) and math.isfinite(v) for v in bounds)
            or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]):
        raise ValueError("Invalid CMM satellite coordinates")

    layers = info.get("layers")
    if layers is None:
        png = member("satellite.png")
        _image_size(png)
        return png, info, {}

    if not isinstance(layers, dict) or not {"land", "water"} <= layers.keys():
        raise ValueError("Invalid CMM satellite layers")
    images = {}
    for name, path in layers.items():
        if path != f"satellite/{name}.png":
            raise ValueError(f"Invalid CMM satellite path: {name}")
        images[name] = member(path)
    # 只有陆水合成使用方形桥梁遮罩，成品图和辅助参考图无需匹配遮罩。
    width, height = _image_size(images["land"])
    if (width != height or _image_size(images["water"], water=True) != (width, height)
            or not math.isclose(bounds[2] - bounds[0], bounds[3] - bounds[1])):
        raise ValueError("Misaligned CMM satellite layers")
    target = info.get("output_size", width)
    if type(target) is not int or not 0 < target <= _MAX_SIDE:
        raise ValueError("Invalid CMM satellite output size")
    return None, {**info, "output_size": target}, images


def write_archive(document, path):
    """只写一次。关闭 ZIP 成功后才替换目标文件。"""
    path = Path(path)
    raw = document.to_dict()
    if document.an_road_names is not None:
        document.an_road_names.restore(raw)
    if raw["schema_version"] != "cmm1.2" and any(
        item.build_index is not None or item.growth_initial
        for item in chain(document.networks, document.buildings)
    ):
        raw["schema_version"] = "cmm1.2"
    elif raw["schema_version"] == "cmm-v1":
        raw["schema_version"] = "cmm1.1"
    check_cmm_version(raw, archived=True)

    temporary = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    temp = Path(temporary.name)
    try:
        with temporary, zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            def write(name, data):
                is_json = name.endswith(".json")
                if is_json:
                    data = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                _check_size(name, len(data))
                archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED if is_json else zipfile.ZIP_STORED)

            write("city.json", raw)
            if document.an_road_names is not None:
                write(AN_MEMBER, {"version": 1, "roads": document.an_road_names.roads})
            if document.trees is not None:
                payload = document.trees.payload
                _check_size(TREE_MEMBER, len(payload))
                archive.writestr(TREE_MEMBER, payload, compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
            if document._satellite_png is not None:
                write("satellite.png", document._satellite_png)
            for name, data in document._satellite_layers.items():
                write(f"satellite/{name}.png", data)
            if document._archive_edits is not None:
                write("edits.json", document._archive_edits)
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
