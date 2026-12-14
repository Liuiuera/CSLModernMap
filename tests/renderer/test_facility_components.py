from csmodernmap.data import Building, MapData, Point
from csmodernmap.services.poi import build_facility_groups


def _square(cx: float, cz: float, half: float = 4.0):
    return [
        Point(cx - half, 0, cz - half), Point(cx + half, 0, cz - half),
        Point(cx + half, 0, cz + half), Point(cx - half, 0, cz + half),
    ]


def test_orphan_and_cycle_relationships_are_diagnostic_and_deterministic():
    orphan = Building(1, icls="AirportBuildingAI", parent_building_id="999",
                      points=_square(0, 0))
    cycle_a = Building(2, icls="AirportBuildingAI", sub_building_id="3",
                       parent_building_id="3", points=_square(100, 0))
    cycle_b = Building(3, icls="AirportBuildingAI", sub_building_id="2",
                       parent_building_id="2", points=_square(120, 0))
    catalog = build_facility_groups(MapData(buildings=[orphan, cycle_a, cycle_b]))
    assert "ORPHAN_PARENT:1:999" in catalog.issues
    assert any(issue.startswith("PARENT_CYCLE:") for issue in catalog.issues)
    assert catalog.group_for_building(2).root_building_ids == [2]
