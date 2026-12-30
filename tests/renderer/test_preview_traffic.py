"""Check traffic styling through the same MapLibre expressions used by the viewer."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_traffic_direction_and_custom_ramp():
    viewer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer"
    if not shutil.which("node") or not (viewer / "node_modules/vite").exists():
        pytest.skip("Viewer Node dependencies are required")
    script = """
import assert from 'node:assert/strict';
import {runnerImport} from 'vite';
import {createPropertyExpression, latest} from '@maplibre/maplibre-gl-style-spec';

const {module: {prepareTrafficFeatures, trafficStyles, trafficColor, trafficOpacity}} =
  await runnerImport('./src/road-paint.ts');
const road = {level: 'main', styleKey: 'main:ground', surface: true, physicalWidth: 16,
  splitDirections: true, forwardSide: 1, forwardCongestion: .41, backwardCongestion: .8};
const features = [road, {...road, forwardSide: -1},
  {...road, splitDirections: false, backwardCongestion: -1}].map(properties => ({properties}));
prepareTrafficFeatures(features);
const [normal, reversed, oneWay] = features;
const theme = {levels: {'main:ground': {lineWidth: 5, enabled: true}}};
const styles = trafficStyles(theme, false, () => 1);
const direction = role => styles.find(style => style.layer.role === role);
function evaluate(expr, name, feature) {
  const result = createPropertyExpression(expr, name, latest.paint_line[name]);
  assert.equal(result.result, 'success', name);
  return result.value.evaluate({zoom: 16}, feature);
}
const offset = (role, feature) => evaluate(direction(role).offset, 'line-offset', feature);
const forward = offset('forward', normal);
assert.ok(forward * offset('backward', normal) < 0);
assert.equal(offset('forward', reversed), -forward);
assert.equal(offset('forward', oneWay), 0);

// A custom threshold must survive even when the colors match an older preset.
const ramp = [[0,'#61A96A'],[.41,'#E6B54D'],[.64,'#D85B4A'],[.88,'#D85B4A'],[1,'#D85B4A']];
const paint = {ramp, noDataColor: '#D9DDDA'};
for (const {layer, width} of styles) {
  assert.ok(evaluate(width, 'line-width', normal) > 0);
  for (const dark of [false, true]) {
    const color = evaluate(trafficColor(layer, paint, dark), 'line-color', normal);
    if (layer.role === 'forward') assert.deepEqual(color, evaluate(ramp[1][1], 'line-color', normal));
    assert.ok(Number.isFinite(evaluate(trafficOpacity(layer, dark), 'line-opacity', normal)));
  }
}
"""
    subprocess.run(["node", "--input-type=module", "-"], input=script, text=True, cwd=viewer, check=True)
