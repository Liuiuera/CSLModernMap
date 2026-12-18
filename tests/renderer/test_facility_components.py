from csmodernmap.cmm import Building, MapDocument, Vec2
from csmodernmap.services.poi import build_facility_groups


def _building(ident, *, points, **fields):
    return Building.from_dict(dict(id=ident, footprint=points, **fields))


def _square(cx: float, cz: float, half: float = 4.0):
    return [
        Vec2(cx - half, cz - half), Vec2(cx + half, cz - half),
        Vec2(cx + half, cz + half), Vec2(cx - half, cz + half),
    ]


def test_orphan_and_cycle_relationships_are_diagnostic_and_deterministic():
    orphan = _building(1, icls="AirportBuildingAI", parent_building_id="999",
                      points=_square(0, 0))
    cycle_a = _building(2, icls="AirportBuildingAI", sub_building_id="3",
                       parent_building_id="3", points=_square(100, 0))
    cycle_b = _building(3, icls="AirportBuildingAI", sub_building_id="2",
                       parent_building_id="2", points=_square(120, 0))
    catalog = build_facility_groups(MapDocument.from_dict({"buildings": [orphan, cycle_a, cycle_b]}))
    assert "ORPHAN_PARENT:1:999" in catalog.issues
    assert any(issue.startswith("PARENT_CYCLE:") for issue in catalog.issues)
    assert catalog.group_for_building(2).root_building_ids == [2]


def test_block_candidates_preserve_exact_gap_and_missing_footprints():
    from types import SimpleNamespace
    from csmodernmap.services.poi.block_geometry import BlockGeometry

    members = [SimpleNamespace(source=SimpleNamespace(id=i, kind="building"),
                               anchor=Vec2(x, z))
               for i, (x, z) in enumerate(((0, 0), (10, 0), (16, 0), (0, 80), (999, 0)))]
    geometry = BlockGeometry(MapDocument.from_dict({"buildings": [
        _building(0, points=_square(0, 0)), _building(1, points=_square(10, 0)),
        _building(4, points=_square(999, 0, 900)),
    ]}), members)
    for gap in (0, 1.99, 2, 20, 100):
        expected = {(i, j) for i, a in enumerate(members) for j, b in enumerate(members)
                    if i < j and geometry.near(a, b, gap)}
        from csmodernmap.services.poi.merge import _footprint_pairs
        pairs = list(_footprint_pairs(members, geometry, gap, gap + 2 * geometry.max_extent))
        actual = {tuple(sorted((i, j))) for i, j in pairs if geometry.near(members[i], members[j], gap)}
        assert expected == actual
        if gap == 2:
            assert actual == {(0, 1), (1, 2)}
            assert len(pairs) == 2


def test_same_named_ramps_use_their_own_direction():
    from csmodernmap.services.poi import POIJobParams
    from csmodernmap.services.poi.service import _collect_highway_gates

    ramps = [dict(id=i, kind="ROAD", name="HighwayRamp", level="HIGHWAY",
                  start_id=a, end_id=b, lane_summary={"direction": direction})
             for i, a, b, direction in [(1, 1, 2, -1), (2, 2, 3, 1)]]
    road = dict(id=3, kind="ROAD", name="Road", level="MAIN", start_id=3, end_id=4)
    for segments in (ramps, ramps[::-1]):
        document = MapDocument.from_dict(dict(
            metadata={"origin": {"game": "cs1"}},
            nodes=[dict(id=i, pos=[i, 0, 0]) for i in range(1, 5)], networks=[*segments, road]))
        gates = _collect_highway_gates(document, POIJobParams())
        assert [(g.source.id, g.kind) for g in gates] == [(2, "highway_exit")]


def test_building_links_are_canonical_for_poi_and_partial_rendering():
    from csmodernmap.layers.building_layer import BuildingLayer

    root = _building(8, points=_square(0, 0), child_ids=[3, 4], sub_building_id='999')
    child = _building(3, points=_square(1, 0), parent_id=8, parent_building_id='999')
    other = _building(4, points=_square(2, 0))
    document = MapDocument.from_dict({'buildings': [child, root, other]})
    catalog = build_facility_groups(document)
    assert catalog.building_parents == {3: 8, 4: 8}
    assert not any('999' in issue for issue in catalog.issues)
    layer = BuildingLayer()
    from types import SimpleNamespace
    from csmodernmap.cmm import DocumentSession
    session = DocumentSession(document)
    session._prepare_detail_policy = SimpleNamespace(building_min_area=0)
    layer.prepare(session, None)
    assert list(layer._group_buildings(document.buildings)) == [[root, child, other]]
    assert list(layer._group_buildings([other, child])) == [[child, other]]
    assert root.to_dict()['sub_building_id'] == '3'
    assert child.to_dict()['parent_building_id'] == '8'


def test_anonymized_old_building_links_stay_removed_after_roundtrip():
    from csmodernmap.cmm.anonymize import anonymize

    root = _building(1, points=_square(0, 0, 20), sub_building_id='2')
    small = _building(2, points=_square(1, 1, .5), parent_building_id='1', sub_building_id='3')
    child = _building(3, points=_square(2, 2, 20), parent_building_id='2')
    document = MapDocument.from_dict({'buildings': [root, small, child]})
    assert root.child_ids == [2] and child.parent_id == 2
    cleaned = anonymize(document, drop_small_buildings=True)
    one, three = [Building.from_dict(b.to_dict()) for b in cleaned.buildings]
    assert one.child_ids == [] and three.parent_id is None
    assert root.child_ids == [2] and child.parent_id == 2
