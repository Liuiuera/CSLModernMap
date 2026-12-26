"""城市专属的 POI 映射、成长回放、地块与外围地形。"""
import json
import math
import sys
import time
from zipfile import ZipFile

from PIL import Image, ImageSequence


def mapping(engine):
    # 开发版 Linux 的映射目录位于源码树，不能做持久化修改。
    if sys.platform not in {"win32", "darwin"}:
        engine.skip("city", "poiMapping", "此平台的映射目录无法隔离")
        return
    editor = engine.call("getPoiEditor")
    key = "cs2::Assets.NAME[Hospital01]"
    original = editor["entries"][key]
    replacement = {name: next(icon["file"] for icon in icons if icon["file"] != original["icons"][name])
                   for name, icons in editor["libraries"].items()}
    for icons, display in [(replacement, not original["display"]), (original["icons"], original["display"])]:
        update = {key: dict(icons=icons, display=display)}
        assert not engine.call("validatePoiMapping", token=editor["token"], changes=update)["issues"]
        assert engine.call("savePoiMapping", token=editor["token"], changes=update)["saved"] == 1
        editor = engine.call("getPoiEditor")
        item = editor["entries"][key]
        assert item["icons"] == icons and item["display"] == display
    engine.record("city", "poiMapping", entry=key)


def growth(engine):
    assert engine.call("getCityGrowth")["available"]
    engine.call("startPreview")
    replay = engine.call("prepareCityGrowth")
    deadline = time.monotonic() + 20
    while "assets" not in replay:
        assert time.monotonic() < deadline and not replay.get("cancelled"), replay
        time.sleep(.05)
        replay.update(engine.call("cityGrowthProgress", job=replay["job"]))
    assert replay["assets"]["lines"] and replay["layers"]
    engine.record("city", "growth", layers=replay["layers"])
    profile = engine.call("getExportProfile", context="normal", growthStage=50)
    assert set(profile["formats"]) == {"PNG", "GIF"}
    for size in profile["formatCapabilities"]["GIF"]["sizePresets"]:
        target = engine.folder / f"{size}.gif"
        request = dict(start=0, end=100, durationMs=1500)
        result = engine.call("export", requestId=str(size), format="GIF", context="normal",
                             target=str(target), output=dict(size=size), growthStage=50, growthPlayback=request)
        assert result["started"]
        engine.wait("exportDone", requestId=str(size), documentEpoch=engine.epoch, timeout=60)
        with Image.open(target) as image:
            assert image.size == (size, size) and image.n_frames > 1
            assert sum(frame.info["duration"] for frame in ImageSequence.Iterator(image)) == request["durationMs"]
            engine.record("growth", str(size), frames=image.n_frames, **request)


def outside(engine):
    from build import HALF, landscape

    profile = engine.call("getRangeProfile")
    assert not profile["hasOutside"] and not engine.snapshot()["outsideTerrainAvailable"]
    for count in profile["presets"]:
        bounds = engine.call("getRangePreset", tiles=count)["bounds"]
        half = HALF * count / 23
        assert all(math.isclose(x, y) for x, y in zip(bounds, [-half, -half, half, half], strict=True))
        engine.record("range", str(count), bounds=bounds)

    # 主图地块和城市坐标不动，只把高程、水深各向外延伸 64 格。
    file = engine.folder / "外围.cmm"
    border = HALF + 64 * 28
    with ZipFile(engine.city) as source, ZipFile(file, "w") as output:
        data = json.loads(source.read("city.json"))
        data["terrain"] = landscape(border)[0]
        output.writestr("city.json", json.dumps(data, ensure_ascii=False))
        output.writestr("satellite.png", source.read("satellite.png"))
    engine.open(file)
    expanded = engine.call("getRangeProfile")
    assert expanded["hasOutside"] and expanded["cityBounds"] == profile["cityBounds"]
    assert expanded["worldBounds"] == [-border, -border, border, border]
    for enabled in (True, False):
        engine.call("setPreviewOutsideTerrain", enabled=enabled)
        assert engine.snapshot()["previewOutsideTerrain"] is enabled
    engine.open(engine.city)
    assert not engine.snapshot()["outsideTerrainAvailable"]
    engine.record("city", "outsideTerrain", bounds=expanded["worldBounds"])


def run(engine):
    import cs1

    mapping(engine)
    growth(engine)
    outside(engine)
    cs1.run(engine)
