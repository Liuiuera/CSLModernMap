"""Exercise the web settings on the built preview and a standalone HTML map."""
import json

from csmodernmap.cmm import DocumentSession
from csmodernmap.preview_scene import world_to_geo
from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html
from test_navigation_transit import transit_document
from test_navigation_ui_browser import (VIEWER, expect, load, make_route, navigation_bundle,
    navigation_page, navigation_server, open_navigation, pytestmark)
from test_preview_3d_browser import expose_map


def style_picker(page):
    settings = page.locator('.preview-style-settings')
    if not settings.evaluate('(el) => el.open'):
        settings.locator('summary').click()
    return settings.get_by_role('combobox')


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


def test_station_to_line_keeps_stop_order_and_style(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    bundle.navigation_session = DocumentSession(transit_document())
    point = world_to_geo(120, 30)
    station = {'type':'Feature', 'properties':{'featureId':'station:S', 'stationId':'S', 'geometryRole':'station',
        'memberStopIds':[21], 'servingLineIds':[1], 'name':'中央站'}, 'geometry':{'type':'Point','coordinates':point}}
    line = {'type':'Feature','properties':{'featureId':'route:1', 'lineId':1, 'routeId':1,
        'geometryRole':'transit-line', 'kind':'bus', 'name':'一号线', 'color':'#ffdd22'},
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
    pixel = page.evaluate('p => {const {x,y} = window.__testMap.project(p); return [x,y]}', point)
    page.mouse.click(*pixel)
    details = page.locator('.preview-transit-details')
    expect(details.get_by_role('heading')).to_have_text('中央站')
    details.get_by_role('button', name='一号线').click()
    expect(details.locator('ol > li')).to_have_count(2)
    expect(details.locator('li').first).to_have_text('站21')
    expect(details.locator('li').last).to_contain_text('站22')
    style_picker(page).select_option('macos')
    expect(details.get_by_role('heading')).to_have_text('一号线')
    details.get_by_role('button', name='返回').click()
    expect(details.get_by_role('heading')).to_have_text('中央站')
    details.get_by_role('button', name='选择起点').click()
    expect(page.locator('.navigation-endpoint-name').first).to_have_value('中央站')
    expect(page.locator('[data-mode="transit"]')).to_have_attribute('aria-pressed', 'true')
