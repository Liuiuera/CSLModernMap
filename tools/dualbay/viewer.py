"""接入正式预览服务，退出后用离线 Chromium 重开实际导出文件。"""
import base64
import gzip
from io import BytesIO
import json
from time import monotonic

from PIL import Image, ImageColor
from playwright.sync_api import expect, sync_playwright


def send(page, command, **params):
    page.evaluate("msg => window.cslPreview.dispatch(msg)", dict(type=command, **params))


def receive(page, kind):
    event = page.wait_for_function("""kind => {
        const index = framesReceived.findIndex(e => e.type === kind || e.type === 'renderError')
        if (index >= 0) return framesReceived.splice(index, 1)[0]
    }""", arg=kind, timeout=20000).json_value()
    assert event["type"] == kind, event
    return event


def connect(engine, page):
    page.add_init_script("""
        window.framesReceived = []
        window.webkit = {messageHandlers: {cslPreview: {postMessage: e => framesReceived.push(e)}}}
    """)
    page.goto(engine.call("startPreview")["viewerUrl"] + "?desktopUi=winui&uiAppearance=dark")
    receive(page, "ready")
    expect(page.locator("html")).to_have_attribute("data-ui-appearance", "dark")
    send(page, "setUiAppearance", appearance="light")
    expect(page.locator("html")).to_have_attribute("data-ui-appearance", "light")
    engine.record("viewer", "host-appearance")
    engine.call("setPreviewEnabled", enabled=True)
    assert engine.call("compilePreview")["started"]
    scene = engine.wait("sceneReady", documentEpoch=engine.epoch, completion="complete")
    identity = dict(sceneId=scene["sceneId"], revision=scene["revision"])
    send(page, "loadScene", manifestUrl=scene["manifestUrl"], **identity)
    for kind in ("sceneLoaded", "scenePresentationReady"):
        event = receive(page, kind)
        assert event["completion"] == "complete" and all(event[k] == v for k, v in identity.items())
        if kind == "sceneLoaded":
            engine.call("previewPresented", bundleId=event["bundleId"], revision=event["revision"],
                        completion=event["completion"], performance=event["performance"])
    engine.record("viewer", "ready", **identity)


def display(engine, page):
    quality = dict(pixelScale=.75, lineDetail="fine", polygonDetail="fine",
                   textPercent=120, linePercent=90, iconPercent=110)
    send(page, "setPreviewQuality", quality=quality, requestId="quality")
    applied = receive(page, "previewQualityApplied")
    assert applied["requestId"] == "quality" and applied["outcome"] == "applied", applied
    assert applied["quality"] == quality and not applied["recoveredFields"], applied
    canvas = page.locator(".maplibregl-canvas")
    assert canvas.evaluate("e => e.width / e.clientWidth") == quality["pixelScale"]
    engine.record("viewer", "quality", **quality)

    page.locator(".map-settings").click()
    expect(page.locator('#map-menu input[name=explore][value=flat]')).to_be_checked()
    expect(page.locator('#map-menu input[name=explore][value=buildings]')).to_be_visible()
    page.keyboard.press("Escape")
    send(page, "setPreviewUiState", immersive=True, enabled=True, pendingLayers=[])
    toggle = page.locator('button[aria-controls="preview-layer-panel"]')
    toggle.click()
    menu = page.locator("#preview-layer-panel")
    expect(menu.locator("input[data-layer]:visible")).to_have_count(1)
    expect(menu.locator("input[data-layer=metro]")).to_be_visible()
    menu.locator(".preview-layer-more").click()
    for key in ("road", "building", "traffic"):
        switch = page.locator(f'input[data-layer="{key}"]')
        initial = switch.is_checked()
        for visible in (not initial, initial):
            switch.click()
            event = receive(page, "requestLayerVisibility")
            assert event["layer"] == key and event["visible"] == visible, event
            result = engine.call("setLayerVisibility", key=key, enabled=visible)
            assert result["layers"][key] == visible
            send(page, "setLayerVisibility", layer=key, visible=visible)
            send(page, "setPreviewUiState", layers=result["layers"], pendingLayers=[])
            expect(switch).to_be_checked(checked=visible)
        engine.record("layer", key, restored=initial)
    page.keyboard.press("Escape")
    expect(menu.locator(".preview-layer-more")).to_be_focused()
    for mode in ("buildings", "terrain", "flat"):
        choice = menu.locator(f'input[name=explore][value="{mode}"]')
        choice.click()
        expect(choice).to_be_checked()
        expect(menu).to_be_visible()
        expect(page.locator(".preview-3d-progress")).to_be_hidden(timeout=15000)
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(toggle).to_be_focused()
    engine.record("viewer", "3d")

    hospital(page)
    engine.record("viewer", "search", result="双湾医院")


def hospital(page):
    search = page.locator(".preview-search input")
    # 两段同名道路合为一项，两家同名书店保持独立。
    for name, count in (("站前路", 1), ("双湾书店", 2)):
        search.fill(name)
        expect(page.locator(".preview-search-option")).to_have_count(count)
    search.fill("双湾医")
    page.locator(".preview-search-option").filter(has_text="双湾医院").first.click()
    expect(search).to_have_value("双湾医院")
    expect(search).to_have_attribute("aria-expanded", "false")
    card = page.locator(".preview-place-details")
    expect(card.locator("h2")).to_have_text("双湾医院")
    expect(card).to_contain_text("39 m")
    card.get_by_role("button", name="返回").click()
    expect(search).to_have_value("双湾医")
    pin = page.locator(".search-pin").filter(has_text="1")
    pin.click()
    card.get_by_role("button", name="关闭").click()
    expect(page.locator(".search-pin")).to_have_count(0)


def endpoint(page, key, name):
    page.locator(f"#navigation-{key}").fill(name)
    page.locator("#navigation-place-results").get_by_role("option", name=name).first.click()
    page.locator(f".navigation-pin.{key}").wait_for()


def plan_route(page):
    page.locator('[data-navigation-key="title"]').click()
    endpoint(page, "origin", "西门公交站")
    endpoint(page, "destination", "东门站")
    cards = page.locator(".navigation-route-card")
    expect(cards).to_have_count(3)
    return cards


def driving(engine, page):
    cards = plan_route(page)
    sort = page.locator(".navigation-route-sorting")
    steps = page.locator(".navigation-steps")
    for profile, road in (("car-shortest", "双湾老街"), ("car-fastest", "南湾大道"), ("car-balanced", "北湾高速")):
        sort.select_option(profile)
        expect(cards.first).to_have_attribute("data-profile", profile)
        cards.first.click()
        expect(steps).to_contain_text(road)
        engine.record("driving", profile, road=road)
    page.locator(".navigation-preferences-toggle").click()
    for key in ("preferHighways", "avoidHighways", "preferMainRoads", "avoidCongestion"):
        chip = page.locator(f'button[data-navigation-key="{key}"]')
        chip.click()
        expect(chip).to_have_attribute("aria-pressed", "true")
        highway = key == "preferHighways"
        expect(cards).to_have_count(3 if highway else 2)
        road = "北湾高速" if highway else "南湾大道"
        expect(steps).to_contain_text(road)
        chip.click()
        expect(cards).to_have_count(3)
        expect(steps).to_contain_text("北湾高速")
        engine.record("preference", key, road=road)
    page.locator(".navigation-preferences-toggle").click()


def phone_navigation_sizes(page):
    viewport = page.viewport_size
    zoom = page.locator('[data-simulation-label="zoom"]')
    for width, height, base in ((320, 568, "15.8"), (390, 844, "16.4"), (844, 390, "15.7")):
        page.set_viewport_size({"width": width, "height": height})
        expect(zoom).to_have_value(base)
        controls = page.locator('.navigation-simulation-footer button')
        for control in controls.all():
            control.click(trial=True)
        car = page.locator('.navigation-car').bounding_box()
        instruction = page.locator('.navigation-simulation-instruction').bounding_box()
        footer = page.locator('.navigation-simulation-footer').bounding_box()
        assert instruction['y'] + instruction['height'] <= car['y'] <= footer['y'] - car['height']
    page.locator('.navigation-simulation-footer .navigation-simulation-settings-toggle').click()
    zoom.press('ArrowRight')
    expect(zoom).to_have_value('15.8')
    page.set_viewport_size({"width": 390, "height": 844})
    expect(zoom).to_have_value('16.5')
    zoom.press('ArrowLeft')
    page.locator('.navigation-simulation-footer .navigation-simulation-settings-toggle').click()
    page.set_viewport_size(viewport)


def simulation(engine, page):
    page.locator(".navigation-simulate").click()
    progress = page.locator(".navigation-simulation-progress")
    page.wait_for_function("() => +document.querySelector('.navigation-simulation-progress').value > 0")
    page.locator(".navigation-simulation-play").click()
    phone_navigation_sizes(page)
    page.locator(".navigation-simulation-settings-toggle").click()
    expect(page.locator(".navigation-simulation-options")).to_be_visible()
    speeds = {"slow": 150, "standard": 300, "fast": 600, "fastest": 1200}
    for key, required in (("view", {"flat", "tilt", "buildings"}), ("orientation", {"north", "heading"}),
                          ("speed", {*speeds, "custom"})):
        cards = page.locator(f'.navigation-simulation-options input[name="{key}"]')
        values = cards.evaluate_all("options => options.map(o => o.value)")
        assert required.issubset(values), (key, values)
        for choice, value in zip(cards.all(), values):
            choice.check()
            expect(choice).to_be_checked()
            if value in speeds:
                expect(page.locator(".map-speed output")).to_have_text(f"{speeds[value]} km/h")
            if value == "custom":
                page.locator('[data-simulation-label="customSpeed"]').fill("88")
                expect(page.locator(".map-speed output")).to_have_text("88 km/h")
        engine.record("simulation", key, values=values)
    expect(page.locator('[data-simulation-label="smooth"]')).to_have_count(0)
    zoom = page.locator('[data-simulation-label="zoom"]')
    zoom.press("Home")
    expect(zoom).to_have_value("14")
    progress.press("End")
    expect(progress).to_have_attribute("aria-valuetext", "100%")
    page.locator('button[data-simulation-key="restart"]').click()
    expect(progress).to_have_value("0")
    page.locator('button[data-simulation-key="exit"]').click()
    expect(page.locator(".navigation-simulate")).to_be_visible()
    engine.record("simulation", "controls", speed=88, zoom=14)


def transit(engine, page):
    page.locator('[data-mode="transit"]').click()
    cards = page.locator(".navigation-route-card.transit")
    expect(cards.first.locator(".has-estimate")).to_be_visible()
    endpoint(page, "destination", "北站")
    expect(cards.first).to_contain_text("M2 环线")
    sort = page.locator(".navigation-route-sorting")
    for key in ("less-walking", "fewer-transfers", "balanced"):
        sort.select_option(key)
        lines = cards.first.locator(".navigation-line-capsule")
        expect(lines).to_have_text(["M1 东西线", "M2 环线"] if key == "balanced" else ["公交 1"])
        engine.record("transit", key, lines=lines.all_inner_texts())
    page.locator(".navigation-open-details").first.click()
    steps = page.locator(".navigation-itinerary")
    for text in ("西门站", "M1 东西线", "中央站", "M2 环线", "北站"):
        expect(steps).to_contain_text(text)
    page.locator(".navigation-back").click()
    engine.record("transit", "transfer", station="中央站")
    page.locator(".navigation-transit-filter").click()
    rides = page.locator(".navigation-ride-segments input")
    rides.check()
    expect(rides).to_be_checked()
    for mode in ("METRO", "TRAIN", "FERRY", "BUS"):
        box = page.locator(f'.navigation-transit-options input[value="{mode}"]')
        box.locator("..").click()
        expect(box).not_to_be_checked()
        expect(cards.first.locator(".has-estimate")).to_be_visible()
        if mode == "BUS":
            expect(cards).to_have_count(1)
            expect(cards.locator(".navigation-line-capsule")).to_have_count(0)
            expect(cards.locator(".navigation-walk-capsule")).to_be_visible()
        else:
            expect(cards.first).to_contain_text("公交 1")
        engine.record("exclude", mode, result=cards.first.inner_text())


def offline(engine, browser):
    def export(name, context, **output):
        path = engine.folder / name
        result = engine.call("export", requestId=name, context=context, format=path.suffix[1:].upper(),
                             target=str(path), output=output)
        assert result["started"], result
        done = engine.wait("exportDone", requestId=name, documentEpoch=engine.epoch)
        assert not done["warnings"] and path.is_file(), done
        return path

    city = export("双湾市.html", "normal")
    lines = engine.call("getTransitLines")["lines"]
    colors = {line["id"]: ImageColor.getrgb(line["color"]) for line in lines}
    assert len(set(colors.values())) == 6 and colors[4004] == (241, 146, 28)
    engine.call("setTransitLines", lineIds=[4004])
    html = export("公交 2.html", "transit")
    png = export("公交 2.png", "transit", size=1024, elementScale=2)
    engine.close()

    # 文件中也只应包含选中线路，避免隐藏线路仍随网页分发。
    payload = html.read_text(encoding="utf-8").split("<script>window.__CSL_SCENE__=", 1)[1]
    scene, _ = json.JSONDecoder().raw_decode(payload)
    packed = scene["embedded"]["sources"]["transit.geojson"]["gzip"]
    lines = json.loads(gzip.decompress(base64.b64decode(packed)))
    ids = {feature["properties"]["lineId"] for feature in lines["features"]}
    assert ids == {4004}, ids

    def visible_lines(image):
        palette = {color for _, color in image.convert("RGB").getcolors(image.width * image.height)}
        return {key for key, color in colors.items() if color in palette}

    with Image.open(png) as image:
        assert image.size == (1024, 1024) and visible_lines(image) == {4004}
    engine.record("offline", "transit-png", lineIds=[4004], size=1024)

    with browser.new_context(locale="zh-CN", offline=True) as context:
        # 额外拦住本机 HTTP 服务，避免导出文件借用其他进程的资源。
        context.route("http*://**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(city.as_uri())
        page.locator(".map-settings").click()
        for mode in ("dark", "light", "auto"):
            page.locator(f'input[name=appearance][value="{mode}"]').check()
            if mode == "auto":
                page.emulate_media(color_scheme="dark")
            expect(page.locator("html")).to_have_attribute("data-ui-appearance", "dark" if mode == "auto" else mode)
        page.emulate_media(color_scheme="light")
        expect(page.locator("html")).to_have_attribute("data-ui-appearance", "light")
        page.keyboard.press("Escape")
        page.locator("#preview-layers > button").click()
        for mode in ("transit", "standard", "default"):
            choice = page.locator(f'#preview-layer-panel input[name=preset][value="{mode}"]')
            choice.check()
            expect(choice).to_be_checked()
            if mode != "default":
                expect(page.locator("input[data-layer=metro]")).to_be_checked(checked=mode == "transit")
        page.keyboard.press("Escape")
        engine.record("offline", "appearance-and-presets")
        hospital(page)
        expect(page.locator(".navigation-pin, .navigation-route-card")).to_have_count(0)
        cards = plan_route(page)
        cards.first.click()
        expect(page.locator(".navigation-steps")).to_contain_text("北湾高速")
        page.locator(".navigation-simulate").click()
        page.locator(".navigation-simulation-play").click()
        phone_navigation_sizes(page)
        engine.record("offline", "map-html", search="双湾医院", route="北湾高速")

        page.goto(html.as_uri())
        canvas = page.locator(".maplibregl-canvas")
        until = monotonic() + 10
        while True:
            with Image.open(BytesIO(canvas.screenshot())) as image:
                drawn = visible_lines(image)
            if drawn or monotonic() >= until:
                break
        assert drawn == {4004} and not errors, (drawn, errors)
        engine.record("offline", "transit-html", lineIds=sorted(drawn))


def run(engine):
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page(viewport={"width": 1440, "height": 920}, locale="zh-CN")
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        connect(engine, page)
        display(engine, page)
        driving(engine, page)
        simulation(engine, page)
        transit(engine, page)
        errors.extend(page.evaluate("framesReceived.filter(e => e.type === 'renderError')"))
        assert not errors, errors
        page.close()
        offline(engine, browser)
