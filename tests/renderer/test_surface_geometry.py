"""Geometry regressions shared by road ordering, PNG and preview."""
from math import cos, radians, sin
from types import SimpleNamespace

import aggdraw
import pytest
import shapely as sh
from PIL import Image

from csmodernmap.cmm import Polygon, Vec2
from csmodernmap.preview_road_order import build_road_order, _centerline_surface, _split_surface
from csmodernmap.surface_geometry import polygon_rings, surface
from csmodernmap.zone_geometry import functional_zone_geometries
from road_fixtures import scene_from_lines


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


@pytest.mark.parametrize("gap, overlap", [(5.85, True), (6.1, False)])
def test_oblique_round_caps_determine_depth_order(gap, overlap):
    x, z = gap*cos(radians(22.5)), gap*sin(radians(22.5))
    scene = scene_from_lines([[(-80, 0, 0), (0, 0, 0)], [(x, 10, z), (x+80, 10, z)]],
                             surfaces=False, width=6)
    result = build_road_order(scene)
    assert (result.pieces[1][0].rank < result.pieces[2][0].rank) == overlap


@pytest.mark.parametrize("width", [2, 6, 24, 96])
def test_round_joins_bound_physical_arc_error(width):
    road, = scene_from_lines([[(0, 0, 0), (100, 0, 0), (100, 0, 100)]],
                             width=width, surfaces=False).roads
    reference = sh.LineString([(0, 0), (100, 0), (100, 100)]).buffer(width/2, quad_segs=512)
    assert _centerline_surface(road).hausdorff_distance(reference) <= .01


def test_local_cut_keeps_hole():
    road, = scene_from_lines([[(0, 0, 0), (100, 0, 0)]]).roads
    footprint = sh.box(0, -8, 100, 8).difference(sh.box(20, 2, 40, 4))
    a, b = _split_surface(footprint, road, 0, 30, {})
    assert a.union(b).equals(footprint)
    assert a.intersection(b).area == 0


def test_round_join_has_no_miter_spike_and_cut_has_no_cap():
    from csmodernmap.layers.road_layer import RoadLayer

    image = Image.new("RGB", (120, 90), "white")
    draw = aggdraw.Draw(image)
    RoadLayer()._stroke(draw, [(20, 20), (90, 40), (20, 60)], "black", 16, True, False)
    draw.flush()
    assert image.getpixel((14, 20)) == (0, 0, 0)  # real start
    assert image.getpixel((14, 60)) == (255, 255, 255)  # artificial cut
    assert image.getpixel((96, 40)) == (0, 0, 0)  # rounded bend
    assert image.getpixel((102, 40)) == (255, 255, 255)


def test_dash_phase_survives_bend():
    from csmodernmap.layers.road_layer import RoadLayer

    image = Image.new("RGB", (32, 36), "white")
    draw = aggdraw.Draw(image)
    layer = RoadLayer()
    layer._aa_k = 1
    # 12 units before the turn leave 8 of the first dash, then a gap and the next dash.
    layer._draw_fast_dashed(draw, [(4, 4), (16, 4), (16, 32)], "black", 3, (20, 12))
    draw.flush()
    assert image.getpixel((16, 8)) == image.getpixel((16, 28)) == (0, 0, 0)
    assert image.getpixel((16, 18)) == (255, 255, 255)
