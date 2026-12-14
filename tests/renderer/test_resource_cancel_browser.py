"""A superseded scene should release outstanding HTTP work, including on dispose."""
import os

import pytest

from browser_support import browser_page, load, make_bundle
from csmodernmap._paths import resource_dir
from csmodernmap.preview_server import PreviewSceneServer
from road_fixtures import scene_from_lines

pytestmark = [pytest.mark.browser, pytest.mark.skipif(
    os.environ.get("CSL_PREVIEW_BROWSER_TEST") != "1", reason="opt-in Chromium test")]


@pytest.mark.parametrize("action", ["replace", "dispose"])
def test_stale_geometry_download_is_aborted(browser_page, tmp_path, action):
    page = browser_page
    scene = scene_from_lines([[(-80, 0, 0), (80, 0, 0)]])
    server = PreviewSceneServer(resource_dir("viewer") / "dist")
    try:
        server.replace_bundle(make_bundle(tmp_path / "old", scene))
        page.goto(server.start())
        page.wait_for_function("() => events.some(e => e.type === 'ready')")
        page.evaluate("""() => {
            const fetch = window.fetch;
            window.fetch = (url, options) => {
                if (!String(url).includes('/old/roads.geojson')) return fetch(url, options);
                window.started = true;
                return new Promise((_, reject) => options?.signal?.addEventListener('abort', () => {
                    window.aborted = true;
                    reject(new DOMException('Cancelled', 'AbortError'));
                }));
            };
        }""")
        page.evaluate("""url => {
            void window.cslPreview.dispatch({type:'loadScene', revision:1, manifestUrl:url});
        }""", server.manifest_url)
        page.wait_for_function("() => window.started", timeout=5000)
        if action == "replace":
            server.replace_bundle(make_bundle(tmp_path / "new", scene, revision=2))
            load(page, server, 2)
        else:
            page.evaluate("() => window.cslPreview.dispatch({type:'dispose'})")
        assert page.evaluate("() => window.aborted === true")
        assert not page.evaluate("""() => events.some(e => e.type === 'renderError'
            || (e.type === 'sceneLoaded' && e.revision === 1))""")
    finally:
        server.close()
