"""遍历所有内置主题中不同的编辑路径。单字段验证后按页保存、重开及撤销。"""
from collections import defaultdict
from copy import deepcopy

from ribbon import values


def fields(draft):
    # 只沿实际数据向下走，列表由它的编辑器整项提交，避免把下标和通配符重复计数。
    def visit(group, prefix=""):
        for name, value in group.items():
            path = prefix + name
            meta = draft["fields"][path]
            if meta["hidden"] or path in {"size_contract", "poi_icons.grid_size", "terrain.ground"}:
                continue
            if isinstance(value, dict):
                yield from visit(value, path + ".")
            else:
                yield path, meta, value

    yield from visit(draft["data"])
    for category in draft["styleCategories"].values():
        for meta in category["fields"].values():
            if meta["path"] not in draft["fields"]:
                yield meta["path"], meta, meta["value"]


def variants(key, field, old, fonts):
    kind = field["kind"]
    if kind == "types":
        for item in field["choices"]:
            mode = item["value"]
            yield [t for t in old if t != mode] if mode in old else [*old, mode]
    elif kind == "colors":
        yield [*old[1:], "#125FAD"]
    elif kind == "numbers":
        yield [5, 3] if old != [5, 3] else [3, 5]
    elif kind == "strings":
        yield old[1:]
    elif kind == "ramp":
        ramp = deepcopy(old)
        ramp[0]["threshold"] -= 1
        ramp[0]["color"] = "#125FAD"
        yield ramp
    elif kind == "text":
        yield {"name": "双湾 · 临时主题", "watermark.time_format": "%H:%M",
               "watermark.background": "#345678"}.get(key, "双湾 ABC")
    else:
        for val in dict.fromkeys(values(field, old, fonts)):
            if kind != "number" or field["low"] <= val <= field["high"]:
                yield val


def put(data, key, value):
    *parts, last = key.split(".")
    for part in parts:
        data = data[part]
    data[last] = value


def run(engine):
    seen = set()
    presets = [p["id"] for p in engine.snapshot()["themes"] if p["builtin"]]
    assert presets
    for preset in presets:
        engine.call("setTheme", theme=preset)
        base = engine.call("getThemeDraft")
        assert base["isBuiltin"] and base["theme"] == preset
        pages = defaultdict(list)
        for key, field, old in fields(base):
            if key not in seen:
                pages[key.split(".")[0]].append((key, field, old))
                seen.add(key)
        engine.record("preset", preset, paths=sum(map(len, pages.values())))
        if not pages:
            continue

        copy = engine.call("copyThemeDraft", data=base["data"], baseTheme=preset)
        engine.call("commitThemeDraft", theme=preset, baseTheme=preset, data=copy["data"],
                    new=True, settingsRevision=copy["settingsRevision"])
        initial = engine.call("getThemeDraft")
        assert not initial["isBuiltin"] and initial["data"] == copy["data"]
        for page, items in pages.items():
            edited = deepcopy(initial["data"])
            for key, meta, old in items:
                attempts = 0
                for value in variants(key, meta, old, initial["fonts"]):
                    if value == old:
                        continue
                    isolated = deepcopy(initial["data"])
                    put(isolated, key, value)
                    try:
                        checked = engine.call("describeThemeDraft", data=isolated)
                    except RuntimeError as error:
                        raise AssertionError((preset, key, value)) from error
                    assert checked["data"] == isolated, (key, value)
                    if not attempts:
                        put(edited, key, value)
                    attempts += 1
                assert attempts, key
                engine.record("themeField", key, preset=preset, kind=meta["kind"], attempts=attempts)
            result = engine.call("commitThemeDraft", theme=initial["theme"], data=edited,
                                 settingsRevision=initial["settingsRevision"])
            assert result["saved"], page
            saved = engine.call("getThemeDraft")
            if page == "terrain":
                # 持久化时会同步旧版主题的两个派生字段。
                terrain = edited["terrain"]
                terrain["elevation_mode"] = "stepped" if terrain["mode"] == "simple" else "continuous"
                terrain["hillshade"]["enabled"] = terrain["mode"] == "shade"
            assert saved["savedData"] == saved["data"] == edited, (preset, page)
            engine.call("undoEdit", settingsRevision=saved["settingsRevision"])
            restored = engine.call("getThemeDraft")
            assert restored["data"] == initial["data"], (preset, page)
            assert restored["settingsRevision"] == initial["settingsRevision"]
            engine.record("themePage", page, preset=preset)
        assert engine.call("getThemeDraft", theme=preset)["data"] == base["data"], preset
