"""Compare the actual PNG rasterizer, live preview and standalone HTML at logical scale 1."""
import io
import os
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from browser_support import browser_page, load
from csmodernmap._paths import resource_dir
from csmodernmap.cmm import (DocumentSession, MapDocument, Metadata, NetworkNode, NetworkSegment,
                             Origin, Polygon, Polyline, Terrain, Vec2, Vec3)
from csmodernmap.layers.railway_layer import RailwayLayer
from csmodernmap.layers.road_layer import RoadLayer
from csmodernmap.pixel_sizes import prepare_style
from csmodernmap.preview_scene import METERS_PER_DEGREE, PreviewSceneCompiler, PreviewSceneServer, preview_theme
from csmodernmap.renderer import Renderer
from csmodernmap.style import Style, load_style
from csmodernmap.web_export_v2 import payload_from_preview_bundle, render_export_html
from test_preview_3d_browser import expose_map, instrument

pytestmark = [pytest.mark.browser, pytest.mark.skipif(os.environ.get('CSL_PREVIEW_BROWSER_TEST') != '1',
                                                     reason='opt-in Chromium WebGL test')]
VIEWER = Path(__file__).resolve().parents[2] / 'dev/CSLModernMapRenderer/viewer/dist'
UNIT = 360 * METERS_PER_DEGREE / (512 * 2**15)
REGION = tuple(n * UNIT for n in (-320, -320, 320, 320))
VISIBILITY = dict.fromkeys(('terrain', 'built_area', 'land_use', 'poi_area', 'building', 'water',
                            'district', 'zone', 'poi', 'label', 'watermark', 'traffic',
                            'procedural_objects', 'metro', 'transit'), False)
VISIBILITY.update(road=True, railway=True)


def mixed_track_document():
    document = MapDocument(Metadata(Origin('cs2', 'test', 'Mixed tram right of way')),
                           0, [], [], [], [], [], [], [], Terrain())
    sources = {}
    document.extensions = {'cs2': {'derived_networks': sources}}
    node_ids = {}

    def segment(kind, row, start, end, **kwargs):
        points = [Vec3(-row * UNIT, 0, -col * UNIT) for col in (start, end)]
        for pt in points:
            if pt not in node_ids:
                node_ids[pt] = len(node_ids) + 1
                document.nodes.append(NetworkNode(node_ids[pt], pt))
        segment_id = len(document.networks) + 1
        document.networks.append(NetworkSegment(segment_id, kind, *(node_ids[p] for p in points),
            Polyline(points), 'GROUND', 22 if kind == 'ROAD' else 3, **kwargs))
        return segment_id

    for kind, row in [('RAIL', -100), ('METRO', -50), ('MONORAIL', 50), ('CABLECAR', 100)]:
        segment(kind, row, -250, 120)
        segment(kind, row, 120, 250, platform=True)
    for start, end, level in [(-250, -170, None), (-170, -75, 'BRANCH'), (-75, 0, None),
                              (0, 105, 'HIGHWAY'), (105, 120, None), (120, 250, None)]:
        tram = segment('TRAM', 0, start, end, platform=start == 120)
        if level:
            footprint = Polygon([Vec2(x, -col * UNIT) for x, col in
                                 [(-11, start), (11, start), (11, end), (-11, end)]])
            road = segment('ROAD', 0, start, end, footprint=footprint, level=level)
            sources[str(tram)] = {'role': 'track_overlay', 'source_entity': road}
    # An oblique lower track crosses the train and its platform.
    p, q = Vec3(60*UNIT, 0, -70*UNIT), Vec3(130*UNIT, 0, -225*UNIT)
    i = len(document.nodes) + 1
    document.nodes.extend([NetworkNode(i, p), NetworkNode(i + 1, q)])
    document.networks.append(NetworkSegment(200, 'METRO', i, i+1, Polyline((p, q)), 'TUNNEL', 3))
    return document


def capture_canvas(page):
    page.wait_for_function("""() => new Promise(resolve => {
        __testMap.once('idle', () => resolve(true));
        __testMap.jumpTo({center: [0, 0], zoom: 15, bearing: 0, pitch: 0});
        __testMap.triggerRepaint();
    })""")
    assert page.evaluate('() => __testMap.getZoom()') == pytest.approx(15, abs=.001)
    assert page.evaluate('() => __testMap.getCenter().toArray()') == pytest.approx((0, 0), abs=1e-6)
    canvas = page.locator('canvas.maplibregl-canvas')
    backing_size = canvas.evaluate('c => [c.width, c.height]')
    raw = canvas.screenshot(style='body *:not(:has(canvas)):not(canvas) { visibility: hidden !important; }')
    image = Image.open(io.BytesIO(raw)).convert('RGB')
    assert tuple(backing_size) == image.size
    return image


@pytest.mark.parametrize('theme', ['modern', 'dark', 'urban_white', 'bright'])
@pytest.mark.parametrize('browser_page', [1, 2], indirect=True, ids=['1x', '2x'])
def test_physical_tracks_png_preview_and_offline_html(theme, browser_page, tmp_path):
    scale = browser_page.evaluate('window.devicePixelRatio')
    document = mixed_track_document()
    style = load_style(str(resource_dir('styles') / (theme + '.yaml')))
    raster_style = Style(style.data)
    prepare_style(raster_style, element_scale=1, output_scale=scale)
    renderer = Renderer(raster_style, 640 * scale, 640 * scale, detail_mode='detailed')
    renderer.add_layer(RoadLayer())
    renderer.add_layer(RailwayLayer())
    images = {'png': renderer.render(document, region=REGION, aa_downsample=2).convert('RGB')}
    bundle = PreviewSceneCompiler.compile_full(DocumentSession(document), style, 1, visibility=VISIBILITY)
    server = PreviewSceneServer(VIEWER)
    page = browser_page
    try:
        server.replace_bundle(bundle)
        expose_map(page)
        load(page, server, 1)
        source = page.evaluate("async () => (await __testMap.getSource('railway').getData()).features")
        tram = [f for f in source if f['properties']['railType'] == 'tram']
        assert sorted(f['properties']['geometryRole'] for f in tram) == ['road-tram', 'road-tram', 'track', 'track']
        strokes = bundle.manifest['theme']['railway']['strokes']
        assert page.evaluate("() => __testMap.getStyle().layers.filter(s=>s.source==='railway').map(s=>s.id)") == [
            s['id'] for s in strokes]
        images['preview'] = capture_canvas(page)
        page.evaluate("() => cslPreview.dispatch({type:'setContextMode',mode:'transit',options:{transit_mask:.6}})")
        for s in strokes:
            opacity = page.evaluate("id => __testMap.getPaintProperty(id,'line-opacity')", s['id'])
            assert opacity == pytest.approx(s['opacity'] * .4)
        page.evaluate("() => cslPreview.dispatch({type:'setLayerVisibility', layer:'railway', visible:false})")
        alternate = load_style(str(resource_dir('styles') / ('bright.yaml' if theme != 'bright' else 'dark.yaml')))
        page.evaluate("theme => cslPreview.dispatch({type:'applyTheme',theme})", preview_theme(alternate, {}))
        assert page.evaluate("""() => __testMap.getStyle().layers.filter(s => s.source === 'railway')
                             .every(s => s.layout.visibility === 'none')""")
        page.evaluate("() => cslPreview.dispatch({type:'setLayerVisibility', layer:'railway', visible:true})")
        assert page.evaluate("() => __testMap.getLayoutProperty('railway-decoration-cablecar','visibility')") == 'visible'
        payload = payload_from_preview_bundle(bundle, region=REGION, navigation_enabled=False)
        html = render_export_html(payload, VIEWER)
        probe = tmp_path / 'map.html'
        probe.write_text(instrument(html), encoding='utf-8')
        page.context.set_offline(True)
        page.goto(probe.as_uri())
        page.wait_for_function("() => window.events.some(e => e.type === 'scenePresentationReady' && e.performance.completion === 'idle')")
        images['html'] = capture_canvas(page)
        for s in strokes:
            assert page.evaluate("id => __testMap.getPaintProperty(id,'line-width')", s['id']) == s['width']
            if s['pattern']:
                assert page.evaluate("id => __testMap.getPaintProperty(id,'line-dasharray')", s['id']) == s['pattern']
    finally:
        server.close()

    for label, image in images.items():
        assert image.size == (640 * scale, 640 * scale)
        gray = np.asarray(image.convert('L'), dtype=float)
        # Sample the full cross section so subpixel alignment cannot hide a narrow stroke.
        bg = gray[190*scale, 200*scale]
        for kind, y in [('train', 220), ('metro', 270), ('tram', 320), ('monorail', 370), ('cablecar', 420)]:
            band = gray[(y-4)*scale:(y+4)*scale, 75*scale:145*scale]
            delta = np.abs(band - bg)
            peak = delta.max(axis=0)
            assert np.median(peak) > 15, (theme, label, kind)
        if theme == 'bright':
            assert np.ptp(gray[368*scale, 90*scale:290*scale]) > 35  # Existing monorail crossbars
            assert np.ptp(gray[419*scale, 90*scale:290*scale]) > 4   # Original 0.35 px cable crossbars
            continue
        rgb = np.asarray(image, dtype=float) / 255
        luminance = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055)**2.4) @ [.2126, .7152, .0722]

        def contrast(y, start, end, background):
            ink = luminance[(y-4)*scale:(y+4)*scale, start*scale:end*scale]
            ratios = (np.maximum(ink, background) + .05) / (np.minimum(ink, background) + .05)
            return np.median(ratios.max(axis=0))

        for y in (220, 270, 320, 370, 420):
            ratio = contrast(y, 80, 140, luminance[190*scale, 205*scale])
            assert ratio >= 3, (theme, label, y, ratio)
        def centerline(y, lo, hi):
            return gray[y*scale-1:y*scale+1, lo*scale:hi*scale].mean(axis=0)
        train = centerline(220, 90, 290)
        metro = centerline(270, 90, 290)
        assert np.ptp(train) > 30 and np.ptp(centerline(220, 470, 555)) > 30
        assert np.ptp(metro) > 20 and np.ptp(centerline(270, 470, 555)) < 8
        def dash_count(signal):
            on = signal > (signal.max() + signal.min()) / 2
            return np.count_nonzero(on[1:] & ~on[:-1])
        assert dash_count(metro) > 1.5 * dash_count(train)
        assert np.ptp(centerline(320, 260, 310)) > 12
        assert np.ptp(centerline(320, 470, 555)) < 8
        assert np.ptp(centerline(370, 90, 290)) < 8
        station_core = centerline(370, 490, 550).mean()
        station_rim = gray[368*scale, 490*scale:550*scale].mean()
        assert abs(station_core - station_rim) > 15
        assert np.ptp(np.abs(gray[(420-3)*scale:(420-1)*scale, 90*scale:290*scale] - bg).max(axis=0)) > 15
        if scale == 2:  # Resolve both edges of the subpixel monorail core.
            section = gray[370*scale-3:370*scale+3, 115*scale:200*scale].mean(axis=1)
            assert abs(section[2:4].mean() - section[[1,4]].mean()) > 15
        for lo, hi in [(165, 235), (345, 405)]:
            surface = gray[317*scale, lo*scale:hi*scale]
            assert np.median(np.abs(surface - bg)) > 2
            assert np.array_equal(surface, gray[322*scale, lo*scale:hi*scale])
            assert np.median(np.abs(centerline(320, lo, hi) - surface)) > 12
            ratio = contrast(320, lo, hi, luminance[317*scale, lo*scale:hi*scale])
            assert ratio >= 3, (theme, label, lo, ratio)
