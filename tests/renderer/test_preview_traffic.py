"""Traffic LOD layers, low-saturation ramps, widths, and offsets evaluated by MapLibre."""
import shutil
import subprocess
from pathlib import Path

import pytest


def test_traffic_lod_layers_widths_offsets_and_ramps():
    viewer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer"
    if not shutil.which("node") or not (viewer / "node_modules/vite").exists():
        pytest.skip("Viewer Node dependencies are required")
    script = """
import assert from 'node:assert/strict';
import {runnerImport} from 'vite';
import {createPropertyExpression, latest} from '@maplibre/maplibre-gl-style-spec';

const {module: {prepareTrafficFeatures, trafficStyles, trafficColor, trafficOpacity, trafficLayers}} =
  await runnerImport('./src/road-paint.ts');
const {module: {mutedLightTrafficRamp, mutedDarkTrafficRamp, resolveTrafficRamp}} =
  await runnerImport('./src/traffic-paint.ts');
const {module: {metersPerPixelAtZero}} = await runnerImport('./src/routing/geometry.ts');

// Verify legacy preset ramps upgrade to low-saturation light/dark palettes while custom ramps stay intact.
assert.deepEqual(resolveTrafficRamp([[0, '#61A96A'], [.3, '#E6B54D'], [.6, '#D85B4A'], [.85, '#D85B4A'], [1, '#D85B4A']], false), mutedLightTrafficRamp);
assert.deepEqual(resolveTrafficRamp([[0, '#49C58A'], [.3, '#F0C252'], [.6, '#F5685F'], [.85, '#F5685F'], [1, '#F5685F']], true), mutedDarkTrafficRamp);
const customRamp = [[0, '#112233'], [1, '#445566']];
assert.deepEqual(resolveTrafficRamp(customRamp, false), customRamp);

// Scheme A layer structure: base + overview + district + forward/backward (no casing layers).
assert.deepEqual(trafficLayers.map(l => l.id), [
  'traffic-base', 'traffic-overview', 'traffic-district', 'traffic-forward-fill', 'traffic-backward-fill',
]);
assert.equal(trafficLayers.find(l => l.id === 'traffic-overview').maxzoom, 12.5);
assert.equal(trafficLayers.find(l => l.id === 'traffic-forward-fill').cap, 'butt');
assert.equal(trafficLayers.find(l => l.id === 'traffic-forward-fill').join, 'bevel');

const meterWidth = 16 * metersPerPixelAtZero / 2**16; // 16 px at z16
const baseMain = {
  geometryRole: 'traffic', surface: true, physicalWidth: meterWidth,
  level: 'main', styleKey: 'main:ground', splitDirections: true,
  forwardCongestion: 0.2, backwardCongestion: 0.8,
};
const features = [
  {...baseMain, forwardSide: 1},
  {...baseMain, forwardSide: -1},
  {...baseMain, level: 'highway', styleKey: 'highway:ground', splitDirections: false, backwardCongestion: -1},
  {...baseMain, level: 'branch', styleKey: 'branch:ground', surface: false, splitDirections: false, backwardCongestion: -1},
].map(properties => ({properties}));

prepareTrafficFeatures(features);
assert.equal(features[0].properties.trafficMaxCongestion, 0.8);
assert.equal(features[0].properties.trafficArterial, true);
assert.equal(features[0].properties.trafficSplit, true);
assert.equal(features[2].properties.trafficSplit, false);
assert.equal(features[3].properties.trafficArterial, false);
// Higher congestion and higher road rank sort above free branch segments.
assert.ok(features[0].properties.trafficSortBackward > features[0].properties.trafficSortForward);
assert.ok(features[2].properties.trafficSortMax > features[3].properties.trafficSortMax);

const theme = {levels: {
  'main:ground': {lineWidth: 5, enabled: true},
  'highway:ground': {lineWidth: 6, enabled: true},
  'branch:ground': {lineWidth: 4, enabled: true},
}};

function evalProp(expr, propName, zoom, feature) {
  const compiled = createPropertyExpression(expr, propName, latest.paint_line[propName]);
  assert.equal(compiled.result, 'success', propName + ': ' + JSON.stringify(compiled.value));
  return compiled.value.evaluate({zoom}, feature);
}

const styles = trafficStyles(theme, false, () => 1);
const byId = id => styles.find(s => s.layer.id === 'traffic-' + id);

// Near z16: 16px main road -> dual band = 16 * 0.27 * 0.94 = 4.0608px, centerline-hugging offset = min(4.0608*0.6 + 0.55, 16*0.24) = 2.98648px
const mainW = evalProp(byId('forward-fill').width, 'line-width', 16, features[0]);
const mainOffF = evalProp(byId('forward-fill').offset, 'line-offset', 16, features[0]);
const mainOffB = evalProp(byId('backward-fill').offset, 'line-offset', 16, features[0]);
assert.ok(Math.abs(mainW - 16 * 0.27 * 0.94) < 1e-6, 'mainW=' + mainW);
assert.ok(Math.abs(mainOffF - -(mainW * 0.6 + 0.55)) < 1e-6, 'mainOffF=' + mainOffF);
assert.ok(Math.abs(mainOffB - (mainW * 0.6 + 0.55)) < 1e-6, 'mainOffB=' + mainOffB);

// Flipped forwardSide flips offset sign symmetrically
assert.ok(Math.abs(evalProp(byId('forward-fill').offset, 'line-offset', 16, features[1]) + mainOffF) < 1e-6);

// One-way highway is centered (offset 0) and wider than a split band (capped at 6.4px)
assert.equal(evalProp(byId('forward-fill').offset, 'line-offset', 16, features[2]), 0);
assert.ok(Math.abs(evalProp(byId('forward-fill').width, 'line-width', 16, features[2]) - 6.4) < 1e-6);

// Non-surface branch uses theme lineWidth * 0.54 * 0.78 (clamped >= 1.8)
assert.ok(Math.abs(evalProp(byId('forward-fill').width, 'line-width', 16, features[3]) - 1.8) < 1e-6);

// Overview & District widths, colors, and opacities compile cleanly in both light and dark themes
for (const dark of [false, true]) {
  for (const layer of trafficLayers) {
    const col = trafficColor(layer, {noDataColor: '#D9DDDA'}, dark);
    const op = trafficOpacity(layer, dark, 1);
    evalProp(col, 'line-color', 16, features[0]);
    const evaluatedOp = evalProp(op, 'line-opacity', layer.role === 'district' ? 12.5 : 16, features[3]);
    if (layer.role === 'district') assert.equal(evaluatedOp, 0); // Branch fades in starting at z12.5
  }
}

// Standalone mode (hideRoads=true) caps road base width at 14px
const hidden = trafficStyles(theme, true, () => 1);
const baseW17 = evalProp(hidden.find(s => s.layer.id === 'traffic-base').width, 'line-width', 17, features[0]);
assert.ok(Math.abs(baseW17 - 14) < 1e-6, 'baseW17=' + baseW17);
"""
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=viewer, check=True)
