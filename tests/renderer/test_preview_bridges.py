"""3D junction footprints, height continuity and legacy bridge compatibility."""
from collections import Counter
import json
import logging
from pathlib import Path
import shutil
import subprocess

import pytest
import shapely as sh

from csmodernmap.cmm import DocumentSession, MapDocument, Polygon, SegmentMode
from csmodernmap.export_clip import clip_bridges
from csmodernmap.preview_geojson import _preview_3d_bridges


def junction(*, length=60, bad_neighbor=False):
    nodes = {1: [-length, 20, 0], 2: [0, 20, 0], 3: [60, 28, 15], 4: [60, 12, -15],
             5: [-120, 20, 0], 6: [-30, 40, -50], 7: [-30, 40, 50]}
    # 前三段共用节点。第四段普通桥接左端，第五段从上方跨过。
    arms = [
        (1, 2, [(-length, -5), (0, -5), (0, 0), (0, 5), (-length, 5)]),
        (2, 3, [(0, .01), (15, .01), (60, 10), (60, 20), (0, 5)]),
        (4, 2, [(0, 0), (15, 0), (60, -10), (60, -20), (0, -5)]),
        (5, 1, None), (6, 7, None),
    ]
    if bad_neighbor:
        arms.append((1, 6, None))  # 节点 1 变成缺少轮廓的三岔口。
    return MapDocument.from_dict({
        "nodes": [dict(id=i, pos=p) for i, p in nodes.items()],
        "networks": [dict(id=i, kind="ROAD", mode="ELEVATED", width=10, start_id=a, end_id=b,
                          level="HIGHWAY" if i != 2 else "BRANCH", footprint=ring,
                          geometry=dict(points=[nodes[a], nodes[b]]))
                     for i, (a, b, ring) in enumerate(arms, 1)]})


def bridges(doc):
    return _preview_3d_bridges(DocumentSession(doc).road_scene())


def test_junction_is_partitioned_by_road_and_skips_flyover():
    data = bridges(junction())
    assert [b["id"] for b in data if "deck" in b] == [1, 2, 3]
    assert data[-1]["pierExclusions"] == [(37.5, 62.5)]
    shared = Counter()
    for b in data[:3]:
        deck = b["deck"]
        ring, indices = deck["ring"], deck["triangles"]
        triangles = [sh.Polygon([ring[j] for j in indices[i:i+3]]) for i in range(0, len(indices), 3)]
        assert sh.union_all(triangles).equals(sh.Polygon(ring))
        for i in deck["inner"]:
            if i != deck["cap"][1]:
                shared[tuple(sorted((ring[i], ring[(i+1) % len(ring)])))] += 1
    assert len(shared) == 3 and set(shared.values()) == {2}


@pytest.mark.parametrize("offset, accepted", [(.025, True), (.035, False)])
def test_junction_snap_distance(offset, accepted):
    doc = junction()
    doc.network(2).footprint = Polygon([(0, 0), (15, offset), (60, 10), (60, 20), (0, 5)])
    assert [b["id"] for b in bridges(doc) if "deck" in b] == ([1, 2, 3] if accepted else [])


@pytest.mark.parametrize("offset, width, result", [(7.9, 10, "cap"), (8.1, 10, "splice"),
                                                  (6, 14, "splice"), (6, 20, None)])
def test_end_section_offset_and_width(offset, width, result):
    doc = junction()
    x = -60 + offset
    doc.network(1).footprint = Polygon([(x, -width/2), (0, -5), (0, 0), (0, 5), (x, width/2)])
    data = bridges(doc)
    assert [b["id"] for b in data if "deck" in b] == ([1, 2, 3] if result else [])
    if result is None:
        return
    deck = data[0]["deck"]
    if result == "cap":
        node, i = deck["cap"]
        assert node == 1 and deck["ring"][i][0] == x
    else:
        assert "cap" not in deck
        i = deck["splice"]["index"]
        assert i in deck["inner"] and x < deck["ring"][i][0] < 0


@pytest.mark.parametrize("footprint", [None, [(0, 0), (60, 10), (0, 5), (60, 20)],
                                       [(3, 0), (15, 0), (60, 10), (60, 20), (3, 5)]])
def test_incomplete_junction_keeps_all_original_strips(footprint, caplog):
    doc = junction()
    doc.network(2).footprint = Polygon(footprint) if footprint else None
    with caplog.at_level(logging.INFO):
        assert not any("deck" in b for b in bridges(doc))
    assert "using centerlines" in caplog.text


def test_local_fallback_stops_at_safe_section():
    data = bridges(junction(bad_neighbor=True))
    assert [b["id"] for b in data if "deck" in b] == [1, 2, 3]
    deck = data[0]["deck"]
    i = deck["splice"]["index"]
    assert "cap" not in deck and i in deck["inner"]
    assert -60 < deck["ring"][i][0] < 0
    assert not any("deck" in b for b in bridges(junction(length=8, bad_neighbor=True)))


def test_ground_connection_is_not_a_fork():
    doc = junction()
    doc.network(2).mode = SegmentMode.GROUND
    assert not any("deck" in b for b in bridges(doc))


def test_clipping_discards_only_incomplete_groups_without_mutating_source():
    data = json.loads(json.dumps(bridges(junction())))
    assert clip_bridges(data, [-130, -60, 70, 60]) == data
    for bounds in ([-130, -60, 70, 18], [-130, -60, 45, 60]):
        clipped = clip_bridges(data, bounds)
        assert not any("deck" in b for b in clipped)
        assert all(b["deck"] for b in data[:3])
        assert all(x <= bounds[2] and z <= bounds[3] for b in clipped for x, _, z in b["points"])


def test_viewer_shares_heights_by_node_and_connects_ordinary_span():
    viewer = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer/viewer"
    if not shutil.which("node"):
        pytest.skip("Viewer requires Node.js")
    script = """
import assert from "node:assert/strict";
import fs from "node:fs";
import * as lib from "./src/bridge-geometry.ts";
const bs = JSON.parse(fs.readFileSync(0, "utf8")), ground = () => 0;
const {decks, caps} = lib.junctionDecks(bs, ground, .75);
const [left, up, down, ordinary, flyover] = bs;
assert.equal(decks.size, 3);
assert(!decks.has(flyover));
const at = (b,x) => decks.get(b).ring.find(p => p[0] === x && Math.abs(p[2]) < .02);
assert.deepEqual(at(up,15), at(down,15));
assert.deepEqual(at(up,0), at(left,0));
const heights = b => lib.deckHeight(decks.get(b).ring,b.deck.triangles);
assert(heights(up)(45,11) > 17 && heights(down)(45,-11) < 13);
const original = lib.bridgeSections(ordinary, ground, .75);
const joined = lib.joinBridgeEnds(original, ordinary, caps);
assert.deepEqual(joined.at(-1), caps.get(1));
assert.notDeepEqual(original.at(-1), caps.get(1));
assert.deepEqual(joined[0], original[0]);
const piers = lib.bridgePiers(decks.get(up).dense, up.width, [30], ground, heights(up));
assert.equal(piers.length, 12);
for (const [x,y,z] of piers.slice(-4)) assert(Math.abs(y+.8-heights(up)(x,z)) < 1e-6);
assert.equal(lib.junctionDecks([ordinary,flyover], ground, .75).decks.size, 0);
"""
    subprocess.run(["node", "--input-type=module", "-e", script], cwd=viewer, input=json.dumps(bridges(junction())),
                   text=True, check=True)
