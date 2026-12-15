"""用旧版公开读写格式生成双湾市临时副本，核对升级后打开和出图。"""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from PIL import Image


def old_maps(city, folder):
    with ZipFile(city) as archive:
        data = json.loads(archive.read("city.json"))
        png = archive.read("satellite.png")
    satellite = data.pop("satellite")
    # cs2/v6.7.4f2 的 MapExportUISystem.Buildings 写入空 build_index，路段没有建造顺序。
    for road in data["networks"]:
        road.pop("build_index", None)
        road.pop("growth_initial", None)
    for building in data["buildings"]:
        building["build_index"] = None
        building.pop("growth_initial", None)
    # 同版 TransitExport.cs 将玩家自定义站名写成 station，旧读取器不接受 stop。
    for stop in data["stops"]:
        if stop["name"]["source"] == "custom":
            stop["name_kind"] = "station"

    def encode():
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    # 6.7.3 (8e5ea8e) cmm/model.py 和 loader.py 接受三种后缀。
    data["schema_version"] = "cmm-v1"
    raw = encode()
    for suffix in (".cmm.gz", ".cmm", ".cmm.json"):
        path = folder / ("6.7.3" + suffix)
        path.write_bytes(gzip.compress(raw, mtime=0) if suffix.endswith(".gz") else raw)
        yield path, False, 39

    # v6.7.4 的 cmm/archive.py 和 CS2 CmmWriter 都允许省略卫星附件。
    data["schema_version"] = "cmm1.1"
    for image in (False, True):
        path = folder / ("6.7.4-卫星.cmm" if image else "6.7.4.cmm")
        if image:
            data["satellite"] = satellite
        with ZipFile(path, "w") as archive:
            archive.writestr(ZipInfo("city.json"), encode(), compress_type=ZIP_DEFLATED)
            if image:
                archive.writestr(ZipInfo("satellite.png"), png)
        yield path, image, 39

    # 6.7.2f4 (bbdd493) 的 Building 没有高度，NetworkSegment 没有驾车权限和速度。
    data.pop("satellite")
    data["schema_version"] = "cmm-v1"
    for road in data["networks"]:
        road.pop("car_access", None)
        road.pop("car_speed", None)
    for building in data["buildings"]:
        for key in ("height_m", "base_elevation_m", "height_source"):
            building.pop(key, None)
    path = folder / "6.7.2f4.cmm.gz"
    path.write_bytes(gzip.compress(encode(), mtime=0))
    yield path, False, None


def pixels(engine, name, satellite, warnings=()):
    if satellite:
        engine.call("setLayerVisibility", key="satellite", enabled=True)
    with Image.open(engine.png(name, 1024, warnings=warnings)) as image:
        assert image.size == (1024, 1024)
        digest = sha256(image.convert("RGBA").tobytes()).hexdigest()
    if satellite:
        engine.call("setLayerVisibility", key="satellite", enabled=False)
    return digest


def recovery(engine, normal):
    # 只损坏附件，正常数据和导出时的读取提示均须保留。
    path = engine.folder / "卫星损坏.cmm"
    with ZipFile(engine.city) as original, ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("city.json", original.read("city.json"))
        archive.writestr("satellite.png", original.read("satellite.png")[:16])
    digest = sha256(path.read_bytes()).digest()
    state = engine.open(path)
    notice, = state["cityInfo"]["fileWarnings"]
    assert notice and not state["satelliteAvailable"]
    assert engine.call("getBuildingSelection", buildingId=103)["properties"]["name"] == "双湾医院"
    assert pixels(engine, "无卫星", False, [notice]) == normal
    assert sha256(path.read_bytes()).digest() == digest
    engine.record("recovery", "satellite", warning=notice, rgba1024=normal)

    xml = (Path(__file__).resolve().parents[2] / "tests/fixtures/tiny-legacy.mmap").read_bytes()
    for name, content in (("旧城.mmap", xml), ("旧城.mmap.gz", gzip.compress(xml, mtime=0))):
        path = engine.folder / name
        path.write_bytes(content)
        state = engine.open(path, city_name="旧格式测试城")
        info = state["cityInfo"]
        assert state["sourceGame"] == "cs1" and (info["nodes"], info["segments"]) == (2, 1)
        assert info["fileWarnings"] and path.read_bytes() == content
        engine.record("recovery", name, segments=info["segments"])


def run(engine):
    current = engine.snapshot()
    assert current["satelliteAvailable"] and engine.call("getCityGrowth")["available"]
    expected = {False: pixels(engine, "当前", False), True: pixels(engine, "当前卫星", True)}
    assert expected[False] != expected[True]
    originals = {}
    for path, satellite, height in old_maps(engine.city, engine.folder):
        originals[path] = sha256(path.read_bytes()).hexdigest()
        state = engine.open(path)
        assert state["sourceGame"] == "cs2" and not state["cityInfo"]["fileWarnings"], state["cityInfo"]
        assert state["cityInfo"] == current["cityInfo"], state["cityInfo"]
        assert state["lineSelection"] == current["lineSelection"]
        assert state["satelliteAvailable"] is satellite
        assert not engine.call("getCityGrowth")["available"]
        hospital = engine.call("getBuildingSelection", buildingId=103)["properties"]
        assert hospital["name"] == "双湾医院" and hospital.get("height_m") == height, hospital
        assert pixels(engine, path.name, satellite) == expected[satellite], path.name
        engine.record("oldMap", path.name, satellite=satellite, height=height, growth=False,
                      sha256=originals[path], rgba1024=expected[satellite])
    recovery(engine, expected[False])
    restored = engine.open(engine.city)
    assert restored["satelliteAvailable"] and not restored["cityInfo"]["fileWarnings"]
    assert engine.call("getCityGrowth")["available"]
    for path, digest in originals.items():
        assert sha256(path.read_bytes()).hexdigest() == digest, path.name
    engine.record("oldMap", "restored", unchanged=len(originals))
