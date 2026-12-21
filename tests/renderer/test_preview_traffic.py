"""Traffic widths and directional offsets evaluated by the Viewer's style engine."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_traffic_profiles_and_zoom_interpolation():
    viewer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer"
    if not shutil.which("node") or not (viewer / "node_modules/vite").exists():
        pytest.skip("Viewer Node dependencies are required")
    script = """
import assert from 'node:assert/strict';
import {runnerImport} from 'vite';
import {createPropertyExpression, latest} from '@maplibre/maplibre-gl-style-spec';

const {module: {indexTrafficProfiles, trafficStyles}} = await runnerImport('./src/road-paint.ts');
const {module: {metersPerPixelAtZero}} = await runnerImport('./src/routing/geometry.ts');
const road = {surface: true, physicalWidth: 16 * metersPerPixelAtZero / 2**16,
  splitDirections: true, styleKey: 'main'};
const features = [road, {...road, forwardSide: 1}, {...road, forwardSide: -1},
  {...road, splitDirections: false}, {...road, surface: false, splitDirections: false}]
  .map(properties => ({properties}));
const profiles = indexTrafficProfiles(features);
assert.equal(profiles.length, 4);
assert.equal(features[0].properties.trafficProfile, features[1].properties.trafficProfile);

function styles(lineWidth, hidden = false, scale = 1) {
  const layers = trafficStyles(profiles, {levels: {main: {lineWidth, enabled: true}}}, hidden, () => scale);
  return (index, zoom, id, expectedWidth, expectedOffset) => {
    const layer = layers.find(s => s.layer.id === 'traffic-' + id);
    for (const [field, expected] of [['width', expectedWidth], ['offset', expectedOffset]]) {
      const expr = createPropertyExpression(layer[field], 'line-' + field, latest.paint_line['line-' + field]);
      assert.equal(expr.result, 'success');
      const actual = expr.value.evaluate({zoom}, features[index]);
      assert.ok(Math.abs(actual-expected) < 1e-8, id + ' ' + field + ' at ' + zoom + ' = ' + actual);
    }
  };
}
const check = styles(5);
check(0, 16, 'base', 16, 0);
check(0, 16, 'forward-fill', 5.44, -4.63);
check(0, 16, 'backward-casing', 6.74, 4.63);
check(2, 16, 'forward-casing', 6.74, 4.63);
check(3, 16, 'forward-fill', 10, 0);
check(4, 16, 'forward-fill', 4, 0);
// Width caps at the next integer zoom. Preserve interpolation across the bend.
check(0, 16.5, 'forward-fill', 5.44 + .56*(Math.SQRT2-1), -4.63 - 7.72*(Math.SQRT2-1));
const hidden = styles(5, true);
hidden(0, 17, 'base', 14, 0);
hidden(0, 17, 'forward-fill', 4.76, -3.97);
styles(7, false, 1.5)(4, 16, 'forward-fill', 8.4, 0);
"""
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=viewer, check=True)
