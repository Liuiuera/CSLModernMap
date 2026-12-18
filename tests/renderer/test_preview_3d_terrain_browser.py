"""Desktop terrain integration against the built Viewer and a sloping CMM grid."""
import base64
import json
import os
import struct

import pytest
from PIL import Image

from browser_support import load, screenshot
from test_navigation_ui_browser import (navigation_page, navigation_bundle, navigation_server,
                                        open_navigation, make_route, expect)
from test_preview_3d_browser import buildings, expose_map, instrument, settle_camera, VIEWER
from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html
from csmodernmap.preview_scene import world_to_geo

pytestmark = [pytest.mark.browser, pytest.mark.skipif(
    os.environ.get("CSL_PREVIEW_BROWSER_TEST") != "1", reason="opt-in WebGL test")]


def ring(x0, z0, x1, z1):
    return [world_to_geo(x, z) for x, z in [(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)]]


def area(area_id, geometry, palette=0):
    return {'type': 'Feature', 'id': area_id, 'geometry': geometry, 'properties': {
        'areaId': area_id, 'featureId': f'area:{area_id}', 'name': f'Area {area_id}', 'paletteIndex': palette}}


def pixel(page, wx, wz):
    value = page.evaluate('geo => { const {x,y}=__testMap.project(geo); return [x,y]; }', world_to_geo(wx, wz))
    return tuple(round(v) for v in value)


def frame(page, name):
    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
    return screenshot(page, name)


def save_manifest(bundle):
    (bundle.root / 'manifest.json').write_text(json.dumps(bundle.manifest), encoding='utf-8')


def terrain_scene(page, bundle):
    buildings(bundle)
    expose_map(page)
    bundle.manifest['layers'].update(traffic=False, terrain=True)
    bundle.manifest['preview3d'] = {'url': 'slope.json'}
    bundle.manifest['theme']['road']['levels']['test:1']['fill'] = '#ee1122'
    path = bundle.root / 'roads.geojson'
    roads = json.loads(path.read_text(encoding='utf-8'))
    ids = sorted({f['properties']['roadId'] for f in roads['features']})
    tunnel_id, bridge_id = ids[2], ids[4]
    for feature in roads['features']:
        props = feature['properties']
        if props['roadId'] == bridge_id:
            props['styleKey'] = 'test:1'
        elif props['roadId'] == tunnel_id:
            props['mode'] = 'tunnel'
    path.write_text(json.dumps(roads), encoding='utf-8')
    heights = [40 + .10*x + .04*z for z in range(-200, 500, 10) for x in range(-200, 500, 10)]
    terrain = dict(cols=70, rows=70, origin=[-205, -205], cell=10,
                   heights=base64.b64encode(struct.pack(f'<{len(heights)}f', *heights)).decode())
    bridge = dict(id=bridge_id, start=5, end=6, width=12, styleKey='test:1',
                  points=[[300, 135, 0], [300, 135, 100]], groundStart=True, groundEnd=True)
    (bundle.root / 'slope.json').write_text(json.dumps(dict(terrain=terrain, bridges=[bridge])), encoding='utf-8')
    save_manifest(bundle)
    return ids, [i for i in ids if i not in (tunnel_id, bridge_id)], bridge_id


def wait_for_terrain(page):
    settle_camera(page, 52)
    page.wait_for_function("""() => __testMap.getTerrain() && __testMap.loaded()
        && __testMap.queryTerrainElevation(__testMap.getCenter()) > 0""")
    expect(page.locator('.preview-3d-progress')).to_be_hidden()


def surface_ids(page):
    return page.evaluate("""() => [...new Set(__testMap.queryRenderedFeatures(
        {layers: ['road-surface-fill']}).map(f => f.properties.roadId))].sort((a,b) => a-b)""")


def visibility(page, layer, visible):
    page.evaluate('args => cslPreview.dispatch({type:"setLayerVisibility", ...args})',
                  dict(layer=layer, visible=visible))
    page.wait_for_function('() => __testMap.loaded()')


def test_soft_relief_on_rectangular_grid(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    terrain_scene(page, bundle)
    # 非方形网格上的孤峰，X 向北，Z 向西。肩部局部已平坦，仅保留宽坡的渐变。
    cols, rows = 70, 44
    heights = [40 + max(0, 200 - 20*(abs(x-34) + abs(z-22))) for z in range(rows) for x in range(cols)]
    terrain = dict(cols=cols, rows=rows, origin=[-205, -205], cell=10,
                   heights=base64.b64encode(struct.pack(f'<{len(heights)}f', *heights)).decode())
    (bundle.root / 'slope.json').write_text(json.dumps(dict(terrain=terrain, bridges=[])), encoding='utf-8')
    load(page, navigation_server, 1)
    page.locator('.preview-3d-toggle').click()
    wait_for_terrain(page)
    assert not page.evaluate('!!__testMap.getLayer("preview-bridge-shadow")')
    north, west, south, east, shoulder, flat = page.evaluate("""() => {
        const canvas = __testMap.getSource('preview-relief').getCanvas();
        const ctx = canvas.getContext('2d');
        return [[38,22],[34,26],[30,22],[34,18],[22,22],[10,22]].map(([x,z]) =>
            Array.from(ctx.getImageData(canvas.width-1-z,canvas.height-1-x,1,1).data));
    }""")
    for light in (north, west):
        assert light[0] > 230 and 0 < light[3] <= 42
    for shadow in (south, east):
        assert shadow[0] < shadow[2] < 150 and 0 < shadow[3] <= 42
    assert flat[3] == 0 < shoulder[3] < south[3]
    visibility(page, 'terrain', False)
    assert page.evaluate('__testMap.getLayoutProperty("preview-relief", "visibility")') == 'none'


def test_terrain_bridges_and_restore(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    ids, ground_ids, bridge_id = terrain_scene(page, bundle)
    requests = []
    page.on('request', lambda req: requests.append(req.url) if req.url.endswith('/slope.json') else None)
    load(page, navigation_server, 1)
    assert not requests
    expect(page.locator('.preview-3d-progress')).to_be_hidden()
    assert surface_ids(page) == ids
    toggle = page.locator('.preview-3d-toggle')
    toggle.click()
    wait_for_terrain(page)
    assert len(requests) == 1
    assert page.evaluate('__testMap.queryTerrainElevation([-50/111195,300/111195])') == pytest.approx(54, abs=1)
    order = page.evaluate('__testMap.getLayersOrder()')
    assert order.index('road-surface-fill') < order.index('preview-bridge-shadow') < order.index('buildings-3d')
    assert surface_ids(page) == ground_ids
    shot = screenshot(page, 'terrain-with-bridge')
    # 独立的跨河段下方，从投影中心向南经过半影到无遮蔽地面。
    shade, edge, clear = [pixel(page, north, 50) for north in (293, 287, 275)]
    assert shot.getpixel(shade)[1] < shot.getpixel(edge)[1] < shot.getpixel(clear)[1]
    red = [(x, y) for y in range(0, shot.height, 2) for x in range(0, shot.width, 2)
           if shot.getpixel((x, y))[0] > 220 and shot.getpixel((x, y))[1] < 40]
    assert len(red) > 20
    # 这段 100 m 跨桥只有一个中央墩，取桥面与地表之间的墩身像素。
    foot_x, foot_y = pixel(page, 300, 50)
    pier = foot_x, (foot_y + min(y for x, y in red if abs(x-foot_x) <= 2))//2
    assert max(shot.getpixel(pier)) < min(shot.getpixel(shade))
    x, y = red[len(red)//2]
    page.mouse.click(x, y)
    assert page.evaluate('events.filter(e=>e.type==="objectSelected").at(-1)?.properties.roadId') == bridge_id
    page.evaluate('cslPreview.dispatch({type:"clearObjectSelection"})')
    visibility(page, 'road', False)
    assert not surface_ids(page)
    hidden = screenshot(page, 'terrain-hide-roads')
    assert hidden.getpixel((x, y))[1] > 40
    assert hidden.getpixel(shade) == pytest.approx(shot.getpixel(clear), abs=3)
    assert hidden.getpixel(pier) == pytest.approx(shot.getpixel(clear), abs=3)
    visibility(page, 'road', True)
    visibility(page, 'building', False)
    assert not page.evaluate('!!__testMap.getLayer("buildings-3d")')
    theme = bundle.manifest['theme']
    theme['road']['levels']['test:1']['fill'] = '#11ee22'
    page.evaluate('theme => cslPreview.dispatch({type:"applyTheme",theme})', theme)
    page.wait_for_function('() => __testMap.loaded()')
    assert screenshot(page, 'terrain-recolor').getpixel((x, y)) == pytest.approx((17, 238, 34), abs=10)
    visibility(page, 'traffic', True)
    assert surface_ids(page) == ids
    visibility(page, 'traffic', False)
    assert surface_ids(page) == ground_ids
    page.evaluate('cslPreview.dispatch({type:"beginSelection"})')
    expect(toggle).to_be_disabled()
    assert not page.evaluate('__testMap.getTerrain()')
    page.evaluate("""() => {
      const loaded = __testMap.isSourceLoaded.bind(__testMap);
      __testMap.isSourceLoaded = id => id !== 'preview-dem' && loaded(id);
      window.releaseDEM = () => { __testMap.isSourceLoaded = loaded; __testMap.triggerRepaint(); };
    }""")
    page.keyboard.press('Escape')
    expect(page.locator('.preview-3d-progress')).to_contain_text('正在绘制 3D 地图')
    expect(page.locator('.preview-3d-progress')).to_be_visible()
    screenshot(page, 'terrain-cached-redraw')
    page.evaluate('window.releaseDEM()')
    wait_for_terrain(page)
    assert len(requests) == 1
    toggle.click()
    settle_camera(page, 0)
    page.wait_for_function('() => __testMap.loaded()')
    assert page.evaluate('''!__testMap.getTerrain() && !__testMap.getLayer("preview-bridges")
        && !__testMap.getLayer("preview-bridge-shadow")
        && !__testMap.getSource("preview-dem") && !__testMap.getSource("preview-relief")''')
    assert surface_ids(page) == ids
    assert not page.evaluate('events.filter(e=>e.type==="renderError")')


def test_terrain_cancel_and_switch_to_old_scene(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    terrain_scene(page, bundle)
    page.add_init_script("""const originalFetch = window.fetch;
        window.fetch = (url, options) => {
            if (!String(url).endsWith('/slope.json')) return originalFetch(url, options);
            window.pending = options.signal;
            return new Promise(resolve => { window.release = () => resolve(originalFetch(url)); });
        };""")
    load(page, navigation_server, 1)
    toggle = page.locator('.preview-3d-toggle')
    toggle.click()
    page.wait_for_function('() => window.pending')
    progress = page.locator('.preview-3d-progress')
    expect(progress).to_contain_text('正在读取 3D 地图数据')
    expect(progress.get_by_role('progressbar')).to_be_visible()
    assert progress.bounding_box()['y'] == pytest.approx(toggle.bounding_box()['y'], abs=1)
    expect(toggle).to_be_enabled()
    assert page.evaluate('!!__testMap.getLayer("buildings-3d") && !__testMap.getTerrain()')
    screenshot(page, 'terrain-loading')
    toggle.click()
    assert page.evaluate('window.pending.aborted')
    expect(progress).to_be_hidden()
    page.evaluate('window.release()')
    settle_camera(page, 0)
    assert not page.evaluate('__testMap.getTerrain()')
    toggle.click()
    page.wait_for_function('() => !window.pending.aborted')
    bundle.manifest.update(sceneId='old-flat', revision=2)
    del bundle.manifest['preview3d']
    save_manifest(bundle)
    load(page, navigation_server, 2)
    assert page.evaluate('window.pending.aborted')
    expect(progress).to_be_hidden()
    page.evaluate('window.release()')
    toggle.click()
    settle_camera(page, 52)
    assert page.evaluate('!__testMap.getTerrain() && !!__testMap.getLayer("buildings-3d")')
    expect(progress).to_be_hidden()
    assert not page.evaluate('events.filter(e=>e.type==="renderError")')


def test_terrain_failure_can_retry(navigation_page, navigation_bundle, navigation_server):
    page = navigation_page
    terrain_scene(page, navigation_bundle)
    page.route('**/slope.json', lambda route: route.fulfill(status=500), times=1)
    load(page, navigation_server, 1)
    page.locator('.preview-3d-toggle').click()
    progress = page.locator('.preview-3d-progress')
    expect(progress).to_contain_text('加载失败')
    expect(progress.get_by_role('progressbar')).to_be_hidden()
    assert page.evaluate('!__testMap.getTerrain() && !!__testMap.getLayer("buildings-3d")')
    errors = page.evaluate('events.filter(e=>e.type==="renderError")')
    assert len(errors) == 1 and errors[0]['stage'] == 'preview3d' and not errors[0]['fatal']
    page.evaluate("""() => {
      window.stages = [];
      const label = document.querySelector('#preview-3d-stage');
      new MutationObserver(() => stages.push(label.textContent)).observe(label, {childList: true});
    }""")
    progress.get_by_role('button', name='重试').click()
    wait_for_terrain(page)
    stages = page.evaluate('stages')
    assert '正在读取 3D 地图数据…' in stages
    assert '正在生成地形和高架…' in stages
    assert '正在绘制 3D 地图…' in stages


def test_route_and_navigation_only_show_buildings(navigation_page, navigation_bundle, navigation_server):
    page = navigation_page
    terrain_scene(page, navigation_bundle)
    requests = []
    page.on('request', lambda req: requests.append(req.url) if req.url.endswith('/slope.json') else None)
    open_navigation(page, navigation_server)
    make_route(page)
    toggle = page.locator('.preview-3d-toggle')
    toggle.click()
    settle_camera(page, 52)
    assert page.evaluate('!!__testMap.getLayer("buildings-3d") && !__testMap.getTerrain()')
    assert ['!=', ['get', 'mode'], 'tunnel'] not in page.evaluate('__testMap.getFilter("road-surface-fill")')
    page.locator('.navigation-simulate').click()
    page.locator('.navigation-simulation-settings-toggle').click()
    expect(page.locator('input[name=view]')).to_have_count(2)
    expect(page.locator('input[name=view][value=buildings]')).to_be_checked()
    page.locator('input[name=view][value=flat]').check()
    page.locator('input[name=view][value=buildings]').check()
    assert page.evaluate('!!__testMap.getLayer("buildings-3d") && !__testMap.getTerrain()')
    assert not requests
    assert not page.evaluate('events.filter(e=>e.type==="renderError")')


@pytest.mark.parametrize('offline', [False, True])
def test_exploration_view_cards_and_route_restore(navigation_page, navigation_bundle, navigation_server, tmp_path, offline):
    page = navigation_page
    terrain_scene(page, navigation_bundle)
    if offline:
        output = tmp_path / 'terrain.html'
        payload = payload_from_preview_bundle(navigation_bundle)
        output.write_text(instrument(render_export_html(payload, VIEWER)), encoding='utf-8')
        page.context.set_offline(True)
        page.goto(output.as_uri())
    else:
        load(page, navigation_server, 1)
    page.locator('.map-settings').click()
    expect(page.locator('.map-menu .map-cards span')).to_have_text(['2D', '3D', '3D 桥梁与地形'])
    page.locator('input[name=explore][value=buildings]').check()
    settle_camera(page, 52)
    assert page.evaluate('!!__testMap.getLayer("buildings-3d") && !__testMap.getTerrain()')
    page.locator('.map-settings').click()
    page.locator('input[name=explore][value=terrain]').check()
    wait_for_terrain(page)
    assert page.evaluate('!!__testMap.getLayer("preview-bridges")')
    page.locator('.navigation-control > button').click()
    assert page.evaluate("""!!__testMap.getLayer("buildings-3d") && !__testMap.getTerrain()
        && !__testMap.getLayer("preview-bridges") && !__testMap.getLayer("preview-bridge-shadow")""")
    make_route(page)
    page.locator('.navigation-close').click()
    wait_for_terrain(page)
    page.locator('.map-settings').click()
    expect(page.locator('input[name=explore][value=terrain]')).to_be_checked()
    page.locator('input[name=explore][value=flat]').check()
    settle_camera(page, 0)
    assert page.evaluate('!__testMap.getTerrain() && !__testMap.getLayer("buildings-3d")')


def test_3d_custom_surfaces_follow_terrain(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    terrain_scene(page, bundle)
    manifest = bundle.manifest
    manifest.update(areaSurfaces=True, renderStack=['terrain', 'built_area', 'district', 'road', 'building'])
    manifest['layers'].update(built_area=True, district=True)
    manifest['sources']['districts'] = 'districts.geojson'
    manifest['sourceRevisions'].update(districts=1, builtSurface=1)
    manifest['theme']['district'] = {'fillColors': ['#00ff00'], 'opacity': 1, 'width': 0}
    manifest['theme']['built_area'] = {'fill': '#0000ff', 'opacity': 1}
    district = area(3, {'type': 'Polygon', 'coordinates': [ring(125, 30, 195, 90)]})
    (bundle.root / 'districts.geojson').write_text(json.dumps(
        {'type': 'FeatureCollection', 'features': [district]}), encoding='utf-8')
    Image.new('RGB', (4, 4), 'black').save(bundle.root / 'built.png')
    manifest['surfaceFields'] = {'builtArea': dict(url='built.png', worldBounds=[80, 20, 240, 100],
                                                zero=10, stepMeters=1, bufferMeters=0)}
    save_manifest(bundle)
    load(page, navigation_server, 1)
    page.locator('.preview-3d-toggle').click()
    wait_for_terrain(page)
    point = pixel(page, 160, 60)
    assert frame(page, 'terrain-district').getpixel(point) == pytest.approx((0, 255, 0), abs=4)
    page.mouse.click(*point)
    assert page.evaluate('events.filter(e=>e.type==="objectSelected").at(-1)?.featureId') == 'area:3'
    page.evaluate('cslPreview.dispatch({type:"clearObjectSelection"})')
    visibility(page, 'district', False)
    assert frame(page, 'terrain-built').getpixel(point) == pytest.approx((0, 0, 255), abs=4)
    visibility(page, 'built_area', False)
    assert min(frame(page, 'terrain-no-surfaces').getpixel(point)) > 160
    assert not page.evaluate('events.filter(e=>e.type==="renderError")')


def test_terrain_disabled_during_growth(navigation_page, navigation_bundle, navigation_server):
    page, bundle = navigation_page, navigation_bundle
    _, ground_ids, _ = terrain_scene(page, bundle)
    for source in ('railway', 'labels', 'pois'):
        name = source + '.geojson'
        (bundle.root / name).write_text('{"type":"FeatureCollection","features":[]}', encoding='utf-8')
        bundle.manifest['sources'][source] = name
        bundle.manifest['sourceRevisions'][source] = 1
    (bundle.root / 'lines.json').write_text('{}', encoding='utf-8')
    save_manifest(bundle)
    load(page, navigation_server, 1)
    toggle = page.locator('.preview-3d-toggle')
    toggle.click()
    wait_for_terrain(page)
    page.evaluate('args=>cslPreview.dispatch(args)', dict(
        type='prepareGrowth', job='terrain', growthLayers=['road', 'building'], stage=45,
        assets={'lines': navigation_server.manifest_url.replace('manifest.json', 'lines.json')}))
    page.wait_for_function('() => events.some(e=>e.type==="growthReady" || e.type==="growthError")')
    expect(toggle).to_be_disabled()
    assert not page.evaluate('__testMap.getTerrain()')
    page.evaluate('cslPreview.dispatch({type:"closeGrowth"})')
    expect(toggle).to_be_enabled()
    toggle.click()
    wait_for_terrain(page)
    assert surface_ids(page) == ground_ids
    assert not page.evaluate('events.filter(e=>["renderError","growthError"].includes(e.type))')
