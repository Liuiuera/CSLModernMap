"""Regression checks for shared rail corridors in generated RMP projects."""
import os

import pytest

from csmodernmap.rmp_generation import generate_rmp
from test_rmp_editor_browser import command, editor


@pytest.mark.parametrize("geometry", ["shared", "detour", "stop_direct"])
def test_shared_metro_skip_stop_and_detour(geometry):
    from test_cs2_native_transit import native_document
    from csmodernmap.cmm import MapDocument

    data = native_document(((101, 102, 103, 101),)).to_dict()
    detour = geometry == "detour"
    if detour:
        data["networks"][-1]["geometry"]["points"] = [
            [2000, 0, 0], [1500, 0, 1000], [500, 0, 1000], [0, 0, 0]]
    if geometry == "stop_direct":
        data["routes"][0].update(geometry_kind="stop_direct", legs=None, path_segment_ids=[])
        data["networks"] = []
    result = generate_rmp(MapDocument.from_dict(data), {"types": ["Metro"], "line_ids": [10]})
    a, b, c, back = result["lines"][0]["chains"][0]
    assert a == back
    segments = {frozenset((r["start"], r["end"])): r for r in result["corridors"]}
    a, b, c = ("stn_cmm_" + s for s in (a, b, c))
    assert set(segments) == ({frozenset((a, b)), frozenset((b, c))}
                             | ({frozenset((a, c))} if detour else set()))
    assert len(result["corridors"]) == len(segments)
    assert result["diagnostics"]["editor_scene"]["lines"][0]["paths"]
    assert all(len(row["points"]) == 2 for pair, row in segments.items() if b in pair)
    if detour:
        assert len(segments[frozenset((a, c))]["points"]) > 2


@pytest.mark.browser
@pytest.mark.skipif(os.environ.get("CSL_RMP_BROWSER_TEST") != "1", reason="opt-in built RMP editor integration test")
def test_shared_metro_project_reopens_with_independent_stop_sequences(editor):
    from csmodernmap.cmm import MapDocument
    from csmodernmap.external_edit.rmp_graph import build_editor_draft
    from test_cs2_native_transit import native_document

    data = native_document(((101, 102, 103), (103, 101))).to_dict()
    data["transit_lines"].append({**data["transit_lines"][0], "id": 11, "name": "Express"})
    data["routes"][1]["line_id"] = 11
    draft = build_editor_draft(generate_rmp(MapDocument.from_dict(data), {"types": ["Metro"]}))
    assert command(editor, "loadProject", project=draft)["type"] == "loaded"
    project = command(editor, "saveProject")["project"]
    edges = project["graph"]["edges"]
    assert len(edges) == 2
    assert all(e["attributes"]["cmmSourceLineIds"] == [10, 11] for e in edges)
    assert all(e["attributes"]["type"] == "diagonal" for e in edges)
    local, express = (r["stops"][0] for r in sorted(project["graph"]["attributes"]["cmmRoutes"],
                                                    key=lambda r: r["id"]))
    assert len(local) == 3 and express == [local[2], local[0]]
    assert command(editor, "loadProject", project=project)["type"] == "loaded"
    assert command(editor, "saveProject")["project"]["graph"] == project["graph"]
