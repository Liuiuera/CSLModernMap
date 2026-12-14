"""Verify resource ownership, live updates and conditional HTTP responses."""
import hashlib
import json
from copy import deepcopy
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from PIL import Image

from csmodernmap.cmm import DocumentSession
from csmodernmap.engine import render_inputs
from csmodernmap.export_clip import clip_scene_payload
from csmodernmap.preview_server import PreviewSceneBundle, PreviewSceneServer
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.web_export_v2 import payload_from_preview_bundle
from test_png_session_export import setup_engine


@pytest.fixture
def engine(tmp_path):
    server, _ = setup_engine(tmp_path)
    try:
        yield server
    finally:
        server.backend.close()
        server._preview_files.cleanup()


def test_range_profile_reuses_only_current_document_and_palette(engine, monkeypatch):
    backend = engine.backend
    style = backend.current_style_data()
    monkeypatch.setattr(backend, 'current_style_data', lambda: style)
    get = engine.selection.profile
    first = get()
    assert first['previews']['world'] == first['previews']['city']
    bounds = (-30, -20, 30, 20)
    job = backend.capture_png_export_job('normal', region=bounds)
    assert job['region'] == bounds
    second = get()
    assert first['previews'] == second['previews']
    style['water']['color'] = '#336699'
    changed = get()['previews']
    assert changed != first['previews']
    backend.session = DocumentSession(backend.document)
    replaced = get()['previews']
    assert replaced != changed
    files = list(engine.selection.folder.glob('range-*.png'))
    assert len(files) == 3
    next(path for path in files if path.as_uri() == replaced['city']).unlink()
    assert get()['previews'] != replaced


def test_html_does_not_stage_png_worker_files(engine, monkeypatch):
    engine.backend.layer_visibility['satellite'] = True
    calls = []
    monkeypatch.setattr(render_inputs, '_attach_satellite', lambda backend, job: calls.append(job['style']))
    _, _, layers = engine.output_settings.capture(ContextMode.NORMAL, 'HTML', {})
    assert layers['satellite'] and not calls
    engine.output_settings.capture(ContextMode.NORMAL, 'PNG', {})
    assert len(calls) == 1


def test_export_clip_has_private_geometry_and_manifest(tmp_path):
    manifest = {'world': {'bounds': [-100, -100, 100, 100]},
                'sources': {'pois': 'pois.geojson', 'terrain': 'terrain.png'},
                'terrainCorners': [[-.001, .001], [.001, .001], [.001, -.001], [-.001, -.001]],
                'surfaceFields': {'builtArea': {'worldBounds': [-100, -100, 100, 100], 'url': 'area.png'}}}
    bundle = PreviewSceneBundle(tmp_path, 'city', 1, manifest)
    for name in ['terrain.png', 'area.png']:
        Image.new('RGB', (12, 12), '#334455').save(tmp_path / name)
    points = {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'properties': {'x': x}, 'geometry': {'type': 'Point', 'coordinates': [x, 0]}}
        for x in [0, .0005]]}
    (tmp_path / 'pois.geojson').write_text(json.dumps(points), encoding='utf-8')
    region = [-20, -20, 20, 20]
    original = deepcopy(manifest)
    full = payload_from_preview_bundle(bundle)
    reference = clip_scene_payload(full, region)
    cropped = payload_from_preview_bundle(bundle, region=region)
    assert cropped == reference
    assert set(cropped) == set(full) == {"manifest", "embedded"}
    assert len(cropped['embedded']['sources']['pois.geojson']['features']) == 1
    assert full['embedded']['sources']['pois.geojson'] == points
    cropped['manifest']['sources'].clear()
    assert manifest == original
    assert payload_from_preview_bundle(bundle) == full


def test_http_file_and_traffic_responses(tmp_path):
    (tmp_path / 'index.html').write_bytes(b'viewer')
    scene = tmp_path / 'test'
    scene.mkdir()
    assets = {'manifest.json': b'{}', 'small.geojson': b'{}', 'large.png': b'x' * (1024**2 + 1),
              'traffic.geojson': b'{"features":[]}'}
    for name, body in assets.items():
        (scene / name).write_bytes(body)
    server = PreviewSceneServer(tmp_path)
    server.replace_bundle(PreviewSceneBundle(scene, 'city', 1, {}))
    try:
        server.start()
        for name, body in assets.items():
            url = server.manifest_url.replace('manifest.json', name)
            with urlopen(url, timeout=5) as response:
                assert response.read() == body
                assert int(response.headers['Content-Length']) == len(body)
                if name in ('manifest.json', 'traffic.geojson'):
                    assert response.headers['Cache-Control'] == 'no-store'
                else:
                    assert 'immutable' in response.headers['Cache-Control']
                if name in ('manifest.json', 'traffic.geojson'):
                    assert 'ETag' not in response.headers
                    continue
                tag = response.headers['ETag']
                identity = hashlib.sha256(name.encode()).hexdigest()[:24]
                assert tag == f'"{scene.name}-{identity}"'
            with pytest.raises(HTTPError) as cached:
                urlopen(Request(url, headers={'If-None-Match': tag}), timeout=5)
            assert cached.value.code == 304
            cached.value.close()
        for name, body in [('index.html', b'viewer'), ('large.js', assets['large.png'])]:
            (tmp_path / name).write_bytes(body)
            url = server.viewer_url.replace('index.html', name)
            with urlopen(url, timeout=5) as response:
                assert response.read() == body
                tag = response.headers['ETag']
                assert tag == '"' + hashlib.sha256(body).hexdigest()[:24] + '"'
            with pytest.raises(HTTPError) as cached:
                urlopen(Request(url, headers={'If-None-Match': tag}), timeout=5)
            assert cached.value.code == 304
            cached.value.close()
    finally:
        server.close()


def test_outside_map_uses_distinct_previews_but_reuses_both(engine):
    document = engine.backend.document
    document.metadata.origin.game = 'cs2'
    document.terrain.cell = 18000
    first = engine.selection.profile()
    assert first['cityBounds'] != first['worldBounds']
    assert first['previews']['city'] != first['previews']['world']
    assert engine.selection.profile()['previews'] == first['previews']
    assert len(list(engine.selection.folder.glob('range-*.png'))) == 2


def test_satellite_size_matches_filtered_asset(tmp_path, modern_style, monkeypatch):
    from csmodernmap.cmm.loader import load_document
    from csmodernmap.preview_scene import PreviewSceneCompiler
    from csmodernmap.satellite_filter import QUALITY_LIMITS
    from test_cmm11_archive import members, package

    monkeypatch.setitem(QUALITY_LIMITS, 'smooth', 2)
    doc = load_document(package(tmp_path / 'map.cmm', members()))
    style = modern_style.merged({'satellite': {'quality': 'smooth'}})
    bundle = PreviewSceneCompiler.compile_full(DocumentSession(doc), style, 1, visibility={'satellite': True})
    try:
        with Image.open(bundle.root / 'satellite.png') as image:
            assert bundle.manifest['satelliteSize'] == list(image.size) == [2, 2]
        assert len(bundle.manifest['satelliteCorners']) == 4
    finally:
        bundle.close()
