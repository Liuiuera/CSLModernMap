"""Exercise the web settings on the built preview and a standalone HTML map."""
import json
import pytest

from csmodernmap.cmm import DocumentSession, MapDocument
from csmodernmap.preview_scene import world_to_geo
from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html
from test_navigation_transit import transit_document
from test_navigation_ui_browser import (VIEWER, choose, expect, load, make_route, navigation_bundle,
    navigation_page, navigation_server, open_navigation, pytestmark)
from test_preview_3d_browser import expose_map, instrument


def style_picker(page):
    settings = page.locator('.preview-style-settings')
    if not settings.evaluate('(el) => el.open'):
        settings.locator('summary').click()
    return settings.get_by_role('combobox')


def test_map_transit_types_filter_lines_and_shared_stops_without_navigation(tmp_path, navigation_page, navigation_bundle):
    bundle, page = navigation_bundle, navigation_page
    lines = [{'type': 'Feature', 'properties': {'featureId': f'line:{i}', 'lineId': i, 'kind': kind, 'color': '#009955'},
              'geometry': {'type': 'LineString', 'coordinates': [world_to_geo(x, i * 10) for x in (-40, 40)]}}
             for i, kind in [(1, 'bus'), (2, 'metro')]]
    stops = [{'type': 'Feature', 'properties': {'featureId': name, 'stationId': name, 'servingLineIds': serving},
              'geometry': {'type': 'Point', 'coordinates': world_to_geo(x, 10)}}
             for name, x, serving in [('shared', 0, [1, 2]), ('bus-only', 30, [1])]]
    for name, features in [('transit', lines), ('stations', stops)]:
        filename = name + '.geojson'
        (bundle.root / filename).write_text(json.dumps({'type': 'FeatureCollection', 'features': features}))
        bundle.manifest['sources'][name] = filename
    bundle.manifest['layers']['metro'] = True
    html = tmp_path / 'map-types.html'
    html.write_text(instrument(render_export_html(payload_from_preview_bundle(bundle, navigation_enabled=False), VIEWER)), encoding='utf-8')
    page.context.set_offline(True)
    page.goto(html.as_uri())
    page.locator('.preview-layers > button').click()
    menu = page.locator('.preview-map-transit-modes')
    menu.locator('summary').click()
    bus, metro = [menu.get_by_role('checkbox', name=name, exact=True) for name in ('公交', '地铁')]

    def visible(layer, field):
        return set(page.evaluate("""async ([layer,field]) => {
            if (!__testMap.loaded() || __testMap.isMoving()) await __testMap.once('idle');
            return __testMap.queryRenderedFeatures({layers:[layer]}).map(f => f.properties[field]);
        }""", [layer, field]))

    assert visible('transit', 'kind') == {'bus', 'metro'}
    bus.uncheck()
    assert visible('transit', 'kind') == {'metro'}
    assert visible('stations', 'stationId') == {'shared'}
    metro.uncheck()
    assert not visible('transit', 'kind') and not visible('stations', 'stationId')
    master = page.locator('.preview-layer-panel input[data-layer=metro]')
    master.uncheck()
    expect(menu).to_be_hidden()
    master.check()
    expect(bus).not_to_be_checked()
    expect(metro).not_to_be_checked()
    bus.check()
    assert visible('transit', 'kind') == {'bus'}
    assert visible('stations', 'stationId') == {'shared', 'bus-only'}


def test_hide_other_transit_lines_preserves_ridden_sections(navigation_page, navigation_server, navigation_bundle):
    page, bundle = navigation_page, navigation_bundle
    bundle.navigation_session = DocumentSession(transit_document())
    # Line 1 continues past the transfer at x=3000. Line 3 is unrelated to the itinerary.
    features = [{'type': 'Feature', 'properties': {'featureId': f'line:{i}', 'lineId': i, 'color': '#993333'},
                 'geometry': {'type': 'LineString', 'coordinates': [world_to_geo(x, z) for x in (0, 6000)]}}
                for i, z in [(1, 10), (3, 100)]]
    (bundle.root / 'transit.geojson').write_text(json.dumps({'type': 'FeatureCollection', 'features': features}))
    bundle.manifest['sources']['transit'] = 'transit.geojson'
    bundle.manifest['sourceRevisions']['transit'] = 1
    bundle.manifest['layers']['metro'] = True
    (bundle.root / 'manifest.json').write_text(json.dumps(bundle.manifest), encoding='utf-8')
    expose_map(page)
    open_navigation(page, navigation_server)
    focus = page.get_by_role('checkbox', name='隐藏其他公共交通线路')
    expect(focus).to_be_hidden()
    page.locator('button[data-mode="transit"]').click()
    choose(page, 0, '20, 0', '')
    choose(page, 1, '5980, 0', '')
    expect(focus).to_be_visible()
    expect(focus).not_to_be_checked()
    page.locator('.navigation-fit').click()
    network = "__testMap.queryRenderedFeatures({layers:['transit','tv-line']}).length"
    rides = "__testMap.queryRenderedFeatures({layers:['navigation-transit','navigation-schematic']}).length"

    def rendered(condition):
        page.evaluate("async () => { if (!__testMap.loaded() || __testMap.isMoving()) await __testMap.once('idle'); }")
        return page.evaluate(condition)

    assert rendered(f'{network} > 0 && {rides} > 0')
    queries = page.evaluate('window.transitBatchQueries')
    focus.check()
    assert rendered(f'{network} === 0 && {rides} > 0')
    sections = page.evaluate("""async () => (await __testMap.getSource('navigation').getData()).features
        .filter(f => f.properties.mode === 'RIDE').map(f => [f.geometry.coordinates[0], f.geometry.coordinates.at(-1)])""")
    for section, (start, end) in zip(sections, [(100, 3000), (3000, 5900)], strict=True):
        assert section[0] == pytest.approx(world_to_geo(start, 10))
        assert section[1] == pytest.approx(world_to_geo(end, 10))
    page.locator('.navigation-open-details').click()
    expect(focus).to_be_checked()
    focus.uncheck()
    assert rendered(f'{network} > 0')
    assert page.evaluate('window.transitBatchQueries') == queries
    focus.check()
    page.locator('.navigation-back').click()
    page.locator('.navigation-clear').click()
    expect(focus).to_be_hidden()
    assert rendered(f'{network} > 0 && {rides} === 0')


def platform(page, name):
    page.add_init_script(f"""
        Object.defineProperty(navigator, 'userAgentData', {{value: undefined}});
        Object.defineProperty(navigator, 'platform', {{value: {json.dumps(name)}}});
    """)


def test_preview_style_preserves_route_and_survives_reload(navigation_page, navigation_server):
    page = navigation_page
    platform(page, 'Win32')
    open_navigation(page, navigation_server)
    make_route(page)
    selected = page.locator('.navigation-route-option[aria-pressed=true]')
    selected.click()
    panel = page.locator('.navigation-panel')
    expect(page.locator('html')).to_have_attribute('data-interface-style', 'winui')
    assert panel.evaluate('e => getComputedStyle(e).borderRadius') == '8px'
    query_count = page.evaluate('routeQueries.length')
    style_picker(page).select_option('macos')
    assert panel.evaluate('e => getComputedStyle(e).borderRadius') == '17px'
    expect(selected).to_have_attribute('data-profile', 'car-balanced')
    assert page.evaluate('routeQueries.length') == query_count
    page.set_viewport_size({'width': 360, 'height': 740})
    style_picker(page).select_option('winui')
    style_picker(page).select_option('macos')
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-interface-style', 'macos')


def test_offline_reader_platform_and_dark_style(tmp_path, navigation_page, navigation_bundle):
    page = navigation_page
    platform(page, 'MacIntel')
    page.emulate_media(color_scheme='dark')
    page.set_viewport_size({'width': 360, 'height': 740})
    html = tmp_path / 'map.html'
    html.write_text(render_export_html(payload_from_preview_bundle(navigation_bundle), VIEWER), encoding='utf-8')
    page.context.set_offline(True)
    page.goto(html.as_uri())
    expect(page.locator('html')).to_have_attribute('data-interface-style', 'macos')
    expect(page.locator('html')).to_have_attribute('data-ui-appearance', 'dark')
    picker = style_picker(page)
    assert picker.evaluate('e => e.getBoundingClientRect().left >= 0 && e.getBoundingClientRect().right <= innerWidth')
    picker.select_option('winui')
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-interface-style', 'winui')
    expect(page.locator('html')).to_have_attribute('data-ui-appearance', 'dark')


@pytest.mark.parametrize('kind,poi_on', [('BUS', True), ('FERRY', False)])
def test_station_to_line_keeps_stop_order_and_style(navigation_page, navigation_bundle, navigation_server, kind, poi_on):
    page, bundle = navigation_page, navigation_bundle
    source = transit_document().to_dict()
    source['transit_lines'][0]['kind'] = kind
    source['routes'][0].update(stop_ids=[21, 22, 23, 22, 21], is_closed=True)
    source['stops'][1]['name']['text'] = '站21'
    bundle.navigation_session = DocumentSession(MapDocument.from_dict(source))
    point = world_to_geo(120, 30)
    station = {'type':'Feature', 'properties':{'featureId':'station:S', 'stationId':'S', 'geometryRole':'station',
        'memberStopIds':[21], 'servingLineIds':[1], 'name':'中央站'}, 'geometry':{'type':'Point','coordinates':point}}
    line = {'type':'Feature','properties':{'featureId':'route:1', 'lineId':1, 'routeId':1,
        'geometryRole':'transit-line', 'kind':kind.lower(), 'name':'一号线', 'color':'#ffdd22'},
        'geometry':{'type':'LineString','coordinates':[point,world_to_geo(240, 15)]}}
    for name, feature in [('transit',line), ('stations',station)]:
        filename = name + '.geojson'
        (bundle.root / filename).write_text(json.dumps({'type':'FeatureCollection','features':[feature]}), encoding='utf-8')
        bundle.manifest['sources'][name] = filename
        bundle.manifest['sourceRevisions'][name] = 1
    bundle.manifest['layers']['metro'] = True
    (bundle.root / 'manifest.json').write_text(json.dumps(bundle.manifest),encoding='utf-8')
    expose_map(page)
    load(page, navigation_server, 1)
    set_pois = "visible => window.cslPreview.dispatch({type:'setLayerVisibility', layer:'poi', visible})"
    page.evaluate(set_pois, poi_on)
    poi_filter = "() => window.__testMap.getFilter('pois')"
    widths = "() => ['transit','tv-line','search-selection-line'].map(id => window.__testMap.getPaintProperty(id,'line-width'))"
    before_pois = page.evaluate(poi_filter)
    before_widths = page.evaluate(widths)
    pixel = page.evaluate('p => {const {x,y} = window.__testMap.project(p); return [x,y]}', point)
    page.mouse.click(*pixel)
    details = page.locator('.preview-transit-details')
    expect(details.get_by_role('heading', level=2)).to_have_text('中央站')
    expect(details.get_by_role('heading', level=3)).to_have_text('公交' if kind == 'BUS' else '公共交通')
    details.get_by_role('button', name='关闭').click()
    search = page.locator('.preview-search input')
    search.fill('中央站')
    search.press('Enter')
    expect(details.get_by_role('heading', level=2)).to_have_text('中央站')
    details.get_by_role('button', name='一号线').click()
    titles = details.locator('.navigation-event-title')
    current = details.get_by_text('本站', exact=True)
    expect(titles).to_have_text(['站 21', '站 21', '站 23'])
    expect(details.locator('.preview-line-summary')).to_contain_text('3 站')
    elapsed = details.locator('.preview-stop-elapsed')
    if kind == 'BUS':
        assert [int(s.split('分')[0].strip()) for s in elapsed.all_text_contents()] == [0, 7, 14]
        expect(details.locator('.preview-line-summary')).to_contain_text('约 14 分钟')
    else:
        expect(elapsed).to_have_count(0)
        expect(details.locator('.preview-line-summary')).to_contain_text('暂无预计用时')
    assert page.evaluate(poi_filter) == ['==', ['get', 'featureId'], '']
    assert page.evaluate(widths) == before_widths
    assert page.evaluate("window.__testMap.getPaintProperty('transit','line-color')") == '#e1e3e5'
    assert page.evaluate("window.__testMap.getSource('search-selection').getData().then(d=>d.features[0].properties.lineColor)") == '#ffdd22'
    expect(current).to_have_count(1)
    expect(details.locator('li').first).to_contain_text('本站')
    direction = details.get_by_role('combobox', name='线路方向')
    highlight = "() => window.__testMap.getSource('search-selection').getData().then(d => d.features[0].geometry.coordinates)"
    outbound = page.evaluate(highlight)
    direction.select_option('1')
    expect(titles).to_have_text(['站 23', '站 21', '站 21'])
    expect(details.locator('li').last).to_contain_text('本站')
    assert page.evaluate(highlight) == list(reversed(outbound))
    style_picker(page).select_option('macos')
    expect(details.get_by_role('heading', level=2)).to_have_text('一号线')
    expect(direction).to_have_value('1')
    page.set_viewport_size({'width': 360, 'height': 450})
    scroll = details.locator('.navigation-station-lines')
    assert scroll.evaluate('e => { e.scrollTop = e.scrollHeight; return e.scrollTop > 0; }')
    expect(details.get_by_role('button', name='返回')).to_be_in_viewport()
    details.get_by_role('button', name='返回').click()
    assert page.evaluate(poi_filter) == before_pois
    assert page.evaluate("window.__testMap.getPaintProperty('transit','line-color')") == ['get', 'color']
    assert page.evaluate("window.__testMap.getLayoutProperty('pois','visibility')") == ('visible' if poi_on else 'none')
    if poi_on:
        details.get_by_role('button', name='一号线').click()
        page.evaluate(set_pois, False)
        details.get_by_role('button', name='返回').click()
        assert page.evaluate("window.__testMap.getLayoutProperty('pois','visibility')") == 'none'
    expect(details.get_by_role('heading', level=2)).to_have_text('中央站')
    expect(details.get_by_role('button', name='一号线')).to_be_focused()
    details.get_by_role('button', name='选择起点').click()
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('中央站')
    expect(page.locator('[data-mode="transit"]')).to_have_attribute('aria-pressed', 'true')
