from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

VIEWER = Path(__file__).resolve().parents[2] / 'dev/CSLModernMapRenderer/viewer'


@pytest.fixture(scope='module')
def geometry_module(tmp_path_factory):
    if not shutil.which('node') or not (VIEWER/'node_modules/typescript').exists():
        pytest.skip('Viewer Node dependencies are required')
    output = tmp_path_factory.mktemp('preview-bridges')/'bridge-geometry.mjs'
    setup = """
const fs = require('node:fs'), ts = require('typescript');
const source = fs.readFileSync('src/bridge-geometry.ts','utf8');
const compilerOptions = {module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022};
fs.writeFileSync(process.argv[1], ts.transpileModule(source, {compilerOptions}).outputText);
"""
    subprocess.run(['node', '-e', setup, str(output)], check=True, cwd=VIEWER)
    return json.dumps(output.as_uri())


@pytest.fixture(scope='module')
def sections(geometry_module):
    def evaluate(points, *, ground='()=>0', start=False, end=False, shadow=False):
        bridge = dict(width=8, points=points, groundStart=start, groundEnd=end)
        code = f"""
import {{bridgeSections, bridgeShadowSection}} from {geometry_module};
const ground = {ground};
const road = bridgeSections({json.dumps(bridge)}, ground, .75);
console.log(JSON.stringify({json.dumps(shadow)} ? road.map(s => bridgeShadowSection(s, ground)) : road));
"""
        return json.loads(subprocess.check_output(['node', '--input-type=module', '-e', code], text=True))
    return evaluate


def test_river_span_keeps_deck_above_channel_and_lands_on_banks(sections):
    road = sections([[0, 24, 0], [100, 24, 0]], ground='x=>x>5 && x<95 ? -40 : 10', start=True, end=True)
    heights = [left[1] for left, right in road]
    assert heights[0] == heights[-1] == pytest.approx(10.25)
    assert heights[len(road)//2] == pytest.approx(18)
    assert heights[:3] == sorted(heights[:3]) and heights[:3] == pytest.approx(heights[:-4:-1])
    assert all(left[1] == right[1] >= 10 for left, right in road)


def test_long_span_clears_ridge_and_preserves_deck_levels(sections):
    ground = '(x,z)=>Math.max(0,30-Math.abs(x-50)+z)'
    lower = sections([[0, 12, 0], [100, 12, 0]], ground=ground)
    upper = sections([[0, 56, 0], [100, 56, 0]], ground=ground)
    assert len(lower) > 2
    for pair, high in zip(lower, upper, strict=True):
        for (x, y, z), (_, other_y, _) in zip(pair, high, strict=True):
            assert max(0, 30-abs(x-50)+z) < y < other_y == 42
    assert lower[0][0][0] < 0 and lower[-1][0][0] > 100


def test_short_approach_meets_both_edges_on_a_side_slope(sections):
    road = sections([[0, 16, 0], [8, 16, 0]], ground='(x,z)=>x*.25+z', start=True, end=True)
    assert len(road) >= 3
    for x, y, z in road[0] + road[-1]:
        assert y == pytest.approx(x*.25+z+.25)
    assert road[len(road)//2][0][1] == pytest.approx(12)


def test_repeated_points_do_not_create_invalid_tangents(sections):
    road = sections([[0, 12, 0], [0, 10, 0], [8, 12, 0], [8, 12, 0], [8, 12, 8], [8, 16, 8]])
    assert len(road) == 3
    assert road[0][0][1] == 9 and road[-1][0][1] == 12
    for (x, _, z), (a, _, b) in road:
        assert (x-a)**2 + (z-b)**2 == pytest.approx(8**2)
    assert not sections([[1, 1, 1], [1, 2, 1]])


def test_bridge_shadow_casts_southeast_and_fades_at_banks(sections):
    points = [[0, 32, 0], [100, 32, 0]]
    ground = 'x=>x>15 && x<85 ? -60 : 20'
    shadow = sections(points, ground=ground, start=True, end=True, shadow=True)
    assert shadow[0][0]['opacity'] == shadow[-1][1]['opacity'] == 0
    assert 0 < shadow[1][0]['opacity'] < shadow[2][0]['opacity'] <= 1
    left, right = shadow[len(shadow)//2]
    # +X 北，+Z 西。深水也须保持投影靠近原桥，且两侧留有羽化宽度。
    south = 50 - (left['x']+right['x'])/2
    east = -(left['z']+right['z'])/2
    assert 0 < south == pytest.approx(east) and east < 8
    assert left['z'] - right['z'] > 8
    reverse = sections(points[::-1], ground=ground, start=True, end=True, shadow=True)
    assert reverse[len(reverse)//2] == [right, left]


def piers(module, bridges, ground='()=>0'):
    code = f"""
import {{bridgeSections, pierDistances, bridgePiers}} from {module};
const bridges = {json.dumps(bridges)}, ground = {ground};
const stations = pierDistances(bridges);
console.log(JSON.stringify(bridges.flatMap(b => bridgePiers(
    bridgeSections(b, ground, .75), b.width, stations.get(b) ?? [], ground))));
"""
    points = json.loads(subprocess.check_output(['node', '--input-type=module', '-e', code], text=True))
    assert len(points) % 12 == 0
    return [points[i:i+12] for i in range(0, len(points), 12)]


def test_piers_join_short_reversed_segments_and_skip_crossings(geometry_module):
    bridges = [dict(start=i, end=i+1, width=12, points=[[i*20, 24, 0], [(i+1)*20, 24, 0]])
               for i in range(10)]
    bridges[2].update(start=3, end=2, points=[[60, 24, 0], [40, 24, 0]])
    assert not piers(geometry_module, bridges[:1])
    columns = piers(geometry_module, bridges, 'x=>x*.05')
    assert len(columns) == 3
    for column, station in zip(columns, [50, 100, 150], strict=True):
        assert sum(p[0] for p in column[:4])/4 == pytest.approx(station)
        assert all(y < x*.05 for x, y, z in column[:4])
        assert all(16.5 <= y < 18 for x, y, z in column[-4:])
    bridges[4]['pierExclusions'] = [[12, 28]]
    assert len(piers(geometry_module, bridges)) == 2


def test_piers_follow_curve_and_deck_slope_and_omit_low_clearance(geometry_module):
    bridge = dict(start=1, end=2, width=10, groundStart=True, groundEnd=True,
                  points=[[0, 10, 0], [30, 10, 0], [30, 30, 70]])
    column, = piers(geometry_module, [bridge])
    assert sum(p[0] for p in column[:4])/4 == pytest.approx(30)
    assert sum(p[2] for p in column[:4])/4 == pytest.approx(20)
    for x, y, z in column[-4:]:
        deck = (10 + 20*z/70)*.75
        assert deck-1.5 < y < deck
    assert not piers(geometry_module, [bridge], '()=>24')


def test_pier_base_reaches_below_all_corners_on_a_steep_bank(geometry_module):
    bridge = dict(start=1, end=2, width=16, points=[[0, 60, 0], [100, 60, 0]])
    column, = piers(geometry_module, [bridge], '(x,z)=>z*4')
    assert all(y < z*4 for x, y, z in column[:4])
    assert not piers(geometry_module, [bridge], '()=>39')
