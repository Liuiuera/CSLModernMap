import base64
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import ProxyHandler, build_opener

import numpy as np
import pytest

from csmodernmap.cmm import DocumentSession, MapDocument, Terrain
from csmodernmap.export_clip import clip_scene_payload
from csmodernmap.preview_scene import PreviewSceneCompiler, PreviewSceneServer
from csmodernmap.preview_geojson import _preview_3d_bridges
from csmodernmap.preview_terrain import preview_3d_grid
from csmodernmap.web_export_v2 import payload_from_preview_bundle


@pytest.fixture
def city():
    return json.loads((Path(__file__).parents[1] / "fixtures/tiny-city.cmm").read_bytes())


def _heights(grid):
    values = np.frombuffer(base64.b64decode(grid["heights"]), dtype="<f4")
    return values.reshape(grid["rows"], grid["cols"])


def test_scene_serves_3d_on_demand_and_embeds_it_in_html(city, modern_style, tmp_path, monkeypatch):
    grid = dict(rows=3, cols=4, cell=100, origin=[-200, -150])
    city["terrain"] = dict(grid, height=dict(grid, data=list(range(12))))
    ground, bridge = city["networks"]
    city["networks"].extend([
        dict(ground, id=30, start_id=3, end_id=1, geometry=[[0, 12, -120], [-120, 0, 0]]),
        dict(ground, id=40, start_id=4, end_id=2, geometry=[[0, 12, 120], [120, 0, 0]], mode="TUNNEL"),
        dict(bridge, id=50, kind="BEAUTIFICATION"),
    ])
    session = DocumentSession(MapDocument.from_dict(city))
    calls = []

    def track(terrain, bounds):
        calls.append(bounds)
        return preview_3d_grid(terrain, bounds)

    monkeypatch.setattr("csmodernmap.preview_terrain.preview_3d_grid", track)
    (tmp_path / "index.html").write_text("", encoding="utf-8")
    server = PreviewSceneServer(tmp_path)
    http = build_opener(ProxyHandler({}))
    server.start()
    try:
        bundle = PreviewSceneCompiler.compile_full(
            session, modern_style, 1, visibility={"terrain": False}, options={"phase": "base"})
        server.replace_bundle(bundle)
        with http.open(server.manifest_url) as response:
            manifest = json.load(response)
        assert "preview3d" not in manifest["sources"]
        assert not calls
        url = urljoin(server.manifest_url, manifest["preview3d"]["url"])
        with http.open(url) as response:
            payload = json.load(response)
        with http.open(url) as response:
            assert json.load(response) == payload
        assert calls == [manifest["world"]["bounds"]]
        terrain = payload["terrain"]
        assert terrain["origin"] == [-200, -150] and terrain["cell"] == 100
        np.testing.assert_array_equal(_heights(terrain), np.arange(12).reshape(3, 4))
        assert payload["bridges"] == [{
            "id": 20, "start": 3, "end": 4, "width": 14, "styleKey": "highway:elevated",
            "points": bridge["geometry"], "groundStart": True, "groundEnd": False,
            "pierExclusions": [[100, 140]],
        }]
        assert not (bundle.root / "preview3d.json").exists()
        html = payload_from_preview_bundle(bundle, navigation_enabled=False)
        assert html["manifest"]["preview3d"] == manifest["preview3d"]
        assert json.loads(html["embedded"]["sources"]["preview3d.json"]) == payload
        assert calls == [manifest["world"]["bounds"]]
        region = [-100, -100, 100, 100]
        cropped = payload_from_preview_bundle(bundle, region=region, navigation_enabled=False)
        data = json.loads(cropped["embedded"]["sources"]["preview3d.json"])
        assert calls[-1] == region
        recropped = clip_scene_payload(html, region)
        assert json.loads(recropped["embedded"]["sources"]["preview3d.json"]) == data
        span, = data["bridges"]
        assert span["points"] == [[0, 12, -100], [0, 12, 100]]
        assert span["pierExclusions"] == [[80, 120]]
        assert not span["groundStart"] and not span["groundEnd"]
        assert span["start"] != span["end"]
        assert json.loads(bundle.preview3d_payload()) == payload

        city["terrain"] = {}
        old = PreviewSceneCompiler.compile_full(
            DocumentSession(MapDocument.from_dict(city)), modern_style, 2, options={"phase": "base"})
        server.replace_bundle(old)
        assert "preview3d" not in old.manifest
        legacy = payload_from_preview_bundle(old, navigation_enabled=False)
        assert "preview3d.json" not in legacy["embedded"]["sources"]
        assert server.acknowledge_bundle(old.root.name)
        for unavailable in (url, urljoin(server.manifest_url, "preview3d.json")):
            with pytest.raises(HTTPError) as error:
                http.open(unavailable)
            assert error.value.code == 404
    finally:
        server.close()


def test_pier_exclusions_follow_upper_path_and_ignore_tunnels(city):
    lower, upper = city["networks"]
    lower["geometry"] = [[-120, 0, 30], [120, 0, 30]]
    lower["mode"] = "ELEVATED"

    def bridges():
        scene = DocumentSession(MapDocument.from_dict(city)).road_scene()
        return {b["id"]: b for b in _preview_3d_bridges(scene)}

    payload = bridges()
    assert payload[20]["pierExclusions"] == [(130, 170)]
    assert "pierExclusions" not in payload[10]
    upper["geometry"].reverse()
    upper["start_id"], upper["end_id"] = upper["end_id"], upper["start_id"]
    assert bridges()[20]["pierExclusions"] == [(70, 110)]
    lower["mode"] = "TUNNEL"
    assert "pierExclusions" not in bridges()[20]


def test_crop_precedes_subsampling_and_preserves_cell_centres():
    values = np.arange(8 * 4096, dtype="<f4").reshape(8, 4096)
    terrain = Terrain(rows=8, cols=4096, origin=[-4096, -8], cell=2)
    terrain.height.values = values
    full = preview_3d_grid(terrain, [-4096, -8, 4096, 8])
    np.testing.assert_array_equal(_heights(full), values[::4, ::4])
    assert full["cell"] == 8
    assert np.array_equal(np.array(full["origin"]) + full["cell"] / 2, [-4095, -7])
    crop = preview_3d_grid(terrain, [1, -1, 5, 1])
    np.testing.assert_array_equal(_heights(crop), values[2:6, 2047:2052])
    assert crop["origin"] == [-2, -4] and crop["cell"] == 2
