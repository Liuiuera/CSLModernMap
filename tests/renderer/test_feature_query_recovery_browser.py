"""Feature-query faults remain local in the built production viewer."""
import json
import os

import pytest

from browser_support import load
from test_navigation_ui_browser import navigation_page, navigation_bundle, navigation_server, expect
from test_preview_3d_browser import expose_map


pytestmark = [pytest.mark.browser, pytest.mark.skipif(
    os.environ.get('CSL_PREVIEW_BROWSER_TEST') != '1', reason='opt-in Chromium test')]


def add_label(bundle):
    feature = {'type': 'Feature', 'id': 'query-test',
               'geometry': {'type': 'Point', 'coordinates': [0, 0]},
               'properties': {'featureId': 'query-test', 'poiId': 'query-test',
                              'name': 'Keep this label', 'drawName': True,
                              'iconStatus': 'empty', 'poiGroup': 'ordinary',
                              'owner': 'building', 'labelType': 'poi'}}
    (bundle.root / 'pois.geojson').write_text(json.dumps(
        {'type': 'FeatureCollection', 'features': [feature]}), encoding='utf-8')
    bundle.manifest['sources']['pois'] = 'pois.geojson?revision=1'
    bundle.manifest['sourceRevisions']['pois'] = 1
    bundle.manifest['layers']['poi'] = True
    bundle.manifest['renderStack'].append('poi')
    label = bundle.manifest['theme']['label']
    label.setdefault('sizes', {})['poi'] = 12
    if 'metrics' in label:
        label['metrics'].setdefault('sizes', {})['poi'] = 12
    visibility = bundle.manifest['theme'].setdefault('poiVisibility', {})
    visibility.setdefault('names', {})['ordinary'] = True
    visibility.setdefault('icons', {})['ordinary'] = True
    (bundle.root / 'manifest.json').write_text(json.dumps(bundle.manifest), encoding='utf-8')


@pytest.mark.parametrize('failures', [1, -1], ids=['transient', 'persistent'])
def test_labels_retry_once_and_keep_the_existing_map(
        navigation_page, navigation_bundle, navigation_server, failures):
    page = navigation_page
    add_label(navigation_bundle)
    expose_map(page)
    load(page, navigation_server, 1)
    label = page.get_by_text('Keep this label', exact=True)
    expect(label).to_be_visible()
    page.evaluate("""failures => {
      const map = __testMap, original = map.queryRenderedFeatures.bind(map);
      window.queryCalls = 0; window.queryFailures = failures;
      window.previousLabel = [...document.querySelectorAll('.maplibregl-marker')]
        .find(element => element.textContent === 'Keep this label');
      map.queryRenderedFeatures = (geometry, options) => {
        if (geometry === undefined && options?.layers?.includes('pois')) {
          window.queryCalls++;
          if (window.queryFailures !== 0) {
            if (window.queryFailures > 0) window.queryFailures--;
            throw new Error('Injected symbol lookup failure');
          }
        }
        return original(geometry, options);
      };
      map.fire('moveend'); map.triggerRepaint();
    }""", failures)
    page.wait_for_function('() => window.queryCalls >= 2')
    page.wait_for_timeout(600)
    assert page.evaluate('window.queryCalls') == 2
    assert page.evaluate('window.previousLabel.isConnected')
    expect(label).to_be_visible()
    errors = page.evaluate("events.filter(event => event.type === 'renderError')")
    assert not any(event.get('fatal', True) for event in errors)
    assert len(errors) == (1 if failures == -1 else 0)
    if errors:
        assert errors[0]['stage'] == 'featureQuery'
        assert errors[0]['severity'] == 'info'
    # A later user action can recover, and the same failure is not reported again.
    page.evaluate("""() => {
      window.queryFailures = 0;
      __testMap.fire('moveend'); __testMap.triggerRepaint();
    }""")
    page.wait_for_function('() => window.queryCalls >= 3')
    expect(label).to_be_visible()
    assert not page.evaluate("events.some(event => event.type === 'renderError' && event.fatal)")


def test_failed_picking_keeps_selection_and_reports_once(
        navigation_page, navigation_bundle, navigation_server):
    page = navigation_page
    expose_map(page)
    load(page, navigation_server, 1)
    page.evaluate("""() => {
      const point = __testMap.project([0, 0]);
      __testMap.fire('click', {point, lngLat: __testMap.unproject(point)});
    }""")
    page.wait_for_function("() => events.some(event => event.type === 'objectSelected')")
    page.evaluate("""() => {
      window.events = []; window.queryCalls = 0;
      __testMap.queryRenderedFeatures = () => {
        window.queryCalls++; throw new Error('Injected picking failure');
      };
      const point = __testMap.project([0, 0]);
      for (let i = 0; i < 2; i++)
        __testMap.fire('click', {point, lngLat: __testMap.unproject(point)});
    }""")
    assert page.evaluate('window.queryCalls') == 4
    assert not page.evaluate("events.some(event => event.type === 'objectSelectionCleared')")
    errors = page.evaluate("events.filter(event => event.type === 'renderError')")
    assert len(errors) == 1 and errors[0]['fatal'] is False
