"""Opt-in navigation UI checks against the built Viewer and real routing Worker."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")
expect, sync_playwright = playwright_api.expect, playwright_api.sync_playwright

from csmodernmap.cmm import DocumentSession
from csmodernmap.preview_scene import PreviewSceneServer, _traffic_features
from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html
from test_navigation import driving_document
from browser_support import load, make_bundle, screenshot
from road_fixtures import scene_from_lines
from test_traffic_direction import segment, lane, DIRECTION_BACKWARD

pytestmark = [pytest.mark.browser, pytest.mark.skipif(os.environ.get("CSL_PREVIEW_BROWSER_TEST") != "1",
                              reason="opt-in Chromium navigation test")]
VIEWER = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer/dist"


@pytest.fixture(autouse=True)
def expose_navigation_map(navigation_page):
    from test_preview_3d_browser import expose_map
    expose_map(navigation_page)


@pytest.fixture
def navigation_page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True,
            channel=os.environ.get("CSL_BROWSER_CHANNEL"),
            args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = browser.new_page(viewport={"width": 1100, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_init_script("""
          window.events = []; window.routeQueries = []; window.routeResults = [];
          window.holdQueries = false; window.routingInits = []; window.holdRoutingInit = false;
          window.chrome = window.chrome || {};
          window.chrome.webview = {postMessage: s => window.events.push(JSON.parse(s)), addEventListener() {}};
          const NativeWorker = window.Worker;
          window.Worker = class extends NativeWorker {
            constructor(...args) {
              super(...args);
              this.addEventListener('message', event => {
                if (event.data?.status !== 'ok') return;
                const {result} = event.data;
                for (const candidate of Array.isArray(result) ? result : [result]) {
                  const route = candidate?.route ?? candidate;
                  if (route?.costProfile) window.routeResults.push(route);
                }
              });
            }
            postMessage(message, ...options) {
              if (message.type === 'routingInit') {
                window.routingInits.push({epoch: message.documentEpoch, snapshotId: message.snapshotId});
                if (window.holdRoutingInit) {
                  window.releaseRoutingInit = () => super.postMessage(message, ...options);
                  return;
                }
              }
              if (message.type === 'drivingCandidatesQuery' || message.type === 'transitCandidatesQuery') {
                window.routeQueries.push(message.type);
                if (window.holdQueries) return;
              }
              super.postMessage(message, ...options);
            }
          };
        """)
        yield page
        browser.close()
        assert errors == []


@pytest.fixture
def navigation_bundle(tmp_path):
    nodes = {1: [0, 0, 0], 2: [100, 0, 0], 3: [100, 0, 100], 4: [0, 0, 110],
             5: [300, 0, 0], 6: [300, 0, 100]}
    source = driving_document([(11, 1, 2, True), (12, 2, 3, True),
        (13, 1, 4, True), (14, 4, 3, True), (15, 5, 6, True)], nodes)
    for road in source.networks:
        road.display_name = f"道路{road.id}"
    for traffic_segment in source.traffic["segments"][:2]:
        for traffic_lane in traffic_segment["lanes"]:
            traffic_lane["congestion"] = .9
    lines = [[(p.x, p.y, p.z) for p in road.geometry.points] for road in source.networks]
    scene = scene_from_lines(lines)
    bundle = make_bundle(tmp_path / "scene", scene, colorize=False,
                         region=[-30, -30, 350, 150])
    traffic = segment([lane(3.5, 1), lane(-3.5, 0, DIRECTION_BACKWARD)])
    (bundle.root / 'traffic.geojson').write_text(json.dumps({'type': 'FeatureCollection',
        'features': _traffic_features(traffic, scene.roads[-1])}), encoding='utf-8')
    bundle.manifest['sources']['traffic'] = 'traffic.geojson?revision=1'
    bundle.manifest['sourceRevisions']['traffic'] = 1
    bundle.manifest['layers']['traffic'] = True
    bundle.navigation_session = DocumentSession(source)
    bundle.manifest["navigation"] = {"schemaVersion": 1, "url": "navigation.json"}
    (bundle.root / "manifest.json").write_text(json.dumps(bundle.manifest), encoding="utf-8")
    return bundle


@pytest.fixture
def navigation_server(navigation_bundle):
    server = PreviewSceneServer(VIEWER)
    server.replace_bundle(navigation_bundle)
    yield server
    server.close()


def open_navigation(page, server):
    page.goto(server.start() + '?desktopUi=1')
    page.wait_for_function("() => window.events.some(e => e.type === 'ready')")
    load(page, server, 1)
    page.locator('.navigation-control > button').click()


def pick_point(page, endpoint, position):
    page.locator('.navigation-endpoint input').nth(endpoint).click()
    point = page.evaluate("""([x, z]) => {
        const location = [-z / 111195, x / 111195];
        __testMap.jumpTo({center: location});
        return __testMap.project(location);
    }""", position)
    page.mouse.click(point['x'], point['y'])


def choose(page, endpoint, position, road):
    pick_point(page, endpoint, position)
    page.wait_for_function("""({index, road}) => document.querySelectorAll('.navigation-endpoint-name')[index].value === road
        && document.querySelectorAll('.navigation-endpoint')[index].getAttribute('aria-pressed') === 'false'""",
        arg={"index": endpoint, "road": road or '未命名道路'})


def make_route(page, count=2):
    choose(page, 0, (20, 0), '道路11')
    choose(page, 1, (100, 80), '道路12')
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(count)
    expect(page.locator('.navigation-map-card')).to_have_count(1)


def last_route(page):
    return page.evaluate("""() => {
        const card = document.querySelector('.navigation-route-option[aria-pressed="true"], .navigation-route-card[aria-pressed="true"]');
        if (!card || card.disabled) return null;
        const candidateId = card.dataset.candidateId, profile = card.dataset.profile;
        return window.routeResults.findLast(route =>
          candidateId ? route.candidateId === candidateId : route.costProfile === profile) ?? null;
    }""")


def test_shared_layout_reflows_without_reloading_or_replanning(navigation_page, navigation_server):
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    route = last_route(page)
    assert route
    page.evaluate('window.originalMap = __testMap')
    for width, height in [(360, 720), (753, 393), (1280, 800)]:
        page.set_viewport_size(dict(width=width, height=height))
        page.wait_for_function('() => __testMap.getContainer().clientWidth === innerWidth')
        page.wait_for_function('() => !__testMap.isMoving()')
        endpoints = page.locator('.navigation-endpoints').bounding_box()
        panel = page.locator('.navigation-panel').bounding_box()
        if width == 360:
            assert panel['y'] - endpoints['y'] - endpoints['height'] > 200
        else:
            assert panel['x'] + panel['width'] < width / 2
            assert panel['x'] == endpoints['x']
        assert page.locator('.navigation-simulate').evaluate('''el => {
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
        }''')
        assert page.evaluate('originalMap === __testMap && routeQueries.length === 1')
        assert page.evaluate("events.filter(e => e.type === 'sceneLoaded').length") == 1
        assert last_route(page) == route
    page.locator('.navigation-close').click()
    page.locator('.map-settings').click()
    expect(page.locator('[data-menu-key="map_open"], .map-sizes')).to_have_count(0)
    page.keyboard.press('Escape')
    expect(page.locator('.map-menu')).to_be_hidden()


def test_driving_preference_collapses_and_recomputes_route(navigation_page, navigation_server, navigation_bundle):
    for road in navigation_bundle.navigation_session.document.networks:
        if road.id in (13, 14):
            road.level = 'MAIN'
    roads = navigation_bundle.root / 'roads.geojson'
    features = json.loads(roads.read_text(encoding='utf-8'))
    for feature in features['features']:
        feature['properties']['roadId'] += 10
    roads.write_text(json.dumps(features), encoding='utf-8')
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    page.locator('[data-profile="car-shortest"]').click()
    assert page.evaluate("""async () => (await __testMap.getSource('navigation').getData()).features
        .some(feature => feature.properties.mode === 'TURN_ARROW')""")
    toggle = page.locator('.navigation-preferences-toggle')
    chips = page.locator('.navigation-preference-chip')
    avoid_highways = page.get_by_role('button', name='不走高速', exact=True)
    prefer_highways = page.get_by_role('button', name='高速优先', exact=True)
    main_roads = page.get_by_role('button', name='大路优先', exact=True)
    congestion = page.get_by_role('button', name='躲避拥堵', exact=True)

    def result_with(*preferences, reverse=False):
        return page.wait_for_function("""({preferences, reverse}) => {
            const route = window.routeResults.findLast(route => route.costProfile === 'car-balanced');
            const keys = ['avoidHighways', 'preferHighways', 'preferMainRoads', 'avoidCongestion'];
            if (route?.edgeIds[0]?.startsWith(reverse ? 'road:12:' : 'road:11:')
                && keys.every(key => !!route[key] === preferences.includes(key))) return route;
        }""", arg={'preferences': preferences, 'reverse': reverse}).json_value()

    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('.navigation-driving-preferences')).to_be_hidden()
    toggle.click()
    expect(chips).to_have_text(['不走高速', '高速优先', '大路优先', '躲避拥堵'])
    expect(page.locator('.navigation-preference-chip[aria-pressed="false"]:enabled')).to_have_count(4)
    avoid_highways.click()
    expect(avoid_highways).to_have_attribute('aria-pressed', 'true')
    result_with('avoidHighways')
    page.keyboard.press('Escape')
    expect(page.locator('.navigation-driving-preferences')).to_be_hidden()
    expect(toggle).to_be_focused()
    expect(page.locator('.navigation-preferences-toggle.is-active')).to_be_visible()

    page.set_viewport_size({'width': 360, 'height': 740})
    page.evaluate("cslPreview.dispatch({type:'setUiAppearance',appearance:'dark'})")
    toggle.click()
    assert page.locator('.navigation-panel').evaluate('(e) => e.scrollWidth <= e.clientWidth')
    prefer_highways.click()
    expect(avoid_highways).to_have_attribute('aria-pressed', 'false')
    expect(prefer_highways).to_have_attribute('aria-pressed', 'true')
    result_with('preferHighways')
    congestion.click()
    result_with('preferHighways', 'avoidCongestion')
    avoid_highways.click()
    expect(prefer_highways).to_have_attribute('aria-pressed', 'false')
    expect(avoid_highways).to_have_attribute('aria-pressed', 'true')
    avoiding = result_with('avoidHighways', 'avoidCongestion')
    main_roads.click()
    combined = result_with('avoidHighways', 'avoidCongestion', 'preferMainRoads')
    assert combined['cost'] < avoiding['cost']
    congestion.click()
    assert result_with('avoidHighways', 'preferMainRoads')['cost'] < combined['cost']
    congestion.click()
    result_with('avoidHighways', 'avoidCongestion', 'preferMainRoads')

    page.get_by_role('button', name='互换', exact=True).click()
    result_with('avoidHighways', 'avoidCongestion', 'preferMainRoads', reverse=True)
    expect(page.locator('.navigation-preference-chip[aria-pressed="true"]')).to_have_count(3)
    expect(page.locator('.navigation-preferences-toggle.is-active')).to_be_visible()
    prefer_highways.click()
    result_with('preferHighways', 'avoidCongestion', reverse=True)
    expect(main_roads).to_have_attribute('aria-pressed', 'false')
    main_roads.click()
    result_with('preferMainRoads', 'avoidCongestion', reverse=True)
    expect(prefer_highways).to_have_attribute('aria-pressed', 'false')


@pytest.mark.parametrize('missing', ['traffic', 'road-levels'])
def test_driving_preferences_reset_to_new_city_capabilities(navigation_page, navigation_server, navigation_bundle, missing):
    page = navigation_page
    open_navigation(page, navigation_server)
    toggle = page.locator('.navigation-preferences-toggle')
    congestion = page.get_by_role('button', name='躲避拥堵', exact=True)
    main_roads = page.get_by_role('button', name='大路优先', exact=True)
    toggle.click()
    main_roads.click()
    congestion.click()
    expect(congestion).to_have_attribute('aria-pressed', 'true')

    source = navigation_bundle.navigation_session.document
    if missing == 'traffic':
        source.traffic = None
    else:
        for road in source.networks:
            road.level = None
    navigation_bundle.navigation_session = DocumentSession(source)
    navigation_bundle.scene_id = f'city-without-{missing}'
    navigation_bundle.revision = 2
    navigation_bundle.manifest.update(sceneId=navigation_bundle.scene_id, revision=2,
                                      navigation={'schemaVersion': 1, 'url': 'navigation.json?city=2'})
    (navigation_bundle.root / 'manifest.json').write_text(json.dumps(navigation_bundle.manifest), encoding='utf-8')
    load(page, navigation_server, 2)
    page.locator('.navigation-control > button').click()
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('.navigation-preferences-toggle.is-active')).to_have_count(0)
    toggle.click()
    expect(page.locator('.navigation-preference-chip[aria-pressed="false"]')).to_have_count(4)
    if missing == 'traffic':
        expect(page.locator('.navigation-preference-chip:enabled')).to_have_count(3)
        expect(congestion).to_be_disabled()
        expect(congestion).to_have_attribute('title', '躲避拥堵不可用')
    else:
        expect(congestion).to_be_enabled()
        expect(page.locator('.navigation-preference-chip:disabled')).to_have_count(3)


def test_simulation_guidance_icons_and_distance_bands(navigation_page, navigation_server, navigation_bundle):
    nodes = {1: [0, 0, 0], 2: [1500, 0, 0], 3: [1000, 0, 200], 4: [1700, 0, 0]}
    source = driving_document([(11, 1, 2, True), (12, 2, 3, True), (13, 2, 4, True)], nodes)
    for road in source.networks:
        road.display_name = f'道路{road.id}'
    navigation_bundle.navigation_session = DocumentSession(source)

    page = navigation_page
    open_navigation(page, navigation_server)
    choose(page, 0, (20, 0), '道路11')
    choose(page, 1, (1050, 180), '道路12')
    page.locator('.navigation-steps summary').click()
    expect(page.locator('.navigation-steps li > svg')).to_have_count(3)
    route = last_route(page)
    departure, turn, arrival = route['maneuvers']
    assert (departure['kind'], turn['kind'], arrival['kind']) == ('depart', 'uTurn', 'arrive')
    page.locator('.navigation-simulate').click()
    page.locator('.navigation-simulation-play').click()
    instruction = page.locator('.navigation-simulation-instruction')
    icon = instruction.locator('.navigation-simulation-turn > svg')
    expect(instruction).to_contain_text('掉头')
    original_icon = icon.element_handle()
    progress = page.locator('.navigation-simulation-progress')
    for remaining, expected in [(1008, '1.1 km'), (970, '1.0 km'), (520, '550 m'), (480, '500 m'),
                                (104, '125 m'), (95, '100 m'), (52, '60 m'), (47, '50 m'), (42, '45 m')]:
        progress.evaluate("(e, value) => { e.value = value; e.dispatchEvent(new Event('input')); }",
                          round((departure['distanceM'] - remaining) / route['distanceM'] * 1000))
        expect(instruction.locator('strong')).to_have_text(expected)
    assert icon.evaluate('(svg, original) => svg === original', original_icon)
    progress.evaluate("(e) => { e.value = e.max; e.dispatchEvent(new Event('input')); }")
    expect(instruction.locator('strong')).to_have_text('已到达')
    assert not icon.evaluate('(svg, original) => svg === original', original_icon)


def test_driving_candidates_merge_and_sort_without_query(navigation_page, navigation_server):
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    assert page.evaluate('window.routeQueries') == ['drivingCandidatesQuery']
    recommended = last_route(page)
    assert recommended['costProfile'] == 'car-balanced'
    expect(page.locator('[data-profile="car-balanced"] .navigation-route-label')).to_contain_text('最快')
    assert recommended['durationSeconds'] == pytest.approx(((recommended['distanceM']-40) / 20 + 40/2) * 1.3)
    expect(page.locator('.navigation-map-card .navigation-duration')).to_have_text('不足 1 分钟')
    assert page.locator('.navigation-panel .navigation-duration').first.evaluate('(e) => parseFloat(getComputedStyle(e).fontSize)') == 28
    expect(page.locator('.navigation-distance').first).to_have_text(f"{round(recommended['distanceM'])} m")
    expect(page.locator('.navigation-duration[title]')).to_have_count(0)
    expect(page.locator('.navigation-status')).to_be_empty()
    assert page.locator('.navigation-distance').first.evaluate('(e) => parseFloat(getComputedStyle(e).fontSize)') < 24
    expect(page.locator('.navigation-export, .navigation-information')).to_have_count(0)
    page.locator('[data-profile="car-shortest"]').click()
    shortest = last_route(page)
    assert shortest['durationSeconds'] == pytest.approx(104)
    assert shortest['distanceM'] < recommended['distanceM']
    sort = page.locator('.navigation-route-sorting')
    cards = page.locator('.navigation-route-option:enabled')
    sort.select_option('car-shortest')
    expect(cards.first).to_have_attribute('data-profile', 'car-shortest')
    sort.select_option('car-fastest')
    expect(cards.first).to_have_attribute('data-profile', 'car-balanced')
    assert last_route(page) == shortest
    assert page.evaluate('window.routeQueries.length') == 1
    assert 'includeInExports' not in shortest
    assert page.evaluate("events.filter(e => e.type === 'routeChanged').length") == 0
    screenshot(page, 'navigation-floating-light')
    page.evaluate("window.cslPreview.dispatch({type:'setUiAppearance',appearance:'dark'})")
    expect(page.locator('html')).to_have_attribute('data-ui-appearance', 'dark')
    screenshot(page, 'navigation-floating-dark')
    page.set_viewport_size({'width': 360, 'height': 740})
    panel = page.locator('.navigation-panel')
    assert panel.evaluate('(e) => e.scrollWidth <= e.clientWidth')
    bounds = panel.bounding_box()
    assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= 360
    page.locator('.navigation-steps > summary').click()
    expect(page.locator('.navigation-steps li')).not_to_have_count(0)
    screenshot(page, 'navigation-floating-narrow')
    page.locator('.navigation-heading-actions').get_by_role('button', name='清空路线', exact=True).click()
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    expect(page.locator('.navigation-steps li')).to_have_count(0)
    assert last_route(page) is None


@pytest.mark.parametrize('close_control', ['.navigation-close', '.navigation-control > button'])
def test_drag_keeps_route_choices_and_closing_clears_route(navigation_page, navigation_server, close_control):
    page = navigation_page
    open_navigation(page, navigation_server)
    page.locator('.preview-collapse-toggle').click()
    page.locator('.preview-edge-search').click()
    toggle = page.locator('.navigation-control > button')
    toggle.click()
    make_route(page)
    page.wait_for_function('() => !__testMap.isMoving()')
    center = page.evaluate('() => __testMap.getCenter().toArray()')
    page.mouse.move(820, 680)
    page.mouse.down()
    page.mouse.move(895, 685, steps=6)
    page.mouse.up()
    page.wait_for_function('(center) => !__testMap.isMoving() && __testMap.getCenter().lng !== center[0]', arg=center)
    expect(page.locator('.navigation-panel')).to_be_visible()
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    expect(page.locator('.navigation-map-card')).to_be_visible()
    assert page.evaluate("async () => (await __testMap.getSource('navigation').getData()).features.length") > 0

    page.locator(close_control).click()
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    expect(page.locator('.navigation-panel')).to_be_hidden()
    expect(page.locator('.navigation-pin, .navigation-map-card')).to_have_count(0)
    assert page.evaluate("async () => (await __testMap.getSource('navigation').getData()).features") == []
    toggle.click()
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('')
    expect(page.locator('.navigation-endpoint-name').last).to_have_value('')
    expect(page.locator('.navigation-route-option')).to_have_count(0)
    expect(page.locator('.navigation-coordinate-entry')).to_have_count(0)


@pytest.mark.parametrize('platform, expected, saved, desktop', [
    ('MacIntel', 'macos', 'winui', True),
    ('Win32', 'winui', 'macos', False),
])
def test_interface_style_follows_platform(navigation_page, navigation_server, platform, expected, saved, desktop):
    page = navigation_page
    key = 'cslmodernmap-interface-style'
    page.add_init_script(f"""
        Object.defineProperty(navigator, 'userAgentData', {{value: undefined}});
        Object.defineProperty(navigator, 'platform', {{value: {json.dumps(platform)}}});
        localStorage.setItem({json.dumps(key)}, {json.dumps(saved)});
        document.cookie = {json.dumps(f'{key}={saved}; Path=/')};
    """)
    page.goto(navigation_server.start() + ('?desktopUi=1' if desktop else ''))
    page.wait_for_function("() => window.events.some(e => e.type === 'ready')")
    load(page, navigation_server, 1)
    expect(page.locator('html')).to_have_attribute('data-interface-style', expected)
    expect(page.locator('.preview-style-settings, #preview-interface-style')).to_have_count(0)
    page.locator('.navigation-control > button').click()
    page.set_viewport_size({'width': 360, 'height': 740})
    panel = page.locator('.navigation-panel')
    expect(panel).to_be_visible()
    page.locator('.navigation-preferences-toggle').click()
    expect(panel.locator('.navigation-preference-chip:visible')).to_have_count(4)
    assert panel.evaluate('(e) => e.scrollWidth <= e.clientWidth')
    assert panel.evaluate('(e) => getComputedStyle(e).borderRadius') == ('17px' if expected == 'macos' else '8px')


def test_failed_recalculation_clears_previous_distance_and_steps(navigation_page, navigation_server):
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    choose(page, 1, (300, 50), '道路15')
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    expect(page.locator('.navigation-route-option')).to_have_count(2)
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(0)
    expect(page.locator('.navigation-distance')).to_have_count(0)
    expect(page.locator('.navigation-steps li')).to_have_count(0)
    expect(page.get_by_role('button', name='重试', exact=True)).to_be_visible()
    assert last_route(page) is None


def test_desktop_prewarm_shares_pending_fetch_and_worker_with_selection(navigation_page, navigation_server, navigation_bundle):
    page = navigation_page
    pending = []
    page.route('**/navigation.json*', lambda route: pending.append(route))
    page.goto(navigation_server.start() + '?desktopUi=1')
    page.wait_for_function("() => window.events.some(e => e.type === 'ready')")
    page.evaluate('window.holdRoutingInit = true')
    with page.expect_request('**/navigation.json'):
        load(page, navigation_server, 1)
    page.locator('.navigation-control > button').click()
    pick_point(page, 0, (20, 0))
    assert len(pending) == 1
    pending[0].continue_()
    page.wait_for_function('() => window.routingInits.length === 1')
    page.evaluate('window.releaseRoutingInit()')
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('道路11')
    navigation_bundle.manifest['revision'] = navigation_bundle.revision = 2
    navigation_bundle.manifest['navigation']['url'] = 'navigation.json?revision=2'
    (navigation_bundle.root / 'manifest.json').write_text(json.dumps(navigation_bundle.manifest), encoding='utf-8')
    load(page, navigation_server, 2)
    page.wait_for_function("() => window.events.some(e => e.type === 'scenePresentationReady' && e.revision === 2)")
    choose(page, 1, (100, 80), '道路12')
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    assert len(pending) == 1
    assert page.evaluate('window.routingInits.length') == 1


def test_city_switch_aborts_old_navigation_prewarm(navigation_page, navigation_server, navigation_bundle):
    page = navigation_page
    page.route('**/navigation.json', lambda route: None)
    page.goto(navigation_server.start() + '?desktopUi=1')
    page.wait_for_function("() => window.events.some(e => e.type === 'ready')")
    with page.expect_request('**/navigation.json'):
        load(page, navigation_server, 1)
    package = {**navigation_bundle.navigation_payload(), 'snapshotId': 'next-city-snapshot'}
    navigation_bundle.navigation_session = SimpleNamespace(navigation=lambda: package)
    navigation_bundle.manifest.update(sceneId='next-city', revision=2,
                                      navigation={'schemaVersion': 1, 'url': 'navigation.json?city=2'})
    (navigation_bundle.root / 'manifest.json').write_text(json.dumps(navigation_bundle.manifest), encoding='utf-8')
    with page.expect_event('requestfailed', predicate=lambda request: request.url.endswith('/navigation.json')):
        load(page, navigation_server, 2)
    page.wait_for_function("() => window.routingInits[0]?.snapshotId === 'next-city-snapshot'")
    expect(page.locator('.navigation-panel')).to_be_hidden()
    page.locator('.navigation-control > button').click()
    make_route(page)
    assert page.evaluate('window.routingInits.length') == 1


def test_cancel_retry_and_city_switch_discard_pending_results(navigation_page, navigation_server, navigation_bundle):
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    page.evaluate('window.holdQueries = true')
    page.get_by_role('button', name='互换', exact=True).click()
    expect(page.locator('.navigation-duration').first).to_have_text('正在查找道路路线…')
    page.get_by_role('button', name='取消', exact=True).click()
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    assert last_route(page) is None
    page.evaluate('window.holdQueries = false')
    page.get_by_role('button', name='重试', exact=True).click()
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    page.evaluate('window.holdQueries = true')
    page.get_by_role('button', name='互换', exact=True).click()
    expect(page.locator('.navigation-duration').first).to_have_text('正在查找道路路线…')
    navigation_bundle.manifest.update(sceneId='another-city', revision=2)
    navigation_bundle.scene_id = 'another-city'
    navigation_bundle.revision = 2
    (navigation_bundle.root / 'manifest.json').write_text(json.dumps(navigation_bundle.manifest), encoding='utf-8')
    load(page, navigation_server, 2)
    expect(page.locator('.navigation-panel')).to_be_hidden()
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    assert last_route(page) is None
    page.locator('.navigation-control > button').click()
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('')
    expect(page.locator('.navigation-endpoint-name').last).to_have_value('')


def test_local_offline_html_keeps_routes_after_missing_navigation_geometry(tmp_path, navigation_page, navigation_bundle):
    from csmodernmap.export_clip import clip_scene_payload
    from test_preview_3d_browser import instrument

    payload = payload_from_preview_bundle(navigation_bundle)
    navigation = payload["embedded"]["sources"]["navigation.json"]
    road = next(edge for edge in navigation["edges"] if edge["sourceSegmentId"] == "15")
    del navigation["geometries"][road["geometryRef"]]
    clipped = clip_scene_payload(payload, [-10, -10, 320, 120])
    assert clipped["manifest"]["navigationIncomplete"]

    output = tmp_path / "local-navigation.html"
    output.write_text(instrument(render_export_html(clipped, VIEWER)), encoding="utf-8")
    navigation_page.context.set_offline(True)
    navigation_page.goto(output.as_uri())
    navigation_page.locator(".navigation-control > button").click()
    expect(navigation_page.locator(".navigation-export-notice")).to_be_visible()
    make_route(navigation_page)
    expect(navigation_page.locator(".navigation-map-card")).to_be_visible()
    assert last_route(navigation_page)["distanceM"] > 0


def test_offline_html_omits_selection_and_recomputes_choices(tmp_path, navigation_page, navigation_server, navigation_bundle):
    from test_preview_3d_browser import instrument
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    page.locator('[data-profile="car-shortest"]').click()
    payload = payload_from_preview_bundle(navigation_bundle)
    assert 'navigationRoute' not in payload['manifest']
    output = tmp_path / 'navigation.html'
    output.write_text(instrument(render_export_html(payload, VIEWER)), encoding='utf-8')
    page.context.set_offline(True)
    page.goto(output.as_uri())
    page.wait_for_function('() => window.routingInits.length === 1')
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    expect(page.locator('.navigation-pin')).to_have_count(0)
    page.locator('.navigation-control > button').click()
    make_route(page)
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    expect(page.locator('[data-profile="car-balanced"]')).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('input[data-layer="traffic"]')).to_be_checked()
    assert page.evaluate('window.__CSL_SCENE__.manifest.layers.traffic') is True
    expect(page.locator('.navigation-map-card .navigation-duration')).to_have_text('不足 1 分钟')
    page.locator('[data-profile="car-balanced"]').click()
    expect(page.locator('[data-profile="car-balanced"]')).to_have_attribute('aria-pressed', 'true')
    assert page.evaluate('window.routeQueries.length') == 1
    assert page.evaluate('window.routingInits.length') == 1


def test_legacy_snapshot_supports_shortest_and_fastest(navigation_page, navigation_server, navigation_bundle):
    package = navigation_bundle.navigation_payload().copy()
    package.pop('costModel')
    package.pop('durationModel')
    navigation_bundle.navigation_session = SimpleNamespace(navigation=lambda: package)
    page = navigation_page
    open_navigation(page, navigation_server)
    choose(page, 0, (20, 0), '道路11')
    choose(page, 1, (100, 80), '道路12')
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    expect(page.locator('[data-profile="car-balanced"]')).to_have_count(0)
    expect(page.locator('.navigation-route-sorting option')).to_have_count(2)
    expect(page.locator('.navigation-route-sorting')).to_have_value('car-shortest')
    assert page.evaluate('window.routeQueries') == ['drivingCandidatesQuery']
    assert last_route(page)['costProfile'] == 'car-shortest'
    assert last_route(page)['durationSeconds'] == pytest.approx(104)
    expect(page.locator('.navigation-map-card .navigation-duration')).to_have_text('约 2 分钟')
    page.locator('.navigation-preferences-toggle').click()
    expect(page.locator('.navigation-preference-chip:disabled')).to_have_count(4)


@pytest.mark.parametrize('congestion, seconds, label', [
    (1, 149.76, '约 3 分钟'),
    (None, 12.48, '不足 1 分钟'),
    (0, 160 * 1.3 / 30, '不足 1 分钟'),
])
def test_traffic_duration_states(navigation_page, navigation_server, navigation_bundle, congestion, seconds, label):
    package = navigation_bundle.navigation_payload().copy()
    assert package['durationModel'] == 'car-speed-traffic-v2'
    package['edges'] = [{**edge, 'congestion': congestion, 'speedLimitMps': 30} for edge in package['edges']]
    navigation_bundle.navigation_session = SimpleNamespace(navigation=lambda: package)
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    page.locator('[data-profile="car-shortest"]').click()
    assert last_route(page)['durationSeconds'] == pytest.approx(seconds)
    expect(page.locator('.navigation-map-card .navigation-duration')).to_have_text(label)
    expect(page.locator('.navigation-status')).to_be_empty()


def test_planning_preserves_traffic_visibility(navigation_page, navigation_server):
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page)
    page.locator('[data-profile="car-shortest"]').click()
    assert page.evaluate("window.events.filter(e => e.type === 'navigationStarted').length") == 0
    page.get_by_role('button', name='互换', exact=True).click()
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    page.locator('.navigation-endpoint').first.click()
    assert page.evaluate("window.events.filter(e => e.type === 'navigationStarted').length") == 0
    assert not page.evaluate("window.events.filter(e => e.type === 'renderError')")


@pytest.mark.parametrize('speed, label', [(1, '约 4 分钟'), (.04, '约 1 小时 27 分钟'), (None, '不足 1 分钟')])
def test_duration_labels_and_missing_speed(navigation_page, navigation_server, navigation_bundle, speed, label):
    package = navigation_bundle.navigation_payload().copy()
    package['edges'] = [{**edge, 'speedLimitMps': speed, 'congestion': 0, 'recommendedCostPerMeter': 1}
                        for edge in package['edges']]
    navigation_bundle.navigation_session = SimpleNamespace(navigation=lambda: package)
    page = navigation_page
    open_navigation(page, navigation_server)
    make_route(page, count=1)
    expect(page.locator('.navigation-map-card .navigation-duration')).to_have_text(label)
    if speed == .04:
        page.set_viewport_size({'width': 360, 'height': 740})
        assert page.locator('.navigation-panel').evaluate('(e) => e.scrollWidth <= e.clientWidth')
        screenshot(page, 'navigation-duration-hours-narrow')
    if speed is None:
        assert last_route(page)['durationSeconds'] > 0
        expect(page.locator('.navigation-distance').first).to_have_text('160 m')
        expect(page.locator('.navigation-status')).to_be_empty()


def test_planning_preserves_pending_traffic_fetch(navigation_page, navigation_server, navigation_bundle):
    page = navigation_page
    open_navigation(page, navigation_server)
    page.evaluate("window.cslPreview.dispatch({type:'setLayerVisibility',layer:'traffic',visible:false})")
    page.locator('.navigation-control > button').click()
    pending = []
    page.route('**/traffic.geojson*', lambda route: pending.append(route))
    page.evaluate("() => {void window.cslPreview.dispatch({type:'setLayerVisibility',layer:'traffic',visible:true})}")
    page.wait_for_timeout(150)
    assert len(pending) == 1
    page.locator('.navigation-control > button').click()
    pending[0].fulfill(body=(navigation_bundle.root / 'traffic.geojson').read_text(encoding='utf-8'),
                       content_type='application/json')
    page.wait_for_function("() => !!__testMap.getSource('traffic') && __testMap.isSourceLoaded('traffic')")
    assert not page.evaluate("window.events.filter(e => e.type === 'renderError')")
    assert not page.evaluate("window.events.filter(e => e.type === 'navigationStarted')")


def test_building_click_selects_nearest_road_and_keeps_place(navigation_page, navigation_server, navigation_bundle):
    from csmodernmap.preview_scene import world_to_geo
    building = {"type": "Feature", "properties": {"buildingId": 71, "name": "中央图书馆"},
                "geometry": {"type": "Polygon", "coordinates": [[world_to_geo(x, z)
                    for x, z in [(140, 40), (180, 40), (180, 80), (140, 80), (140, 40)]]]}}
    (navigation_bundle.root / 'buildings.geojson').write_text(json.dumps({"type": "FeatureCollection", "features": [building]}), encoding='utf-8')
    navigation_bundle.manifest['sources']['buildings'] = 'buildings.geojson?revision=1'
    navigation_bundle.manifest['layers']['building'] = True
    navigation_bundle.manifest['renderStack'].append('building')
    (navigation_bundle.root / 'manifest.json').write_text(json.dumps(navigation_bundle.manifest), encoding='utf-8')
    page = navigation_page
    open_navigation(page, navigation_server)
    page.locator('.navigation-endpoint').first.click()
    page.mouse.click(550, 450)
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('中央图书馆')
    expect(page.locator('.navigation-endpoint-access')).to_have_count(0)
    expect(page.locator('.navigation-candidates button')).to_have_count(0)
    expect(page.locator('.navigation-pin.origin')).to_have_count(1)
    choose(page, 1, (20, 0), '道路11')
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(2)
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('中央图书馆')
    screenshot(page, 'navigation-building-selected')
    expect(page.get_by_text('更换接入道路', exact=True)).to_have_count(0)
    page.locator('#navigation-origin').click()
    page.get_by_role('button', name='取消', exact=True).click()
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('中央图书馆')


def test_transit_mode_transfer_details_and_offline_html(tmp_path, navigation_page, navigation_server, navigation_bundle):
    from test_navigation_transit import transit_document
    from test_preview_3d_browser import instrument
    source = transit_document()
    for road in source.networks:
        road.display_name = f'道路{road.id}'
    navigation_bundle.navigation_session = DocumentSession(source)
    page = navigation_page
    open_navigation(page, navigation_server)
    page.get_by_role('button', name='公共交通', exact=True).click()
    expect(page.locator('.navigation-preferences-toggle')).to_be_hidden()
    choose(page, 0, (20, 0), '道路11')
    choose(page, 1, (5980, 0), '道路12')
    expect(page.locator('[data-profile="transit"]:enabled')).to_have_count(1)
    expect(page.locator('.navigation-duration')).to_have_text('16 分钟')
    expect(page.locator('.navigation-choice .navigation-distance')).to_have_text('5.98 km · 1 次换乘 · 步行 180 m')
    expect(page.locator('.navigation-choice .navigation-line-capsule')).to_have_text(['一号线', '二号线'])
    expect(page.locator('.navigation-status')).to_be_empty()
    expect(page.locator('.navigation-duration[title]')).to_have_count(0)
    page.get_by_role('button', name='查看整条路线', exact=True).click()
    page.locator('.navigation-open-details').click()
    expect(page.locator('.navigation-transit-total')).to_have_text('16 分钟')
    expect(page.locator('.navigation-transit-total[title]')).to_have_count(0)
    expect(page.locator('.navigation-timeline-row.boarding')).to_have_count(2)
    expect(page.locator('.navigation-timeline-row.alighting')).to_have_count(2)
    expect(page.locator('.navigation-itinerary')).to_contain_text('站内换乘，2 分钟')
    expect(page.locator('.navigation-itinerary')).to_contain_text('预计候车 1 分钟')
    screenshot(page, 'navigation-transit-transfer')
    page.evaluate("window.cslPreview.dispatch({type:'setUiAppearance',appearance:'dark'})")
    screenshot(page, 'navigation-transit-dark')
    page.set_viewport_size({'width': 360, 'height': 740})
    assert page.locator('.navigation-panel').evaluate('(e) => e.scrollWidth <= e.clientWidth')
    screenshot(page, 'navigation-transit-narrow')
    page.keyboard.press('Escape')
    expect(page.locator('.navigation-open-details')).to_be_focused()
    page.set_viewport_size({'width': 1100, 'height': 900})
    payload = payload_from_preview_bundle(navigation_bundle)
    output = tmp_path / 'transit.html'
    output.write_text(instrument(render_export_html(payload, VIEWER)), encoding='utf-8')
    page.context.set_offline(True)
    page.goto(output.as_uri())
    expect(page.locator('.navigation-route-card')).to_have_count(0)
    page.locator('.navigation-control > button').click()
    page.get_by_role('button', name='公共交通', exact=True).click()
    choose(page, 0, (20, 0), '道路11')
    choose(page, 1, (5980, 0), '道路12')
    expect(page.locator('[data-profile="transit"]:enabled')).to_have_count(1)
    expect(page.locator('.navigation-duration')).to_have_text('16 分钟')
    expect(page.locator('.navigation-choice .navigation-distance')).to_have_text('5.98 km · 1 次换乘 · 步行 180 m')
    page.get_by_role('button', name='驾车', exact=True).click()
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(1)
    assert last_route(page)['costProfile'] == 'car-balanced'
    toggle = page.locator('.navigation-preferences-toggle')
    expect(toggle).to_have_attribute('aria-expanded', 'false')
    toggle.click()
    main_roads = page.get_by_role('button', name='大路优先', exact=True)
    main_roads.click()
    page.wait_for_function("() => window.routeResults.at(-1)?.preferMainRoads === true")
    page.get_by_role('button', name='公共交通', exact=True).click()
    expect(toggle).to_be_hidden()
    expect(page.locator('[data-profile="transit"]:enabled')).to_have_count(1)
    page.get_by_role('button', name='驾车', exact=True).click()
    expect(page.locator('.navigation-route-option:enabled')).to_have_count(1)
    expect(page.locator('.navigation-preferences-toggle.is-active')).to_be_visible()
    toggle.click()
    expect(main_roads).to_have_attribute('aria-pressed', 'true')
    assert last_route(page)['preferMainRoads'] is True


def test_preview_controls_switch_to_each_shipped_language(navigation_page, navigation_server):
    page = navigation_page
    open_navigation(page, navigation_server)
    catalogs = VIEWER.parent / 'src' / 'locales'
    languages = json.loads((VIEWER.parents[1] / 'resources/i18n/languages.json').read_text(encoding='utf-8'))
    keys = json.loads((catalogs / 'en.json').read_text(encoding='utf-8')).keys()
    preference_keys = ('avoidHighways', 'preferHighways', 'preferMainRoads', 'avoidCongestion')
    page.set_viewport_size({'width': 360, 'height': 740})
    page.locator('.navigation-preferences-toggle').click()
    for option in languages:
        path = catalogs / (option['code'] + '.json')
        messages = json.loads(path.read_text(encoding='utf-8'))
        assert messages.keys() == keys
        page.evaluate("language => window.cslPreview.dispatch({type: 'setLanguage', language})", path.stem)
        expect(page.locator("button[data-preview-icon='zoom-in'] .preview-button-label").first).to_have_text(
            messages['controls_zoomIn'])
        expect(page.locator("button[data-preview-icon='3d-cube-sphere']").first).to_have_attribute(
            'aria-label', messages['preview3d_title'])
        expect(page.locator('.navigation-swap')).to_have_attribute('aria-label', messages['navigation_swap'])
        expect(page.locator('.navigation-preferences-toggle .preview-button-label')).to_have_text(messages['navigation_preferences'])
        expect(page.locator('.navigation-preference-chip .preview-button-label')).to_have_text(
            [messages[f'navigation_{key}'] for key in preference_keys])
        assert page.locator('.navigation-panel').evaluate('(e) => e.scrollWidth <= e.clientWidth')


def test_open_empty_search_survives_same_city_refresh(navigation_page, navigation_server, navigation_bundle):
    page = navigation_page
    page.goto(navigation_server.start() + "?desktopUi=1")
    page.wait_for_function("window.events.some(e => e.type === 'ready')")
    load(page, navigation_server, 1)
    search = page.locator(".preview-search input")
    search.fill("no matching place")
    expect(page.locator(".preview-search-status")).to_be_visible()

    navigation_bundle.manifest["revision"] = 2
    navigation_bundle.revision = 2
    (navigation_bundle.root / "manifest.json").write_text(
        json.dumps(navigation_bundle.manifest), encoding="utf-8")
    load(page, navigation_server, 2)
    expect(search).to_have_value("no matching place")
    expect(page.locator(".preview-search-status")).to_be_visible()
