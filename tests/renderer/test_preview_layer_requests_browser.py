"""Layer requests stay in the current scene while the native host applies them."""
import json
import os

import pytest
from PIL import Image

from browser_support import load, make_bundle
from csmodernmap.preview_scene import PreviewSceneServer, world_to_geo
from road_fixtures import scene_from_lines
from test_navigation_ui_browser import (
    VIEWER, expect, last_route, make_route, navigation_bundle, navigation_page, navigation_server, open_navigation,
)
from test_preview_3d_browser import expose_map


pytestmark = [pytest.mark.browser, pytest.mark.skipif(
    os.environ.get("CSL_PREVIEW_BROWSER_TEST") != "1", reason="opt-in WebGL test")]


def set_ui(page, **fields):
    page.evaluate("(command) => window.cslPreview.dispatch(command)", {"type": "setPreviewUiState", **fields})


def exit_count(page):
    return page.evaluate("events.filter(e => e.type === 'exitImmersive').length")


def test_layers_toggle_in_place_and_keep_host_ownership(navigation_page, navigation_server):
    page = navigation_page
    expose_map(page)
    open_navigation(page, navigation_server)
    make_route(page)
    route = last_route(page)
    expect(page.locator('.preview-layers')).to_be_hidden()
    assert page.evaluate("events.filter(e=>e.type==='navigationOpened').length") == 1
    page.wait_for_function('()=>!__testMap.isMoving()')
    page.evaluate('window.savedMap=__testMap; window.savedCamera=__testMap.getCenter().toArray()')
    set_ui(page, enabled=True, layers={'road': True, 'traffic': True})
    set_ui(page, immersive=True)
    toggle = page.locator('.preview-layers > button')
    expect(toggle).to_be_visible()
    toggle.click()
    road = page.locator('input[data-layer="road"]')
    expect(road).to_be_enabled()
    for visible in [False, True, False]:
        road.set_checked(visible)
        expect(road).to_be_disabled()
        set_ui(page, layers={'road': visible}, pendingLayers=[])
        expect(road).to_be_enabled()
        assert road.is_checked() == visible
    requests = page.evaluate("events.filter(e=>e.type==='requestLayerVisibility')")
    assert [item['visible'] for item in requests[-3:]] == [False, True, False]
    assert requests[-1] == {
        'type': 'requestLayerVisibility', 'sceneId': 'road-browser-test', 'revision': 1,
        'layer': 'road', 'visible': False}
    set_ui(page, layers={'road': False}, enabled=True)
    expect(road).not_to_be_checked()
    expect(road).to_be_enabled()
    road.focus()
    set_ui(page, immersive=False)
    expect(toggle).to_be_hidden()
    expect(page.locator('.maplibregl-canvas')).to_be_focused()
    assert last_route(page) == route
    page.locator('.navigation-control > button').click()
    assert page.evaluate("events.filter(e=>e.type==='navigationOpened').length") == 1
    assert last_route(page) is None
    page.get_by_role('button', name='收起', exact=True).click()
    expect(page.locator('.preview-edge-layers')).to_be_hidden()
    set_ui(page, immersive=True)
    page.locator('.preview-edge-layers').click()
    expect(page.locator('.preview-layer-panel')).to_be_visible()
    set_ui(page, immersive=False)
    expect(page.locator('.preview-edge-layers')).to_be_hidden()
    expect(page.locator('.preview-layer-panel')).to_be_hidden()
    assert page.evaluate('savedMap===__testMap && JSON.stringify(savedCamera)===JSON.stringify(__testMap.getCenter().toArray())')
    assert page.evaluate("events.filter(e=>e.type==='sceneLoaded').length") == 1
    assert last_route(page) is None
    assert exit_count(page) == 0


@pytest.mark.parametrize("initial_text_only", [False, True])
def test_label_switches_load_pois_and_update_the_same_scene(navigation_page, tmp_path, initial_text_only):
    page = navigation_page
    expose_map(page)
    bundle = make_bundle(tmp_path / "poi", scene_from_lines([[(-80, 0, 0), (80, 0, 0)]]))
    bundle.manifest["layers"].update(label=True, poi=False)
    icons = {"facility": True}
    names = {"facility": True}
    bundle.manifest["theme"]["poiVisibility"] = {
        "icons": icons if initial_text_only else {"facility": False},
        "names": names if initial_text_only else {"facility": False},
        "textOnly": initial_text_only,
    }
    bundle.manifest["theme"]["label"]["metrics"]["sizes"]["poi"] = 24
    feature = {"type": "Feature", "geometry": {"type": "Point", "coordinates": world_to_geo(0, 0)},
        "properties": {"featureId": "poi:1", "poiId": "1", "iconKey": "facility-test",
            "iconStatus": "visible", "owner": "building", "visibilityGroup": "facility",
            "visibilityGroups": ["facility"], "minZoom": 0, "visibleZooms": list(range(25)),
            "drawName": True, "name": "Test facility", "priority": 80}}
    (bundle.root / "pois.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [feature]}))
    Image.new("RGBA", (16, 16), "#0055FF").save(bundle.root / "poi-sprite.png")
    (bundle.root / "poi-sprite.json").write_text(json.dumps({
        "facility-test": {"x": 0, "y": 0, "width": 16, "height": 16, "pixelRatio": 2}}))
    bundle.manifest["sources"]["pois"] = "pois.geojson"
    bundle.manifest["sourceRevisions"]["pois"] = 1
    (bundle.root / "manifest.json").write_text(json.dumps(bundle.manifest))
    server = PreviewSceneServer(VIEWER)
    server.replace_bundle(bundle)
    try:
        load(page, server, 1)
        label = page.locator(".map-label-poi", has_text="Test facility")
        if initial_text_only:
            expect(label).to_be_visible()
        else:
            expect(label).to_have_count(0)
            assert not page.evaluate("performance.getEntriesByType('resource').some(e => e.name.includes('pois.geojson'))")

        def toggle(icon_groups, name_groups, *, text_only=False):
            page.evaluate("command => window.cslPreview.dispatch(command)", {
                "type": "setLabelVisibility", "sceneId": bundle.scene_id, "revision": 1,
                "road": True, "district": True, "gameNames": False,
                "icons": icon_groups, "names": name_groups, "textOnly": text_only})

        toggle(icons, {"facility": False})
        page.wait_for_function("() => __testMap.queryRenderedFeatures({layers: ['pois']}).length > 0")
        expect(label).to_have_count(0)
        toggle(icons, names)
        expect(label).to_be_visible()
        toggle(icons, names, text_only=True)
        assert page.evaluate("__testMap.getLayoutProperty('pois', 'visibility')") == "none"
        expect(label).to_be_visible()
        toggle({"facility": False}, names, text_only=True)
        expect(label).to_have_count(0)
        toggle(icons, names, text_only=True)
        expect(label).to_be_visible()
        assert page.evaluate("events.filter(e => e.type === 'sceneLoaded').length") == 1
        assert not page.evaluate("events.filter(e => e.type === 'renderError')")
    finally:
        server.close()
