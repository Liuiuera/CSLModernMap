"""接入正式预览服务，退出后用离线 Chromium 重开实际导出文件。"""
from io import BytesIO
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

    send(page, "setPreviewUiState", immersive=True, enabled=True, pendingLayers=[])
    toggle = page.locator('button[aria-controls="preview-layer-panel"]')
    toggle.click()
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
    toggle.click()
    preview = page.locator(".preview-3d-toggle")
    menu = page.locator("#preview-3d-menu")
    preview.click()
    expect(menu).to_be_visible()
    expect(preview).to_have_attribute("aria-pressed", "false")
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(preview).to_be_focused()
    for mode in ("buildings", "terrain", "flat"):
        choice = menu.locator(f'input[value="{mode}"]')
        before = preview.get_attribute("aria-pressed")
        preview.click()
        expect(menu).to_be_visible()
        expect(preview).to_have_attribute("aria-pressed", before)
        choice.click()
        expect(menu).to_be_hidden()
        expect(preview).to_have_attribute("aria-pressed", "false" if mode == "flat" else "true")
        expect(page.locator(".preview-3d-progress")).to_be_hidden(timeout=15000)
    engine.record("viewer", "3d")

    hospital(page)
    engine.record("viewer", "search", result="双湾医院")


def hospital(page):
    search = page.locator(".preview-search input")
    search.fill("双湾医")
    page.locator(".preview-search-option").filter(has_text="双湾医院").first.click()
    expect(search).to_have_value("双湾医院")
    expect(search).to_have_attribute("aria-expanded", "false")


def endpoint(page, key, name):
    page.locator(f"#navigation-{key}").fill(name)
    page.locator("#navigation-place-results").get_by_role("option", name=name).first.click()
    page.locator(f".navigation-pin.{key}").wait_for()


def plan_route(page):
    page.locator('.preview-controls').evaluate("""root => {
        window.navigationOpens = 0;
        root.addEventListener('previewpanelopen', event => {
            if (event.detail === 'navigation') window.navigationOpens++;
        });
    }""")
    page.locator('[data-navigation-key="title"]').click()
    endpoint(page, "origin", "西门公交站")
    endpoint(page, "destination", "东门站")
    assert page.evaluate('window.navigationOpens') == 1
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


def simulation(engine, page):
    page.locator(".navigation-simulate").click()
    progress = page.locator(".navigation-simulation-progress")
    page.wait_for_function("() => +document.querySelector('.navigation-simulation-progress').value > 0")
    page.locator(".navigation-simulation-play").click()
    page.locator(".preview-3d-toggle").click()
    expect(page.locator("#preview-3d-menu")).to_be_visible()
    expect(page.locator('#preview-3d-menu input[value="terrain"]')).to_be_hidden()
    page.keyboard.press("Escape")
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
    page.locator('[data-simulation-label="smooth"]').uncheck()
    zoom = page.locator('[data-simulation-label="zoom"]')
    zoom.press("Home")
    expect(zoom).to_have_value("14")
    progress.press("End")
    expect(progress).to_have_attribute("aria-valuetext", "100%")
    page.locator('button[data-simulation-key="restart"]').click()
    expect(progress).to_have_value("0")
    page.locator('button[data-simulation-key="exit"]').click()
    expect(page.locator(".navigation-simulate")).to_be_visible()
    engine.record("simulation", "controls", speed=88, zoom=14, smooth=False)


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


def platform_styles(engine, browser, city):
    for platform, agent, radius in (("winui", "Win32", "4px"), ("android", "Android", "12px"),
                                     ("macos", "MacIntel", "13px")):
        page = browser.new_page(locale="zh-CN", offline=True, has_touch=platform == "android",
                                user_agent=f"Mozilla/5.0 ({agent}) AppleWebKit/537.36 Chrome/130.0.0.0")
        # 模拟不提供 Client Hints 的浏览器，避免测试机的系统信息覆盖模拟的平台。
        page.add_init_script(f"""
            Object.defineProperty(navigator, 'userAgentData', {{value: undefined}});
            Object.defineProperty(navigator, 'platform', {{value: '{agent}'}});
        """)
        page.goto(city.as_uri())
        expect(page.locator("html")).to_have_attribute("data-interface-style", platform)
        button = page.locator(".preview-3d-toggle")
        button.focus()
        button.press("Enter")
        popup = page.locator("#preview-3d-menu")
        expect(popup).to_be_visible()
        expect(button).to_have_css("border-radius", radius)
        if platform == "winui":
            expect(popup).to_have_css("border-radius", "8px")
            expect(popup.locator("label").first).to_have_css("border-radius", "4px")
            session = page.context.new_cdp_session(page)
            for scheme, rgb, alpha in (("light", "255, 255, 255", "0.8"), ("dark", "54, 54, 54", "0.86")):
                for preference in ("no-preference", "reduce"):
                    session.send("Emulation.setEmulatedMedia", {"features": [
                        {"name": "prefers-color-scheme", "value": scheme},
                        {"name": "prefers-reduced-transparency", "value": preference},
                    ]})
                    reduced = preference == "reduce"
                    expect(popup).to_have_css("backdrop-filter", "none" if reduced else "blur(12px)")
                    expect(popup).to_have_css("background-color", f"rgb({rgb})" if reduced else f"rgba({rgb}, {alpha})")
            session.detach()
            page.keyboard.press("Escape")
            plan_route(page)
            selected = page.locator('.navigation-route-card[aria-pressed="true"]')
            assert selected.evaluate("e => getComputedStyle(e, '::before').display") == "block"
        elif platform == "macos":
            expect(popup).to_have_css("backdrop-filter", "blur(8px)")
        else:
            page.set_viewport_size({"width": 390, "height": 844})
            expect(popup).to_be_hidden()
            page.locator(".map-settings").tap()
            menu = page.locator("#map-menu")
            expect(menu).to_be_visible()
            bounds = menu.bounding_box()
            assert 820 <= bounds["y"] + bounds["height"] <= 844, bounds
            assert menu.locator("button:visible").first.bounding_box()["height"] >= 48
        page.emulate_media(color_scheme="dark")
        expect(page.locator("html")).to_have_attribute("data-ui-appearance", "dark")
        send(page, "setUiAppearance", appearance="light")
        expect(page.locator("html")).to_have_attribute("data-ui-appearance", "dark")
        page.close()
        engine.record("offline", platform, radius=radius)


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

    def visible_lines(image):
        palette = {color for _, color in image.convert("RGB").getcolors(image.width * image.height)}
        return {key for key, color in colors.items() if color in palette}

    with Image.open(png) as image:
        assert image.size == (1024, 1024) and visible_lines(image) == {4004}
    engine.record("offline", "transit-png", lineIds=[4004], size=1024)
    platform_styles(engine, browser, city)

    with browser.new_context(locale="zh-CN", offline=True) as context:
        # 额外拦住本机 HTTP 服务，避免导出文件借用其他进程的资源。
        context.route("http*://**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(city.as_uri())
        hospital(page)
        expect(page.locator(".navigation-pin, .navigation-route-card")).to_have_count(0)
        cards = plan_route(page)
        cards.first.click()
        expect(page.locator(".navigation-steps")).to_contain_text("北湾高速")
        engine.record("offline", "map-html", search="双湾医院", route="北湾高速")

        page.goto(html.as_uri())
        ids = page.evaluate("""() => window.__CSL_SCENE__.embedded.sources['transit.geojson']
            .features.map(feature => feature.properties.lineId)""")
        assert set(ids) == {4004}, ids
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
