"""在双湾市上修改、独立回读并还原正式引擎暴露的选项。"""
import json
from pathlib import Path
import sys
from urllib.parse import urljoin, urlsplit
from urllib.request import urlopen

from PIL import Image

# 输出和密度的枚举取自生产定义，所有读写仍走 RPC。
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"))
from csmodernmap.export_region import OUTPUT_ROTATIONS
from csmodernmap.output_profiles import HTML_QUALITY_PRESETS
from csmodernmap.poi_profiles import DENSITY_TIERS


def _other(value, spec, fonts=()):
    kind = spec["kind"]
    if kind == "toggle":
        return not value
    if kind == "color":
        return "#236487" if value != "#236487" else "#405623"
    if kind == "number":
        if spec.get("key", "").endswith(".opacity"):
            # 透明度按 8 位存储，20% 和 40% 都能精确回读。
            return 20 if value != 20 else 40
        if spec["high"] <= 1:
            return 0.5 if value != 0.5 else 0.75
        return value + 1 if value + 1 <= spec["high"] else value - 1
    if kind in ("font", "choice"):
        choices = fonts if kind == "font" else spec["choices"]
        for item in choices:
            candidate = item["value"] if isinstance(item, dict) else item
            if candidate != value:
                return candidate
    raise ValueError(f"没有可选的替换值 {spec}")


def _check(group, expected, actual):
    for key, value in expected.items():
        assert actual[key] == value, (group, key, value, actual[key])


def _layers(e):
    before = e.snapshot()
    for group, method in (("layers", "setLayerVisibility"), ("labelChildren", "setLabelChild")):
        for key, old in before[group].items():
            for value in (not old, old):
                e.call(method, key=key, enabled=value)
                assert e.snapshot()[group][key] is value, (group, key, value)
            e.record(group, key, original=old)
    for key, method in (("showDecorativePois", "setDecorativePoiVisibility"),
                        ("previewOutsideTerrain", "setPreviewOutsideTerrain")):
        if key == "previewOutsideTerrain" and not before["outsideTerrainAvailable"]:
            try:
                e.call(method, enabled=True)
            except RuntimeError as error:
                assert str(error).startswith(f"{method} ValueError "), error
            else:
                raise AssertionError("主图没有外围地形，却能打开外围预览")
            assert not e.snapshot()[key]
            e.record("layers", key, unavailable=True)
            continue
        for value in (not before[key], before[key]):
            e.call(method, enabled=value)
            assert e.snapshot()[key] is value, (key, value)
        e.record("layers", key)
    _check("layers", {k: before[k] for k in ("layers", "labelChildren", "poiVisibility")}, e.snapshot())


def _selection(e):
    for group, key in (("parks", "park_ids"), ("districts", "district_ids")):
        old = e.call("getRegionCatalog")[key]
        assert old, group
        for ids in (old[1:], old):
            e.call("setRegionSelection", group=group, ids=ids)
            assert e.call("getRegionCatalog")[key] == ids
        e.record("selection", group, excluded=old[0])

    def facilities():
        return [row["id"] for row in e.call("getFacilityCatalog")["facilities"] if row["enabled"]]

    old = facilities()
    assert old
    for ids in (old[1:], old):
        e.call("setFacilitySelection", ids=ids)
        assert facilities() == ids
    e.record("selection", "facilities", excluded=old[0])


def _text(e, target):
    state = e.snapshot()
    before = e.call("getTextIconSettings", target=target)
    fields = {k: _other(v, state["fieldSchema"][k], state["fonts"]) for k, v in before["fields"].items()}
    visibility = {k: {name: not v for name, v in row.items()} for k, row in before["visibility"].items()}
    changed = dict(fields=fields, visibility=visibility)
    if target == "normal":
        changed["enabled"] = not before["enabled"]
    else:
        schema = e.call("getTransitSchema")
        changed["options"] = {k: _other(v, schema[k]) for k, v in before["options"].items()}
    current = before
    for edits in (changed, {k: before[k] for k in changed}):
        # 修改预设会创建个人主题，恢复时用新打开的设置页身份。
        e.call("setTextIconSettings", theme=current["theme"], target=target, **edits)
        current = e.call("getTextIconSettings", target=target)
        _check(target, edits, current)
    e.record("textIcons", target, fields=list(fields), options=list(changed.get("options", {})),
             visibility=list(visibility))


def _leaves(profile, prefix=""):
    for key, value in profile.items():
        if isinstance(value, dict):
            yield from _leaves(value, prefix + key + ".")
        else:
            yield prefix + key, value


def _poi(e, side, view):
    def read():
        return dict(_leaves(e.call("getPoiPolicy", side=side, view=view)["profile"]))

    old = read()
    new = {}
    for key, value in old.items():
        if key == "density_tier":
            new[key] = "dense" if value != "dense" else "sparse"
        elif isinstance(value, bool):
            new[key] = not value
        else:
            new[key] = 0.5 if key == "children_min_zoom" else value + 1
    for changes in (new, old):
        e.call("setPoiPolicy", side=side, view=view, changes=changes)
        _check((side, view), changes, read())
        if side == "png":
            profile = e.call("getExportProfile", context=view)["poiProfile"]
            _check((side, view), changes, dict(_leaves(profile)))
    for tier in (*DENSITY_TIERS, old["density_tier"]):
        e.call("setPoiPolicy", side=side, view=view, changes={"density_tier": tier})
        assert read()["density_tier"] == tier
    e.record("poi", f"{view}.{side}", fields=list(new), density=DENSITY_TIERS)


VIEWS = {"map": "mapTransitOptions", "transit": "transitOptions", "metro": "metroOptions"}


def _transport(e, context):
    flags = dict(map=context == "map", metro=context == "metro")
    before = e.snapshot()
    schema = e.call("getTransitSchema", **flags)
    old, changed = {}, {}
    for key, spec in schema.items():
        old[key] = value = spec["value"]
        if spec["kind"] == "object":
            changed[key] = {k: not v if isinstance(v, bool) else 0.5 for k, v in value.items()}
        elif key == "ordinary_pois":
            changed[key] = "dim" if value != "dim" else "visible"
        else:
            changed[key] = _other(value, spec)
    for values in (changed, old):
        edits = [dict(key=k, value=v) for k, v in values.items()]
        result = e.call("setTransitSettings", context=context, edits=edits)
        assert not result["contextWriteWarnings"], result["contextWriteWarnings"]
        state = e.snapshot()
        for view, name in VIEWS.items():
            _check(view, values if view == context else before[name], state[name])
    choices = {k: s["choices"] for k, s in schema.items() if s["choices"]}
    if "ordinary_pois" in schema:
        choices["ordinary_pois"] = ["hidden", "dim", "visible"]
    for key, options in choices.items():
        for value in (*options, old[key]):
            e.call("setTransitOption", key=key, value=value, **flags)
            assert e.snapshot()[VIEWS[context]][key] == value, (context, key, value)
    e.record("transport", context, fields=list(dict(_leaves(changed))), choices=choices)
    _lines(e, context, flags, before)


def _lines(e, context, flags, before):
    catalog = e.call("getTransitLines", **flags)
    types = set(before[VIEWS[context]]["types"])
    for item in before["transitTypes"]:
        kind = item["key"]
        problem = None
        for enabled in (kind not in types, kind in types):
            reply = e.call("setTransitType", context=context != "map", metro=flags["metro"], key=kind, enabled=enabled)
            actual = set(e.snapshot()[VIEWS[context]]["types"])
            if actual != (types | {kind} if enabled else types - {kind}):
                problem = f"设为 {enabled}，写入响应为 {kind in reply['types']}，快照回读为 {kind in actual}"
            elif enabled:
                for row in catalog["lines"]:
                    if row["type"] == kind:
                        _single_line(e, context, flags, row, catalog["lineIds"])
        assert actual == types, (context, kind, "未复原")
        assert e.snapshot()["lineSelection"] == before["lineSelection"]
        if problem:
            e.fail("types", f"{context}.{kind}", reason=problem)
        else:
            e.record("types", f"{context}.{kind}")


def _single_line(e, context, flags, row, original):
    for ids in ([row["id"]], original):
        e.call("setTransitLines", lineIds=ids, **flags)
        assert e.call("getTransitLines", **flags)["lineIds"] == ids
        if ids == [row["id"]]:
            counts = e.snapshot()["lineSelection"][context]
            assert counts["selected"] == 1 and counts["types"] == [row["type"]], (context, row)
    e.record(f"lines.{context}", row["name"], lineId=row["id"])


def _export(e, context):
    def read():
        return e.call("getExportProfile", context=context)

    profile = read()
    caps = profile["formatCapabilities"]
    target = caps["PNG"]["outputProfileTarget"]
    choices = dict(size=[2048], rotation=OUTPUT_ROTATIONS, elementScale=[1.25], htmlQuality=HTML_QUALITY_PRESETS)
    assert set(choices) == {k for cap in caps.values() for k in cap["outputFields"]}
    for key, values in choices.items():
        for value in values:
            e.call("setOutputOption", key=key, value=value, profileTarget=target)
            assert read()["output"][key] == value, (context, key, value)
    e.call("resetProfileFields", kind="output", target=target, keys=list(choices))
    _check(target, profile["output"], read()["output"])
    e.record("export", target, fields=list(choices), choices=choices, formats=profile["formats"])


def _scene(e):
    e.call("startPreview")
    e.call("setPreviewEnabled", enabled=True)
    assert e.call("compilePreview")["started"]
    url = e.wait("sceneReady", completion="complete", documentEpoch=e.epoch)["manifestUrl"]

    def read(path):
        source = urljoin(url, path)
        assert urlsplit(source).hostname == "127.0.0.1"
        with urlopen(source, timeout=10) as response:
            return json.load(response)

    sources = read(url)["sources"]
    kinds = {"roads": "road", "buildings": "building", "railway": "railway", "water": "water",
             "districts": "district", "zones": "zone", "pois": "poi",
             "transit": "transit_line", "stations": "transit_station"}
    for source, kind in kinds.items():
        props = read(sources[source])["features"][0]["properties"]
        _inspector(e, kind, props, "map")
        if kind.startswith("transit_"):
            _inspector(e, kind, props, "transit")


def _inspector(e, kind, props, context):
    selection = dict(context=context, object=dict(objectType=kind, properties=props))

    def fields(model):
        return {f["key"]: f for s in model["sections"] for f in s["fields"]}

    model = e.call("getObjectInspector", **selection)
    group = f"inspector.{context}.{kind}"
    for key, field in fields(model).items():
        if not field["enabled"]:
            e.skip(group, key, "选中对象的此项不可编辑")
            continue
        old = field["value"]
        new = _other(old, field, model["fonts"])
        e.call("setField", **selection, settingsRevision=model["settingsRevision"], key=key, value=new)
        changed = e.call("getObjectInspector", **selection)
        actual = fields(changed)[key]["value"]
        assert actual == new, (group, key, new, actual)
        e.call("undoEdit", **selection, settingsRevision=changed["settingsRevision"])
        model = e.call("getObjectInspector", **selection)
        assert fields(model)[key]["value"] == old, (group, key, old)
        e.record(group, key, feature=props["featureId"], original=old, changed=new)


def _cancel(e):
    tag = "取消导出/成品"
    path = e.png(tag, 1024)
    original = path.read_bytes()
    request = "cancel-png"
    assert e.call("export", context="normal", format="PNG", requestId=request,
                  target=str(path), output={"size": 2048})["started"]
    assert e.snapshot()["busy"]
    assert e.call("cancel", exportRequestId=request)["cancelRequested"]
    e.wait("exportCancelled", requestId=request, documentEpoch=e.epoch)
    assert not e.snapshot()["busy"] and path.read_bytes() == original
    assert list(path.parent.iterdir()) == [path]
    with Image.open(e.png(tag, 2048)) as image:
        image.load()
        assert image.size == (2048, 2048)
    assert not any(name == "exportDone" and p["requestId"] == request for name, p in e.events)
    assert list(path.parent.iterdir()) == [path] and not e.snapshot()["busy"]
    e.record("export", "cancel-and-retry", preserved=True, noResidue=True, retrySize=2048)


def _watermark(e, theme):
    # 只保留红色路况时间和蓝色自定义文字，不依赖当前时间、字体或固定字宽。
    e.call("setTheme", theme=theme)
    draft = e.call("copyThemeDraft", data=e.call("getThemeDraft")["data"], baseTheme=theme)
    mark = draft["data"]["watermark"]
    mark.update(content={k: k in ("traffic_time", "custom_text") for k in mark["content"]},
                font_size=32, info_color="#B70044", meta_color="#4400B7")
    e.call("commitThemeDraft", theme=theme, baseTheme=theme, new=True,
           data=draft["data"], settingsRevision=draft["settingsRevision"])
    e.call("setLayerVisibility", key="watermark", enabled=True)
    e.call("setField", key="watermark.text", value="双湾港验收")


def _port(e, view, artwork, direct, draft):
    # 90° 后东北朝右上，港区横跨 1600 米、纵跨 1200 米，每米 0.8 像素。
    markers = []
    stamps = []
    for path in (direct, draft):
        with Image.open(path) as image:
            assert image.size == (1280, 960), (path.name, image.size)
            rgb = image.convert("RGB")

        def pixel(x, z):
            return rgb.getpixel((round((x - 1600) * .8), round((-1900 - z) * .8)))

        water, ground = pixel(1720, -2860), pixel(3020, -2730)
        warehouses = [pixel(x, -2310) for x in (2330, 2590, 2850)]
        assert water[2] > water[0] and water != ground
        assert len(set(warehouses)) == 1 and warehouses[0] not in (water, ground)
        assert all(pixel(x, -2510) == ground for x in (2330, 2590, 2850))
        markers.append((water, ground, *warehouses))
        if view == "transit":
            names = {o["title"]: o["bbox"] for o in artwork["objects"] if o.get("title")
                     and o["bbox"][2] > 0 and o["bbox"][0] < rgb.width
                     and o["bbox"][3] > 0 and o["bbox"][1] < rgb.height}
            assert "离岛站" not in names and "双湾码头" in names, names
            lo, hi = rgb.crop(names["双湾码头"]).getextrema()[1]
            assert hi - lo > 20, (path.name, "码头站名缺失")
        colors = rgb.crop((0, 890, 1280, 960)).getcolors(1280 * 70)
        stamps.append([sum(n for n, (r, g, b) in colors if g < 80 and r - b > 70),
                       sum(n for n, (r, g, b) in colors if g < 80 and b - r > 70)])
    assert markers[0] == markers[1], markers
    e.record("draftPng", view, size=[1280, 960], warehouses=3, frozen=True, watermarkPixels=stamps)
    if not min(stamps[0]) or stamps[0] != stamps[1]:
        e.fail("watermark", view, f"路况时间、自定义文字像素数，直接导出 {stamps[0]}，草稿导出 {stamps[1]}")


def _draft(e, view):
    def ready():
        artwork = e.wait("artworkReady")["artwork"]
        state = e.call("getCityArtworkState")
        assert state["status"] == "ready" and artwork["revision"] == state["revision"]
        config = state["config"]
        assert config["kind"] == view and max(artwork["canvas"][k] for k in ("height", "width")) == config["longEdge"]
        return config, artwork

    direct, draft = (e.folder / f"{view}-{kind}.png" for kind in ("direct", "draft"))
    changed = dict(longEdge=1280, elementScale=0.5, rotation=90,
                   region=dict(bounds=[1600, -3100, 3200, -1900], source="custom"))
    rotation = e.snapshot()["output"]["rotation"]
    e.call("setOutputOption", key="rotation", value=90)
    assert e.call("export", context=view, format="PNG", requestId=direct.stem, target=str(direct),
                  region=changed["region"], output=dict(size=1280, elementScale=.5))["started"]
    assert not e.wait("exportDone", requestId=direct.stem, documentEpoch=e.epoch)["warnings"]
    e.call("setOutputOption", key="rotation", value=rotation)

    e.call("beginCityArtwork", kind=view, longEdge=1024)
    before, _ = ready()
    e.call("updateCityArtwork", **changed)
    current, artwork = ready()
    _check(view, changed, current)
    assert e.call("exportCityArtwork", target=str(draft), requestId=draft.stem,
                  expectedRevision=artwork["revision"])["started"]
    # 受理后立即改回全城，已提交的港区导出仍应保持原取景。
    restore = {k: before[k] for k in changed}
    e.call("updateCityArtwork", **restore)
    e.wait("artworkExported", requestId=draft.stem, documentEpoch=e.epoch)
    _check(view, restore, ready()[0])
    _port(e, view, artwork, direct, draft)
    original = before["poiProfile"]["density_tier"]
    for tier in ("sparse", original):
        e.call("setDraftPoiPolicy", changes={"density_tier": tier})
        assert ready()[0]["poiProfile"]["density_tier"] == tier
        assert e.call("getExportProfile", context=view)["poiProfile"]["density_tier"] == original
    e.call("leaveCityArtwork")
    assert not e.call("getCityArtworkState")["active"]
    e.record("draft", view, fields=[*changed, "density_tier"])


def run(engine):
    start = engine.snapshot()
    _cancel(engine)
    _layers(engine)
    _selection(engine)
    for view in ("normal", "transit"):
        _text(engine, view)
        for side in ("preview", "png"):
            _poi(engine, side, view)
        _export(engine, view)
    engine.call("setTheme", theme=start["theme"])
    for context in VIEWS:
        _transport(engine, context)
    _watermark(engine, start["theme"])
    _scene(engine)
    for view in ("normal", "transit"):
        _draft(engine, view)
    engine.call("setPreviewEnabled", enabled=False)
    engine.call("setField", key="watermark.text", value=start["fields"]["watermark.text"])
    engine.call("setLayerVisibility", key="watermark", enabled=start["layers"]["watermark"])
    engine.call("setTheme", theme=start["theme"])
    end = engine.snapshot()
    for name in VIEWS.values():
        for state in (start, end):
            state[name]["types"].sort()
    groups = ("theme", "fields", "layers", "labelChildren", "poiVisibility", "output", *VIEWS.values())
    _check("restore", {k: start[k] for k in groups}, end)
    engine.record("options", "restored", groups=groups)
