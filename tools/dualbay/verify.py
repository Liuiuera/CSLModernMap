"""双湾市的日常文件检查。原生窗口和玩家操作另按 README 验证。"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

from PIL import Image, ImageSequence

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "dev/CSLModernMapRenderer"
CITY = ROOT / "outputs/dualbay/双湾市.cmm"
sys.path.insert(0, str(ENGINE))


def cli(*args, error=None):
    cmd = [sys.executable, "-B", "-X", "utf8", ENGINE / "main.py", "cli", *map(str, args), "--json"]
    process = subprocess.run(cmd, stdout=subprocess.PIPE, encoding="utf-8", timeout=60)
    result = json.loads(process.stdout)
    if error:
        assert process.returncode and not result["ok"] and result["error"]["code"] == error, result
        return
    assert process.returncode == 0 and result["ok"] and not result["warnings"], result
    return result["data"]


def check_buildings(before, after):
    with Image.open(before) as visible, Image.open(after) as hidden:
        assert visible.size == hidden.size == (2048, 2048)

        def color(image, x, z):
            # 默认导出 +X 朝上，7 米对应一像素。
            return image.getpixel((round(1024 - z / 7), round(1024 - x / 7)))[:3]

        for x in (2330, 2590, 2850):
            ground = color(visible, x, -2420)
            assert color(visible, x, -2310) != ground == color(hidden, x, -2310), x
        water = color(hidden, 600, -840)
        assert water == color(visible, 600, -840) and water[2] > water[0]
        for x in (-700, 600, 960):
            road = color(hidden, x, 300)
            assert road == color(visible, x, 300) and road != color(hidden, x, 370), x
    print("01  两张 PNG 的仓库、河道、桥和两岸道路符合预期")


def daily(folder):
    from csmodernmap.cmm import load_document
    from csmodernmap.cmm.file_format import MapFileError

    assert cli("check", CITY)["total"] == 0
    before, after = folder / "建筑.png", folder / "隐藏.png"
    cli("export", CITY, "--size", 2048, "-o", before)
    cli("export", CITY, "--size", 2048, "--hide", "building", "-o", after)
    check_buildings(before, after)
    broken = folder / "截断.cmm"
    broken.write_bytes(CITY.read_bytes()[:256])
    try:
        load_document(broken)
    except MapFileError as exc:
        assert exc.code == "invalid_cmm", exc.code
    else:
        raise AssertionError("截断的地图被当成正常归档")
    recovered = load_document(CITY)
    assert recovered.city_name == "双湾市" and len(recovered.buildings) == 64
    print("02  读取器在同一进程拒绝截断文件后重新读入主图。WinUI 需另验")


def catalog():
    from csmodernmap.building_catalog import BuildingCatalog
    from csmodernmap.cmm import load_document

    rows = BuildingCatalog(load_document(CITY)).rows()
    assert len(rows) == 63
    university = next(row for row in rows if row["id"] == 101)
    assert university["memberIds"] == [101, 102] and all(row["id"] != 102 for row in rows)
    print("03  64 栋建筑归并成 63 行，校史馆归入北岸大学")


def exports(folder):
    info = cli("info", CITY)
    assert all(info["features"][key] for key in ("satellite", "traffic", "growth")), info
    assert {r["id"] for r in cli("list", "lines", CITY)["items"]} == set(range(4001, 4007))
    target = folder / "特写.png"
    args = ("export", CITY, "-o", target, "--random", "roads", "--seed", "双湾", "--size", 1024)
    plan = cli(*args, "--dry-run")
    assert not target.exists()
    assert plan["bounds"] == cli(*args)["bounds"]
    original = target.read_bytes()
    cli(*args, error="OUTPUT_EXISTS")
    cli("export", CITY, "-o", target / "无效.png", "--size", 512, error="OUTPUT_WRITE_FAILED")
    assert target.read_bytes() == original
    theme = folder / "深蓝.yaml"
    cli("theme", "save", "modern", "-o", theme, "--set", "water.color=#004488")
    port = folder / "港区.png"
    cli("export", CITY, "-o", port, "--theme", theme, "--rotate", 90,
        "--bounds", 1600, -3200, 3200, -1600, "--size", 1024)
    with Image.open(port) as image:
        assert image.size == (1024, 1024) and image.getpixel((90, 460))[:3] == (0, 68, 136)
    print("06/13/16  固定取景、预演、文件保护、写入失败后重试和主题裁切通过")

    junctions = folder / "立交.png"
    result = cli("export", CITY, "-o", junctions, "--view", "interchanges", "--count", 4, "--tile-size", 512)
    assert result["count"] == 2
    for x in (-3600, 3500):
        assert any(a < x < c and b < 3500 < d for a, b, c, d in result["regions"])
    with Image.open(junctions) as image:
        image.verify()
    rail = folder / "线网"
    cli("export", CITY, "--view", "rmg", "-o", rail)
    lines = json.loads((rail / "manifest.json").read_text(encoding="utf-8"))["lines"]
    assert sorted(line["line_id"] for line in lines) == [4001, 4002, 4005]
    for line in lines:
        assert json.loads((rail / line["file"]).read_text(encoding="utf-8"))["stn_list"]
    gif = folder / "成长.gif"
    cli("export", CITY, "-o", gif, "--rotate", 90, "--size", 512, "--duration-ms", 3000)
    with Image.open(gif) as image:
        assert image.size == (512, 512)
        duration, stages = 0, []
        for frame in ImageSequence.Iterator(image):
            duration += frame.info["duration"]
            pixels = frame.convert("RGB")
            stages.append([pixels.getpixel((round(256+x/28), round(256-z/28)))
                           for x, z in [(-855, 153), (-250, 1580), (-370, 1580), (2330, -2310)]])
        hospital, campus, annex, dock = [
            next(i for i, row in enumerate(stages) if row[k] != stages[0][k]) for k in range(4)]
        assert duration == 3000 and hospital < campus == annex < dock
    print("10/11/12  三个 RMG 工程、成长顺序和两座立交通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exports", action="store_true", help="追加导出专项")
    parser.add_argument("--catalog", action="store_true", help="追加建筑列表和主附楼归并检查")
    args = parser.parse_args()
    if not __debug__:
        parser.error("运行检查时请关闭 Python 优化")
    start = perf_counter()
    with tempfile.TemporaryDirectory() as directory:
        os.environ["CSLMM_USER_DATA_DIR"] = str(Path(directory) / "UserData")
        os.environ["CSLMM_NATIVE_DATA_DIR"] = os.environ["CSLMM_USER_DATA_DIR"]
        daily(Path(directory))
        if args.exports:
            exports(Path(directory))
        if args.catalog:
            catalog()
    print(f"用时 {perf_counter()-start:.1f} 秒")
