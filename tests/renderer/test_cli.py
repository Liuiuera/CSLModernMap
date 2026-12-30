"""Exercise the CLI through its public responses and actual writers."""
import base64
from contextlib import closing
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image, ImageSequence
import pytest

from csmodernmap import cli, gui_render_worker
from csmodernmap.cmm import DocumentSession, load_document
from csmodernmap.engine import document, file_jobs
from csmodernmap.engine.output import Output
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.winui_engine import LoopScheduler

ROOT = Path(__file__).resolve().parents[2]
CITY = ROOT / "tests/fixtures/tiny-city.cmm"
LEGACY = CITY.with_name("tiny-legacy.mmap")
LINES = ROOT / "examples/cli-lines.cmm"


@pytest.fixture
def invoke(capsys):
    def call(*args, status=0):
        code = cli.main([*map(str, args), "--json"])
        captured = capsys.readouterr()
        assert captured.out.count("\n") == 1
        result = json.loads(captured.out)
        assert code == status, (result, captured.err)
        assert result["schemaVersion"] == 1
        assert result["ok"] is (status == 0)
        assert isinstance(result["warnings"], list)
        return result
    return call


def test_help_without_map_or_render_session(invoke, monkeypatch):
    monkeypatch.setattr(GuirBackend, "__init__", lambda *a, **kw: pytest.fail("started renderer for help"))
    assert set(invoke("--help")["data"]["commands"]) == {"info", "list", "check", "export", "theme"}
    options = {a["names"][-1]: a for a in invoke("export", "--help")["data"]["options"]}
    assert options["--size"]["minimum"] == 512 and options["--size"]["maximum"] == 32768
    assert options["--quality"]["formats"] == ["html"]
    assert options["--line"]["repeatable"] and options["--line"]["views"] == ["transit", "rmg"]
    assert options["--view"]["choices"] == ["normal", "transit", "interchanges", "rmg"]
    assert options["--set"]["repeatable"] and options["--growth-stage"]["formats"] == ["png"]
    assert options["--size"]["gifChoices"] == [512, 1024, 2048]
    assert options["--tile-size"]["formats"] == ["png"]
    assert options["--count"]["views"] == ["interchanges"]
    assert options["--seed"]["requires"] == ["--random"]
    assert "Bus" in options["--transit-types"]["values"]
    assert "--compare" not in options and "top" not in options["--random"]["choices"]
    assert options["--output"]["required"]
    assert invoke("--version")["data"]["version"]


def test_source_entry_points_utf8_and_relative_paths(tmp_path):
    path = tmp_path / "测试 地图.cmm"
    path.write_bytes(CITY.read_bytes())
    env = dict(os.environ, PYTHONPATH=str(ROOT / "dev/CSLModernMapRenderer"), PYTHONIOENCODING="ascii")
    for command in (["-m", "csmodernmap.cli"], [str(ROOT / "dev/CSLModernMapRenderer/main.py"), "cli"]):
        result = subprocess.run([sys.executable, "-B", *command, "--json", "info", path.name, "--fields", "name"],
                                cwd=tmp_path, capture_output=True, env=env, timeout=30)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout.decode("utf-8"))["data"] == {"name": "测试城 Test City"}
        assert result.stdout.endswith(b"\n")
    assert path.read_bytes() == CITY.read_bytes()


def test_summary_catalogs_legacy_and_optional_geometry(invoke, monkeypatch):
    data = invoke("info", CITY)["data"]
    assert data["game"] == "cs2" and data["counts"]["buildings"] == 1
    assert data["bounds"][0] == -7168 and data["worldBounds"][0] == -8640
    assert data["features"] == {"traffic": False, "satellite": False, "growth": False}
    assert invoke("info", LEGACY)["data"]["version"] == "legacy-xml"
    legacy = invoke("check", LEGACY)["data"]
    assert legacy["severity"] == {"warn": 1} and legacy["codes"] == {"LEGACY_XML_FORMAT": 1}
    themes = invoke("list", "themes", "--fields", "id")["data"]["items"]
    assert {"id": "urban_white"} in themes
    layers = invoke("list", "layers", "--fields", "id")["data"]["items"]
    assert {"id": "transit"} in layers and {"id": "metro"} not in layers
    assert {"id": "transit"} not in invoke("list", "layers", "--fields", "id", "--view", "transit")["data"]["items"]
    assert "length_m" in invoke("list", "lines", CITY, "--fields", "length_m")["data"]["items"][0]
    monkeypatch.setattr("csmodernmap.engine.transit_data.build_line_catalog",
                        lambda session: pytest.fail("unexpected geometry query"))
    assert invoke("list", "lines", CITY)["data"] == {
        "items": [{"id": 1, "name": "测试公交 1", "type": "Bus", "stops": 2}], "total": 1, "nextOffset": None}
    assert not invoke("list", "lines", CITY, "--offset", 1)["data"]["items"]


def test_map_catalog_filters_and_statistics(tmp_path, invoke):
    city = json.loads(CITY.read_text(encoding="utf-8"))
    city["districts"] = [dict(id=4, name=dict(text="桥西", source="custom"), kind="DISTRICT",
                              zone_kind="DISTRICT", grid_points=[[0, 0], [3, 4], [0, 4]])]
    city["traffic"] = {"segments": [
        {"segmentId": 20, "roadName": "南北桥", "segStats": {"weightedAvgCongestion": 0.92, "totalVehicles": 5}},
        {"segmentId": 10, "roadName": "东西路"},
    ]}
    source = tmp_path / "查询.cmm"
    source.write_text(json.dumps(city), encoding="utf-8")
    assert invoke("info", source, "--fields", "stats")["data"]["stats"] == {
        "roadLevels": {"MAIN": 1, "HIGHWAY": 1}, "buildingServices": {"Residential": 1},
        "transitTypes": {"Bus": 1}, "trafficSegments": 2, "trafficLights": 0}
    district = invoke("list", "districts", source, "--search", "桥", "--fields", "id")["data"]
    assert district["items"] == [{"id": 4}]
    home = invoke("list", "buildings", source, "--id", 100, "--search", "test home")["data"]
    assert home["items"][0]["category"] == "residential"
    roads = invoke("list", "roads", source, "--search", "桥", "--limit", 1, "--fields", "id,level")["data"]
    assert roads == {"items": [{"id": 20, "level": "HIGHWAY"}], "total": 1, "nextOffset": None}
    first = invoke("list", "traffic", source, "--limit", 1)["data"]
    assert first["items"][0]["id"] == 10 and first["items"][0]["congestion"] is None
    second = invoke("list", "traffic", source, "--offset", first["nextOffset"])["data"]
    assert second["items"][0]["congestion"] == 0.92 and second["items"][0]["vehicles"] == 5
    assert not invoke("list", "traffic", CITY)["data"]["items"]
    lines = invoke("list", "lines", LINES, "--id", 8, "--fields", "id,color")["data"]
    assert lines["items"] == [{"id": 8, "color": [19, 112, 201, 255]}]


def test_theme_field_discovery_save_and_render(invoke, tmp_path):
    for preset in invoke("list", "themes")["data"]["items"]:
        fields = invoke("theme", "get", preset["id"])["data"]["fields"]
        assert all(not spec["hidden"] and "*" not in path for path, spec in fields.items())
        assert fields["labels.road.size"]["unit"] == "px"
    font = invoke("list", "fonts", "--limit", 1)["data"]["items"][0]["id"]
    assert invoke("list", "fonts", "--search", font)["data"]["total"] >= 1
    theme = tmp_path / "湖畔.yaml"
    args = ["theme", "save", "modern", "-o", theme, "--set", "name=湖畔", "--set", "water.color=#00AA77",
            "--set", f"labels.road.font={font}", "--set", "labels.road.size=16"]
    assert invoke(*args, "--dry-run")["data"]["status"] == "planned" and not theme.exists()
    assert invoke(*args)["data"]["bytes"] == theme.stat().st_size
    before = theme.read_bytes()
    road = invoke("theme", "get", theme, "--section", "labels.road")["data"]["fields"]
    assert all(key.startswith("labels.road.") for key in road)
    assert road["labels.road.size"]["value"] == 16 and road["labels.road.font"]["value"] == font
    assert invoke(*args, status=4)["error"]["code"] == "OUTPUT_EXISTS"
    same = invoke("theme", "save", theme, "-o", theme, "--overwrite", status=4)
    assert same["error"]["code"] == "INPUT_IS_OUTPUT"
    png = tmp_path / "湖畔.png"
    result = invoke("export", LINES, "-o", png, "--size", 512, "--theme", theme, "--set", "canvas.background=#FF0000")
    assert result["data"]["themeOverrides"] == {"canvas.background": "#FF0000"}
    with Image.open(png) as image:
        assert image.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
    assert theme.read_bytes() == before
    assert invoke("theme", "get", "modern", "--section", "name")["data"]["name"] != "湖畔"


def test_theme_uses_declared_limits_and_roundtrips(invoke, tmp_path):
    fields = {"built_area.buffer_meters": 59.0, "transports.label.swatch_width": 133,
              "transports.label.margin": 71}
    target = tmp_path / "limits.yaml"
    updates = [arg for key, value in fields.items() for arg in ("--set", f"{key}={value}")]
    invoke("theme", "save", "modern", "-o", target, *updates)
    saved = invoke("theme", "get", target)["data"]["fields"]
    for key, value in fields.items():
        assert saved[key]["value"] == value
        assert "high" not in saved[key] and "hint" not in saved[key]
    assert saved["roads.opacity"]["high"] == 1
    assert saved["labels.road.size"]["low"] == 0
    assert saved["roads.highway.footprint_scale"]["exclusiveMinimum"] == 0
    assert "high" not in saved["roads.highway.footprint_scale"]
    result = invoke("theme", "get", target, "--set", "roads.opacity=1.1", status=2)
    assert result["error"]["code"] == "INVALID_THEME_VALUE"


def test_theme_fields_follow_array_and_alpha_changes(invoke):
    fields = invoke("theme", "get", "modern", "--set", 'transports.enabled=["Metro"]',
                    "--set", "water.color=#00AA7744")["data"]["fields"]
    assert fields["transports.enabled.0"]["value"] == "Metro"
    assert "transports.enabled.1" not in fields
    assert fields["water.color"]["alpha"]


def test_preset_is_read_once_per_command(invoke, monkeypatch, tmp_path):
    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        if path.suffix == ".yaml" and path.parent.name == "styles":
            opened.append(path.stem)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    invoke("list", "layers")
    assert opened == []
    invoke("theme", "get", "modern", "--set", "water.color=#223344")
    assert opened == ["modern"]
    invoke("export", LINES, "-o", tmp_path / "test.png", "--theme", "urban_white", "--dry-run")
    assert opened == ["modern", "urban_white"]


@pytest.mark.parametrize("value", ["2026-01-01", "!!binary Zm9v", ".nan", "{1: value}", "&a [*a]"])
def test_non_json_yaml_values_are_input_errors(invoke, tmp_path, value):
    source = tmp_path / "invalid.yaml"
    source.write_text(f"size_contract: pixel-v2\nwater:\n  extra: {value}\n", encoding="utf-8")
    result = invoke("theme", "get", source, status=3)
    assert result["error"]["code"] == "INVALID_THEME"


def test_bad_theme_cannot_replace_output(invoke, tmp_path):
    bad = tmp_path / "bad.yml"
    bad.write_text("not_a_theme: true", encoding="utf-8")
    target = tmp_path / "original.yml"
    target.write_text("original", encoding="utf-8")
    result = invoke("theme", "save", bad, "-o", target, "--overwrite", status=3)
    assert result["error"]["code"] == "INVALID_THEME"
    assert target.read_bytes() == b"original"


def test_growth_stage_and_animation(invoke, tmp_path):
    frames = []
    for stage in (0, 100):
        target = tmp_path / f"{stage}.png"
        data = invoke("export", LINES, "-o", target, "--size", 512, "--growth-stage", stage)["data"]
        assert data["growthStage"] == stage
        with Image.open(target) as image:
            frames.append(image.convert("RGB").tobytes())
    assert frames[0] != frames[1]
    gif = tmp_path / "建设.gif"
    data = invoke("export", LINES, "-o", gif, "--size", 512, "--duration-ms", 500)["data"]
    assert (data["growthStart"], data["growthEnd"], data["durationMs"]) == (0, 100, 500)
    with Image.open(gif) as image:
        assert image.size == (512, 512) and image.n_frames > 1
        assert sum(frame.info["duration"] for frame in ImageSequence.Iterator(image)) == 500


def test_rmg_preflight_matches_written_projects(invoke, tmp_path):
    city = json.loads(LINES.read_text(encoding="utf-8"))
    for row in city["stops"] + city["transit_lines"]:
        row["kind"] = "METRO"
    source = tmp_path / "地铁.cmm"
    source.write_text(json.dumps(city), encoding="utf-8")
    root = tmp_path / "轨道"
    args = ["export", source, "--view", "rmg", "-o", root, "--line", 8]
    plan = invoke(*args, "--dry-run")["data"]
    assert not root.exists() and plan["lineIds"] == [8]
    result = invoke(*args)["data"]
    assert result["files"] == plan["files"] and result["bytes"] == sum(p.stat().st_size for p in root.iterdir())
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    line, = manifest["lines"]
    assert line["line_id"] == 8
    project = root / line["file"]
    before = project.read_bytes()
    assert json.loads(before)["stn_list"]
    assert invoke(*args, status=4)["error"]["code"] == "INVALID_TARGET" and project.read_bytes() == before


def test_check_keeps_error_totals_across_pages(tmp_path, invoke):
    city = json.loads(CITY.read_text(encoding="utf-8"))
    city["routes"][0]["stop_ids"] = [999, 888]
    source = tmp_path / "broken.cmm"
    source.write_text(json.dumps(city), encoding="utf-8")
    for offset in (0, 1):
        response = invoke("check", source, "--offset", offset, "--limit", 1, status=3)
        assert response["error"]["code"] == "INVALID_MAP"
        data = response["data"]
        assert data["severity"] == {"error": 2} and data["codes"] == {"DANGLING_REF": 2}
        assert data["nextOffset"] == (1 if not offset else None)
        assert len(data["items"]) == 1 and data["items"][0]["refs"]
    source.write_bytes(b"not a map")
    assert invoke("info", source, status=3)["error"]["code"] == "INVALID_MAP"


@pytest.mark.parametrize("args,status,code", [
    (["info"], 2, "INVALID_ARGUMENT"),
    (["theme", "get", "modern", "--section", "unknown"], 2, "UNKNOWN_THEME_FIELD"),
    (["theme", "get", "modern", "--set", "water.color=red"], 2, "INVALID_THEME_VALUE"),
    (["theme", "get", "modern", "--set", "labels.road.size=-1"], 2, "INVALID_THEME_VALUE"),
    (["theme", "get", "modern", "--set", "labels.road.size=true"], 2, "INVALID_THEME_VALUE"),
    (["theme", "get", "modern", "--set", "buildings.category_colors.commercial.enabled=1"], 2, "INVALID_THEME_VALUE"),
    (["theme", "get", "modern", "--set", "transports.enabled.0=Bad"], 2, "INVALID_THEME_VALUE"),
    (["theme", "get", "modern", "--set", 'transports.enabled=["Metro"]', "--set", "transports.enabled.0=Bus"],
     2, "THEME_FIELD_CONFLICT"),
    (["export", CITY, "-o", "a.png", "--set", "water.bad=1"], 2, "UNKNOWN_THEME_FIELD"),
    (["info", CITY, "--fields", "name,missing"], 2, "UNKNOWN_FIELD"),
    (["list", "lines", CITY, "--limit", 201], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.html", "--size", 1024], 2, "OPTION_NOT_APPLICABLE"),
    (["export", CITY, "-o", "a.png", "--quality", "fine"], 2, "OPTION_NOT_APPLICABLE"),
    (["export", CITY, "-o", "a.png", "--line", 1], 2, "OPTION_NOT_APPLICABLE"),
    (["export", LINES, "-o", "a.png", "--random", "buildings"], 3, "FEATURE_UNAVAILABLE"),
    (["export", LINES, "-o", "a.png", "--random", "roads", "--bounds", 0, 0, 1, 1], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--seed", 42], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--watermark-text", " "], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--watermark-text", "A", "--hide", "watermark"], 2, "LAYER_CONFLICT"),
    (["export", LINES, "-o", "a.png", "--transit-mask", 0], 2, "OPTION_NOT_APPLICABLE"),
    (["export", LINES, "-o", "a.png", "--view", "transit", "--transit-mask", "nan"], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--view", "transit", "--transit-types", "Bad"], 2, "UNKNOWN_TRANSIT_TYPE"),
    (["export", LINES, "-o", "a.png", "--view", "transit", "--transit-types", "Metro"], 3, "FEATURE_UNAVAILABLE"),
    (["export", LINES, "-o", "a.png", "--view", "transit", "--line", 1, "--transit-types", "Metro"], 2, "LINE_TYPE_CONFLICT"),
    (["export", LINES, "-o", "a.png", "--tile-size", 512], 2, "OPTION_NOT_APPLICABLE"),
    (["export", LINES, "-o", "a.html", "--view", "interchanges"], 2, "INVALID_FORMAT"),
    (["export", LINES, "-o", "a.png", "--view", "interchanges", "--count", 25], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--view", "interchanges", "--tile-size", 255], 2, "INVALID_ARGUMENT"),
    (["export", LINES, "-o", "a.png", "--view", "interchanges", "--size", 512], 2, "OPTION_NOT_APPLICABLE"),
    (["export", LINES, "-o", "a.png", "--view", "interchanges", "--random", "roads"], 2, "OPTION_NOT_APPLICABLE"),
    (["export", LINES, "-o", "a.png", "--view", "interchanges"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "a.png", "--theme", "unknown"], 2, "UNKNOWN_THEME"),
    (["export", CITY, "-o", "a.png", "--size", 32769], 2, "INVALID_SIZE"),
    (["export", CITY, "-o", "a.png", "--element-scale", "nan"], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.png", "--bounds", 9000, 0, 10000, 2], 2, "INVALID_BOUNDS"),
    (["export", CITY, "-o", "a.png", "--show", "road", "--hide", "road"], 2, "LAYER_CONFLICT"),
    (["export", CITY, "-o", "a.png", "--show", "metro"], 2, "UNKNOWN_LAYER"),
    (["export", CITY, "-o", "a.png", "--show", "satellite"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "a.png", "--show", "traffic"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "a.png", "--view", "transit", "--line", 1, "--line", 2], 3, "LINE_NOT_FOUND"),
    (["export", LEGACY, "-o", "a.png", "--view", "transit"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "a.bmp"], 2, "INVALID_FORMAT"),
    (["export", CITY, "-o", "a.gif"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "a.gif", "--size", 768], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.gif", "--duration-ms", 1234], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.gif", "--growth-start", 90, "--growth-end", 50], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.html", "--growth-stage", 50], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.png", "--growth-stage", 101], 2, "INVALID_ARGUMENT"),
    (["export", CITY, "-o", "a.png", "--growth-stage", 50], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "folder", "--view", "rmg"], 3, "FEATURE_UNAVAILABLE"),
    (["export", CITY, "-o", "folder", "--view", "rmg", "--line", 1], 2, "LINE_TYPE_CONFLICT"),
    (["export", CITY, "-o", "folder", "--view", "rmg", "--theme", "modern"], 2, "OPTION_NOT_APPLICABLE"),
    (["export", CITY, "-o", "folder", "--view", "rmg", "--overwrite"], 2, "OPTION_NOT_APPLICABLE"),
])
def test_errors(args, status, code, invoke, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    result = invoke(*args, status=status)
    assert result["error"]["code"] == code
    assert not list(tmp_path.iterdir())


def test_dry_run_skips_writers_and_preferences(invoke, monkeypatch, tmp_path):
    def forbidden(*a, **kw):
        pytest.fail("preflight entered a side effect")
    monkeypatch.setattr(file_jobs, "image_job", forbidden)
    monkeypatch.setattr(file_jobs, "web_job", forbidden)
    monkeypatch.setattr("csmodernmap.cli.export.check_viewer", lambda: None)
    monkeypatch.setattr("csmodernmap.engine.settings.settings_store.read_settings", forbidden)
    monkeypatch.setattr("csmodernmap.engine.render_inputs._attach_satellite", forbidden)
    monkeypatch.setattr("csmodernmap.theme_migration.migrate", forbidden)
    for suffix in ("html", "png"):
        target = tmp_path / "new" / ("city." + suffix)
        result = invoke("export", CITY, "-o", target, "--view", "transit", "--line", 1, "--dry-run",
                        "--theme", "urban_white", "--bounds", -9000, -500, 200, 500)
        data = result["data"]
        assert data["status"] == "planned" and "bytes" not in data
        assert data["bounds"] == [-8640, -500, 200, 500] and data["lineIds"] == [1]
        assert any("裁剪" in w for w in result["warnings"])
        if suffix == "html":
            assert data["quality"] == "standard" and "width" not in data
        else:
            assert data["height"] == 4096 and data["elementScale"] == 1
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("view", ["normal", "transit"])
def test_png_matches_desktop_snapshot(view, invoke, tmp_path):
    target = tmp_path / "图片 文件" / "测试.PNG"
    args = ["export", CITY, "-o", target, "--view", view, "--theme", "urban_white",
            "--size", 512, "--bounds", -240, -160, 240, 160, "--rotate", 90, "--hide", "building"]
    if view == "transit":
        args.extend(["--line", 1])
    planned = invoke(*args, "--dry-run")["data"]
    actual = invoke(*args)["data"]
    assert actual == dict(planned, status="written", bytes=target.stat().st_size)
    assert actual["elementScale"] == 0.125 and "building" not in actual["layers"]
    assert not (tmp_path / "UserData").exists()
    with closing(GuirBackend(LoopScheduler(), settings_dir=tmp_path / "desktop")) as desktop:
        doc = load_document(CITY)
        document.set_session(desktop, str(CITY), DocumentSession(doc), document.city_info(doc))
        desktop.reset_region_selection()
        desktop.set_rotation(90, persist=False)
        desktop.set_theme("urban_white", persist=False)
        desktop.set_layer_visibility("building", False)
        if view == "transit":
            desktop.update_transit_options(False, {"line_ids": [1], "types": ["Bus"]})
        job, _, _ = Output(desktop, lambda: 1, None).capture(ContextMode(view), "PNG", {
            "region": {"bounds": [-240, -160, 240, 160], "source": "custom"}, "output": {"size": 512}})
        render = gui_render_worker.run_transit_task if view == "transit" else gui_render_worker.run_render_task
        expected = render(job, session=desktop.session)["image"]
        with Image.open(target) as image:
            assert image.size == (actual["width"], actual["height"]) == (512, 341)
            assert image.tobytes() == expected.tobytes()


def test_guide_line_selection_changes_the_image(invoke, tmp_path):
    assert invoke("check", LINES)["data"]["total"] == 0
    assert invoke("list", "lines", LINES, "--fields", "id,name,type", "--limit", 1)["data"] == {
        "items": [{"id": 1, "name": "测试公交 1", "type": "Bus"}], "total": 2, "nextOffset": 1}
    colors = {line["id"]: tuple(line["user_color"][:3])
              for line in json.loads(LINES.read_text(encoding="utf-8"))["transit_lines"]}
    for line in colors:
        target = tmp_path / f"line-{line}.png"
        data = invoke("export", LINES, "-o", target, "--size", 512, "--element-scale", 1,
                      "--view", "transit", "--line", line, "--theme", "urban_white")["data"]
        assert data["lineIds"] == [line] and data["elementScale"] == 1
        with Image.open(target) as image:
            pixels = {color for _, color in image.convert("RGB").getcolors(image.width * image.height)}
        assert pixels.intersection(colors.values()) == {colors[line]}


@pytest.mark.parametrize("view,theme,alternate_dark", [("normal", "modern_dark", False),
                                                       ("transit", "modern", True),
                                                       ("normal", "satellite", None)])
def test_html_scene(view, theme, alternate_dark, invoke, tmp_path):
    if not (ROOT / "dev/CSLModernMapRenderer/viewer/dist/index.html").exists():
        pytest.skip("build viewer assets first")
    target = tmp_path / "离线.html"
    args = ["export", LINES, "-o", target, "--view", view, "--theme", theme, "--quality", "fine", "--rotate", 270,
            "--bounds", -5400, -4800, 5400, 4800, "--hide", "road", "--watermark-text", "示例城",
            "--set", "water.color=#00AA77", "--set", "labels.road.size=16"]
    if view == "transit":
        args.extend(["--line", 1, "--transit-types", "Bus", "--transit-mask", 0.37])
    result = invoke(*args)["data"]
    assert result["bytes"] == target.stat().st_size and result["quality"] == "fine"
    text = target.read_text(encoding="utf-8")
    scene, _ = json.JSONDecoder().raw_decode(text.split("<script>window.__CSL_SCENE__=", 1)[1])
    manifest = scene["manifest"]
    assert manifest["completion"] == "complete"
    assert manifest["theme"]["water"]["fill"] == "#00AA77" and manifest["theme"]["label"]["size"] == 16
    assert manifest["rotation"] == 270 and manifest["htmlQuality"] == "fine"
    assert manifest["exportRegion"] == result["bounds"]
    assert manifest["layers"]["watermark"] and manifest["theme"]["watermark"]["text"] == "示例城"
    assert not manifest["layers"]["road"]
    assert manifest["view"]["mode"] == ("map" if view == "normal" else "transit")
    if alternate_dark is None:
        assert "pairedTheme" not in scene
    else:
        alternate = scene["pairedTheme"]
        assert alternate["dark"] is alternate_dark
        assert alternate["manifest"]["theme"]["water"]["fill"] != manifest["theme"]["water"]["fill"]
        assert alternate["manifest"]["theme"]["watermark"]["text"] == "示例城"
        assert alternate["manifest"]["view"] == manifest["view"]
        assert alternate["manifest"]["sceneId"] == manifest["sceneId"]
        for key in ("roads.geojson", "navigation.json"):
            assert key in scene["embedded"]["sources"] and key not in alternate["embedded"]["sources"]
    if view == "transit":
        assert manifest["view"]["options"]["line_ids"] == [1]
        assert manifest["view"]["options"]["types"] == ["Bus"]
        assert manifest["view"]["options"]["transit_mask"] == 0.37
        packed = scene["embedded"]["sources"]["transit.geojson"]["gzip"]
        features = json.loads(gzip.decompress(base64.b64decode(packed)))["features"]
        assert any(f["properties"]["lineId"] == 1 and f["geometry"]["coordinates"] for f in features)
    assert not (tmp_path / "UserData").exists()


def test_random_region_replays_seed_or_bounds(invoke, tmp_path):
    target = tmp_path / "特写.png"
    job = ["export", LINES, "-o", target, "--size", 512, "--random", "roads"]
    plan = invoke(*job, "--dry-run")["data"]
    assert not target.exists() and plan["scene"] == "roads" and plan["seed"]
    with closing(GuirBackend(None, persistent=False)) as backend:
        session = DocumentSession(load_document(LINES))
        document.set_session(backend, str(LINES), session, document.city_info(session.document))
        assert list(backend.pick_random_preview_region(scene="roads", seed=plan["seed"])) == plan["bounds"]
    assert invoke(*job, "--seed", plan["seed"])["data"]["bounds"] == plan["bounds"]
    replay = tmp_path / "复现.png"
    invoke("export", LINES, "-o", replay, "--size", 512, "--bounds", *plan["bounds"])
    with Image.open(target) as a, Image.open(replay) as b:
        assert a.tobytes() == b.tobytes()


def test_interchange_mosaic_selects_once_and_matches_plan(invoke, tmp_path, monkeypatch):
    from csmodernmap import interchanges

    city = tmp_path / "互通.cmm"
    raw = json.loads(LINES.read_text(encoding="utf-8"))
    raw.update(nodes=[], networks=[], routes=[], stops=[], transit_lines=[])
    # 每组四个汇聚点，间距足够小，两个簇之间不相交。
    for offset in (-1500, 1500):
        start = len(raw["nodes"]) + 1
        points = [[offset + x, 0, z] for x in (-80, 80) for z in (-80, 80)]
        for i, point in enumerate(points):
            raw["nodes"].append(dict(id=start + i, pos=point))
            for j in range(i):
                raw["networks"].append(dict(id=len(raw["networks"]) + 1, kind="ROAD", level="HIGHWAY",
                                            start_id=start + j, end_id=start + i, width=24,
                                            geometry=[points[j], point]))
    city.write_text(json.dumps(raw), encoding="utf-8")
    target = tmp_path / "new" / "立交.png"
    catalog = invoke("list", "layers", "--view", "interchanges")["data"]["items"]
    assert all(row["formats"] == ["png"] and row["default"] for row in catalog)
    assert {row["id"] for row in catalog} == {"terrain", "water", "road", "building", "label", "poi"}
    job = ["export", city, "-o", target, "--view", "interchanges", "--tile-size", 256, "--hide", "label"]
    plan = invoke(*job, "--dry-run")["data"]
    assert plan["count"] == 2 and plan["columns"] == 2 and not target.parent.exists()
    assert not {"label", "poi", "watermark"}.intersection(plan["layers"])
    assert invoke(*job, "--count", 1, "--dry-run")["data"]["regions"] == plan["regions"][:1]
    detect = interchanges.detect_interchanges
    calls = []

    def track(*args, **kwargs):
        calls.append(1)
        return detect(*args, **kwargs)

    monkeypatch.setattr(interchanges, "detect_interchanges", track)
    result = invoke(*job)["data"]
    assert len(calls) == 1 and result["regions"] == plan["regions"]
    assert result["bytes"] == target.stat().st_size
    with Image.open(target) as image:
        assert image.size == (plan["width"], plan["height"]) == (530, 268)
        assert len(image.getcolors(1 << 20)) > 2


def test_filter_and_mask_change_png(invoke, tmp_path):
    raw = json.loads(LINES.read_text(encoding="utf-8"))
    raw["transit_lines"][1]["kind"] = "TROLLEYBUS"
    city = tmp_path / "混合.cmm"
    city.write_text(json.dumps(raw), encoding="utf-8")
    job = ["export", city, "--view", "transit", "--size", 512, "--element-scale", 1]
    images = []
    for i, (kinds, mask) in enumerate([("bus,Metro", 0), ("Bus", 1), ("Bus,Trolleybus", 1)]):
        target = tmp_path / f"map-{i}.png"
        result = invoke(*job, "-o", target, "--transit-types", kinds, "--transit-mask", mask)
        assert result["data"]["transitMask"] == mask
        assert result["data"]["transitTypes"] == (["Bus"] if i < 2 else ["Bus", "Trolleybus"])
        assert bool(result["warnings"]) == (i == 0)
        with Image.open(target) as image:
            images.append(image.convert("RGB").tobytes())
    assert images[0] != images[1] != images[2]


def test_missing_viewer_assets(invoke, monkeypatch, tmp_path):
    monkeypatch.setattr("csmodernmap._paths.resource_dir", lambda name: tmp_path)
    result = invoke("export", CITY, "-o", tmp_path / "a.html", "--dry-run", status=5)
    assert result["error"]["code"] == "VIEWER_ASSETS_MISSING"


def test_html_writer_reports_missing_assets_without_replacing_file(invoke, tmp_path, monkeypatch):
    monkeypatch.setattr("csmodernmap.web_export_v2.resource_dir", lambda name: tmp_path)
    target = tmp_path / "keep.html"
    target.write_bytes(b"existing")
    result = invoke("export", CITY, "-o", target, "--overwrite", status=5)
    assert result["error"]["code"] == "VIEWER_ASSETS_MISSING"
    assert target.read_bytes() == b"existing"


def test_collision_overwrite_and_input_protection(tmp_path, invoke, monkeypatch):
    source = tmp_path / "copy.cmm"
    source.write_bytes(CITY.read_bytes())
    target = tmp_path / "map.png"
    target.hardlink_to(source)
    args = ["export", source, "-o", target, "--size", 512]
    assert invoke(*args, "--overwrite", status=4)["error"]["code"] == "INPUT_IS_OUTPUT"
    target.unlink()
    from csmodernmap.cli import export
    original = export.export_png

    def concurrent_write(image, path):
        target.write_bytes(b"newer")
        return original(image, path)

    monkeypatch.setattr(export, "export_png", concurrent_write)
    assert invoke(*args, status=4)["error"]["code"] == "OUTPUT_EXISTS"
    assert invoke(*args, "--dry-run", status=4)["error"]["code"] == "OUTPUT_EXISTS"
    assert target.read_bytes() == b"newer"
    assert invoke(*args, "--overwrite")["data"]["status"] == "written"
    assert target.read_bytes().startswith(b"\x89PNG") and source.read_bytes() == CITY.read_bytes()
    assert not list(tmp_path.glob(".csl-*"))


@pytest.mark.parametrize("exc,status", [(KeyboardInterrupt, 130), (RuntimeError, 5), (OSError, 4)])
def test_failed_delivery_preserves_old_file(invoke, monkeypatch, tmp_path, exc, status):
    target = tmp_path / "old.png"
    target.write_bytes(b"previous")

    def interrupt(image, path):
        Path(path).write_bytes(b"partial")
        raise exc()

    monkeypatch.setattr("csmodernmap.cli.export.export_png", interrupt)
    invoke("export", CITY, "-o", target, "--size", 512, "--overwrite", status=status)
    assert target.read_bytes() == b"previous" and not list(tmp_path.glob(".csl-*"))


def test_random_region_rejects_retired_ranking(invoke, tmp_path):
    target = tmp_path / "retired.png"
    result = invoke("export", LINES, "-o", target, "--random", "top", status=2)
    assert result["error"]["code"] == "INVALID_ARGUMENT"
    assert not target.exists()


def test_line_length_only_resolves_geometry_for_requested_page(invoke, monkeypatch):
    from unittest.mock import Mock
    from csmodernmap.services.transit import geometry

    resolve = Mock(wraps=geometry.resolve_route_geometry)
    monkeypatch.setattr(geometry, "resolve_route_geometry", resolve)
    page = invoke("list", "lines", LINES, "--fields", "id,length_m", "--limit", 1)["data"]
    assert page["total"] > 1
    assert [call.args[1].id for call in resolve.call_args_list] == [page["items"][0]["id"]]
    assert page["items"][0]["length_m"] > 0
