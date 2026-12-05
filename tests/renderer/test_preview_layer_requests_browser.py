"""Layer requests remain interactive while the native host applies them."""
import os

import pytest

from test_navigation_ui_browser import (
    expect, last_route, make_route, navigation_bundle, navigation_page, navigation_server, open_navigation,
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
    page.locator('.navigation-control > button').click()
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
    road.uncheck()
    expect(road).to_be_enabled()
    road.check()
    road.uncheck()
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
    assert last_route(page) == route
    assert exit_count(page) == 0
