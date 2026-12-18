"""按固定坐标装配双湾市，原始城市文件不参与日常生成。"""
import gzip
import io
import json
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import numpy as np
from PIL import Image, ImageDraw

from network import build_network

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "dev/CSLModernMapRenderer"))
from csmodernmap.cmm.model import Grid

OUTPUT = ROOT / "outputs/dualbay/双湾市.cmm"
HALF = 7168
ORIGIN = [-HALF, -HALF]
SIDE = 4096
WATER = 18


def landscape(half=HALF):
    # 栅格从西南向东北采样，卫星图的行方向相反。
    axis = np.arange(-half + 14, half, 28)
    x, z = np.meshgrid(axis, axis)
    north = np.maximum(z - 1800, 0)
    river = 600 + north * .24 * np.sin(north / 720)
    west = river - 120 - np.clip((-z - 1350) * .78, 0, 1300)
    east = river + 120 + np.clip((-z - 1380) * 1.24, 0, 1280)
    coast = -4260 + 295 * np.cos(x / 530) + 120 * np.sin(x / 225)
    lake = np.hypot((x - 5310) / 1.45, z - 1910) < 640
    island = np.hypot(x - 784, (z + 3108) * 1.2) < 260
    wet = ((x > west) & (x < east) | (z < coast) | lake) & ~island
    ridge = np.hypot((x + 4480) / 1.45, z - 5930)
    hills = np.maximum(0, 1 - ridge / 1620) ** 2 * 390
    hills += np.maximum(0, 1 - np.hypot(x - 5030, z - 5480) / 1380) ** 2 * 175
    height = np.where(wet, 6, 20 + np.round(hills, 1))
    grid = dict(rows=len(axis), cols=len(axis), origin=[-half, -half], cell=28)
    terrain = dict(grid, source_subsampled=1)
    for name, data in [("height", height), ("water_depth", np.maximum(WATER - height, 0))]:
        layer = Grid(**grid)
        layer.values = data
        terrain[name] = layer.to_dict()
    return terrain, height


def rect(x, z, w, h):
    return [[x + i * w / 2, z + j * h / 2] for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def city_blocks():
    buildings = []

    def add(number, title, service, role, asset, x, z, w, h, height, age, *, use="", parent=None):
        buildings.append(dict(
            id=number, name=asset, display_name=dict(text=title, source="custom" if title else "empty"),
            category_id=f"Assets.NAME[{asset}]", category_name=asset, category_locale="en-US",
            service=service, role=role, icls=asset, source_raw=asset,
            footprint=dict(points=rect(x, z, w, h)), geometry_source="dualbay",
            parent_id=parent, child_ids=[102] if number == 101 else [],
            height_m=height, base_elevation_m=20, height_source="dualbay",
            growth_kind="zoned" if use else "placed", growth_use=use,
            build_index=age, growth_initial=age == 0,
        ))

    for number, title, x, z in [
        (9002, "西门站", -1250, 45), (9003, "东门站", 1250, 45), (9004, "北站", 38, 1550),
        (9005, "东湖站", 1250, 1550), (9006, "会展站", 1250, 644),
        (9007, "西郊站", -4000, -1765), (9008, "南站", -2800, -1765), (9009, "南港站", -1600, -1765),
    ]:
        train = number >= 9007
        add(number, title, "PublicTransport", "TRANSIT_STATION", "TrainStation01" if train else "SubwayStation03",
            x, z, 125 if train else 42, 42 if train else 36, 18, 30)
    add(9010, "双湾码头", "PublicTransport", "TRANSIT_STATION", "Harbor01", 2060, -2408, 84, 150, 21, 40)
    for i in range(3):
        add(110 + i, f"港区{i+1}号仓库", "Industrial", "INDUSTRIAL", f"CargoHarborComplexWarehouse0{i+1}",
            2330 + 260 * i, -2310, 145, 180, 14, 40, use="industrial")
    add(101, "北岸大学", "Education", "EDUCATION", "RS_TechUniversity01", -250, 1580, 116, 104, 26, 20)
    add(102, "校史馆", "Education", "EDUCATION", "RS_TechUniversity01_Sub01", -370, 1580, 68, 86, 12, 20, parent=101)
    add(103, "双湾医院", "HealthCare", "HEALTHCARE", "Hospital01", -855, 153, 144, 106, 39, 10)
    add(104, "东岸小楼", "Commercial", "COMMERCIAL", "NA Commercial Low", 1470, 100, 78, 96, 12, 10, use="commercial")
    add(105, "国际航运中心 · Bay Tower", "Office", "OFFICE", "Office High", 1610, 100, 90, 94, 96, 20, use="office")
    for i, x in enumerate((-950, 957)):
        add(106 + i, "双湾书店", "Commercial", "COMMERCIAL", "NA Commercial Low",
            x, -75, 55, 55, 10, 10, use="commercial")
    add(108, "", "Residential", "RESIDENTIAL", "NA Residential Low", -1380, -68, 51, 62, 12, None, use="residential")
    add(109, "古渡公园", "Parks", "PARK_SERVICE", "CityPark01", -550, 133, 220, 140, 6, 0)
    for i in range(24):
        row, col = divmod(i, 6)
        x, z = -725 + col * 96, -68 - row * 172
        add(200 + i, f"老街{i+1}号", "Residential", "RESIDENTIAL", "NA Residential Medium",
            x, z, 66, 74, 12 + i % 5 * 4, 10 * (row + 1), use="residential")
    return buildings


def districts():
    areas, groups = [], []
    for i, (title, x, z) in enumerate([("西岭区", -2125, 2350), ("东湖区", 3125, 2350),
                                        ("老城区", -2125, -1650), ("滨港区", 3125, -1650)], 1):
        areas.append(dict(id=i, name=dict(text=title, source="custom"), kind="DISTRICT", zone_kind="ORDINARY",
                          position=[x, z], boundary=dict(points=rect(x, z, 5250, 4000)), grid_points=[]))
    for number, title, owner, kind, x, z, w, h in [
        (5, "北岸校园", 101, "campus", -290, 1590, 410, 230),
        (6, "双湾港", 9010, "cargo_harbor", 2510, -2360, 1010, 360),
    ]:
        name = dict(text=title, source="custom")
        boundary = dict(points=rect(x, z, w, h))
        areas.append(dict(id=number, name=name, kind="PARK_ZONE", zone_kind=kind, source_raw=kind,
                          owner_building_id=owner, boundary=boundary, grid_points=[], position=[x, z]))
        groups.append(dict(id=f"facility:building:{owner}", kind="university" if kind == "campus" else kind,
                           name=name, semantic_level="FACILITY", anchor=[x, 20, z], boundary=boundary,
                           source_zone_id=number, source_zone_ids=[number], root_building_ids=[owner],
                           member_building_ids=[101, 102] if owner == 101 else [owner]))
    return areas, groups


def satellite(height, networks, buildings):
    """用同一地形、道路和建筑生成易核对方位的合成底图。"""
    def pixel(x, z):
        return ((x + HALF) / 3.5, (HALF - z) / 3.5)

    rgb = np.empty((*height.shape, 3), np.uint8)
    rgb[:] = (144, 165, 117)
    rgb[height > 26] = (91, 130, 92)
    rgb[height > 105] = (69, 103, 74)
    rgb[height < WATER] = (43, 105, 136)
    image = Image.fromarray(rgb[::-1]).resize((SIDE, SIDE), Image.Resampling.BILINEAR)
    draw = ImageDraw.Draw(image)
    for road in networks:
        if road["kind"] == "ROAD" and road["mode"] != "TUNNEL":
            draw.line([pixel(p["x"], p["z"]) for p in road["geometry"]["points"]],
                      (185, 179, 164), width=max(1, round(road["width"] / 3.5)))
    for building in buildings:
        points = building["footprint"]["points"]
        draw.polygon([pixel(p["x"], p["z"]) if isinstance(p, dict) else pixel(*p) for p in points],
                     (204, 195, 170), outline=(85, 79, 75))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def assemble():
    with gzip.open(Path(__file__).with_name("real_parts.json.gz"), "rt", encoding="utf-8") as stream:
        parts = json.load(stream)
    # 两处立交已有 154 段。设为原有设施，避免它们挤占几乎整条成长时间轴。
    for road in parts["networks"]:
        if road["id"] < 11154:
            road.update(build_index=0, growth_initial=True)
    data = build_network(parts["nodes"])
    for key, rows in parts.items():
        data[key].extend(rows)
    data["buildings"].extend(city_blocks())
    data["districts"], facilities = districts()
    terrain, height = landscape()
    counts = {key: len(data[key]) for key in ("nodes", "networks", "buildings", "districts", "stops", "transit_lines", "routes")}
    counts["facility_groups"] = len(facilities)
    data.update(
        schema_version="cmm1.2",
        metadata=dict(origin=dict(game="cs2", exporter="CSLModernMap/DualBay", source_name="双湾市"),
                      exported_at="2026-12-15T00:00:00+08:00", counters=counts,
                      crs="world-meters-y-up; rows=north", anonymized=True, source_path=""),
        sea_level=WATER, terrain=terrain, derived=dict(facility_groups=facilities),
        forests=[], procedural_objects=[], issues=[],
        extensions=dict(map_tile_grid=dict(columns=23, rows=23, tile_size_m=2 * HALF / 23, origin=ORIGIN, source="standard")),
        satellite=dict(world_bounds_xz=[-HALF, -HALF, HALF, HALF], output_size=SIDE),
    )
    return data, satellite(height, data["networks"], data["buildings"])


def main():
    city, image = assemble()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as folder:
        target = Path(folder) / OUTPUT.name
        with ZipFile(target, "w") as archive:
            archive.writestr(ZipInfo("city.json"), json.dumps(city, ensure_ascii=False, allow_nan=False,
                                                               separators=(",", ":")), compress_type=ZIP_DEFLATED)
            archive.writestr(ZipInfo("satellite.png"), image, compress_type=ZIP_STORED)
        target.replace(OUTPUT)
    print(OUTPUT, city["metadata"]["counters"])


if __name__ == "__main__":
    main()
