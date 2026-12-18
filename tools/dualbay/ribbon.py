"""按桌面引擎公开的字段逐项编辑。每次操作都从相同的可见值出发。"""
from PIL import Image, ImageChops


def values(field, old, fonts):
    kind = field["kind"]
    if kind == "number":
        low, high = field["low"], field["high"]
        # 1e300 表示未设上限，不能拿它作为实际尺寸。
        step = min(1, (high - low) / 2)
        return [old + step if old + step <= high else old - step,
                *(x for x in (low, high) if abs(x) < 1e300)]
    if kind == "toggle":
        return [not old]
    if kind == "color":
        color = "#125FAD" if old[:7] != "#125FAD" else "#84BB10"
        return [color + old[7:]]
    if kind == "text":
        return ["双湾 ABC"]
    if kind == "font":
        return [next(font["value"] for font in fonts if font["value"] and font["value"] != old)]
    if kind == "choice":
        return [item["value"] for item in field["choices"]]
    raise ValueError(kind)


def check_change(before, after, key, value):
    expected = {**before, key: value}
    # 区域的透明度保存为 8 位通道，功能区显示为百分比。
    if key in {"district.opacity", "zone.opacity", "land_use.opacity"}:
        expected[key] = round(value / 100 * 255) / 255 * 100
    if key in ("road.names", "label.roads"):
        expected.update({"road.names": value, "label.roads": value})
    if key.startswith("label.outline."):
        width = key.replace("outline", "stroke_width")
        expected[width] = (before[width] or 2) if value else 0
    if key.startswith("label.stroke_width."):
        expected[key.replace("stroke_width", "outline")] = value > 0
    assert after == expected, (key, value, {k: v for k, v in after.items() if v != expected[k]})


def run(engine):
    state = engine.snapshot()
    original = state["fields"]
    schema = state["fieldSchema"]
    assert schema and schema.keys() == original.keys()
    for key, field in schema.items():
        old = original[key]
        candidates = dict.fromkeys(values(field, old, state["fonts"]))
        candidates.pop(old, None)
        assert candidates, key
        for value in candidates:
            engine.call("setField", key=key, value=value)
            changed = engine.snapshot()
            check_change(original, changed["fields"], key, value)
            if field.get("path"):
                assert changed["canUndoTheme"], key
                engine.call("undoEdit", settingsRevision=changed["themeRevision"])
            else:
                engine.call("setField", key=key, value=old)
            assert engine.snapshot()["fields"] == original, (key, "未完整恢复")
            engine.record("ribbon", key, kind=field["kind"], before=old, value=value,
                          readback=changed["fields"][key])

    # 只针对引擎声明拒绝的输入断言失败。滑块会主动夹紧的越界值另在控件验证。
    for key, invalid in [("satellite.quality", "unknown"), ("satellite.intensity", 101),
                         ("transport.distance", -1), ("road.accurate_intersections", "true"),
                         ("road.level.main.line_width", 0)]:
        try:
            engine.call("setField", key=key, value=invalid)
        except RuntimeError as error:
            assert str(error).startswith("setField ValueError "), error
        else:
            raise AssertionError((key, invalid, "错误值被接受"))
        assert engine.snapshot()["fields"] == original, key
        engine.record("invalid", key, rejected=invalid)
    compare_water(engine)


def compare_water(engine):
    def render(tag):
        with Image.open(engine.png(tag, 1024)) as image:
            assert image.size == (1024, 1024)
            return image.convert("RGB")

    base = render("original")
    engine.call("setField", key="water.color", value="#125FAD")
    changed = render("edited")
    for index, (method, image) in enumerate([("undoEdit", base), ("redoEdit", changed), ("undoEdit", base)]):
        engine.call(method, settingsRevision=engine.snapshot()["themeRevision"])
        assert ImageChops.difference(render(f"{index}-{method}"), image).getbbox() is None, method
    river = (572, 469)
    assert changed.getpixel(river) == (18, 95, 173) != base.getpixel(river)
    assert base.getpixel((250, 250)) == changed.getpixel((250, 250))
    engine.record("png", "water.color", before=base.getpixel(river), after=changed.getpixel(river))
