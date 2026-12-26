"""Geometry regressions shared by road ordering, PNG and preview."""
from types import SimpleNamespace

import shapely as sh

from csmodernmap.cmm import Polygon, Vec2
from csmodernmap.surface_geometry import polygon_rings, surface
from csmodernmap.zone_geometry import functional_zone_geometries


def zones(rectangles):
    items = [SimpleNamespace(id=i, owner_building_id=1, grid_points=[],
                             boundary=Polygon(tuple(Vec2(*p) for p in sh.box(*box).exterior.coords)))
             for i, box in enumerate(rectangles, 1)]
    representative, polygons, ids = next(functional_zone_geometries(reversed(items)))
    assert representative is items[0] and ids == list(range(1, len(items)+1))
    return [sh.Polygon(p[0], p[1:]) for p in polygons]


def test_shared_zone_edge_is_not_a_hole():
    result, = zones([(0, 0, 4, 5), (4, 0, 6, 4)])
    assert result.is_valid and result.area == 28 and not result.interiors


def test_zone_hole_island_and_disjoint_component():
    parts = zones([(0, 0, 10, 2), (0, 8, 10, 10), (0, 2, 2, 8), (8, 2, 10, 8),
                   (4, 4, 6, 6), (12, 0, 13, 1)])
    assert sorted(p.area for p in parts) == [1, 4, 64]
    assert sum(len(p.interiors) for p in parts) == 1


def test_non_area_contacts_and_bow_tie():
    assert not polygon_rings(sh.box(0, 0, 1, 1).intersection(sh.box(1, 0, 2, 1)))
    assert surface([(0, 0), (2, 2), (0, 2), (2, 0)]).area == 2
