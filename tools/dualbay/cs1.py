"""一代百格地图的东北边界。样本由 CS1 MapSnapshot、CmmMapper、CmmWriter 离线生成。"""
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageChops

CITY = Path(__file__).with_name("东北新城.cmm")
WORLD = [-8640, -8640, 10560, 10560]
CORNER = [8640, 8640, 10560, 10560]


def crop(engine, name):
    path = engine.png(name, 1024, region={"source": "custom", "bounds": CORNER})
    with Image.open(path) as image:
        assert image.size == (1024, 1024) and image.format == "PNG"
        return image.convert("RGB")


def run(engine):
    digest = sha256(CITY.read_bytes()).hexdigest()
    state = engine.open(CITY, city_name="东北新城")
    assert state["sourceGame"] == "cs1" and state["satelliteAvailable"]
    info = state["cityInfo"]
    assert not info["fileWarnings"] and (info["nodes"], info["segments"], info["buildings"]) == (4, 2, 1)
    area = engine.call("getRangeProfile")
    assert area["game"] == "cs1" and area["limit"] == 10 and not area["hasOutside"]
    assert area["cityBounds"] == area["worldBounds"] == engine.call("getRangePreset", tiles=10)["bounds"] == WORLD
    assert engine.call("getRangePreset", tiles=1)["bounds"] == [0, 0, 1920, 1920]
    school = engine.call("getBuildingSelection", buildingId=7)["properties"]
    assert school["name"] == "东北小学" and school["height_m"] == 12
    engine.record("cs1", "hundredTiles", city=info["name"], bounds=WORLD, school=school["name"], sha256=digest)

    engine.call("setOutputOption", key="rotation", value=90)
    engine.call("setLayerVisibility", key="railway", enabled=True)
    visible = crop(engine, "百格-东北")
    layers = ("building", "road", "railway", "built_area", "terrain", "water")
    for key in layers:
        engine.call("setLayerVisibility", key=key, enabled=False)
    plain = crop(engine, "百格-空白")
    engine.call("setLayerVisibility", key="satellite", enabled=True)
    satellite = crop(engine, "百格-卫星")
    # 北朝上。除矢量开关前后对照外，以原始卫星陆层的三种色块和水层的池塘独立定位。
    delta = ImageChops.difference(visible, plain)
    marks = {"小学": (9810, 9720, (205, 75, 52)), "公路": (9000, 9400, (254, 202, 84)),
             "铁路": (9100, 9920, (168, 93, 219)), "池塘": (10200, 9010, (22, 104, 181)),
             "空地": (9500, 9850, (135, 167, 91))}
    for label, (x, z, color) in marks.items():
        u, v = int((x - CORNER[0]) * 1024 / 1920), int((CORNER[3] - z) * 1024 / 1920)
        patch = delta.crop((u - 3, v - 3, u + 4, v + 4))
        assert bool(patch.getbbox()) == (label != "空地"), label
        assert satellite.getpixel((u, v)) == color, label
    engine.record("cs1", "northeast", bounds=CORNER, size=1024, landmarks=list(marks))
    for key in ("satellite", *layers):
        engine.call("setLayerVisibility", key=key, enabled=state["layers"][key])
    engine.call("setOutputOption", key="rotation", value=state["output"]["rotation"])
    restored = engine.open(engine.city)
    assert restored["sourceGame"] == "cs2" and sha256(CITY.read_bytes()).hexdigest() == digest
