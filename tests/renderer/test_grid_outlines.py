"""CS1 grid outlines, compound fills and high-resolution water sample equivalence."""
import json
from zipfile import ZipFile

import numpy as np
from PIL import Image
import pytest
from shapely.geometry import Point, shape

from csmodernmap.cmm import MapDocument, load_document
from csmodernmap.cmm.archive import write_archive
from csmodernmap.cmm.surface_model import WorldTransform
from csmodernmap.layers import water_layer as water
from csmodernmap.layers.base import RenderContext
from csmodernmap.layers.district_layer import DistrictLayer
from csmodernmap.layers.zone_layer import ZoneLayer
from csmodernmap.preview_scene import _area_features
from csmodernmap.services.poi.facility import build_facility_groups
from csmodernmap.services.surface_compiler import _district_field, document_surface_fingerprint
from csmodernmap.zone_geometry import district_grid_mask


def square(a, b):
    return [[a, a], [b, a], [b, b], [a, b]]


def district(park=False):
    return dict(id=-2 if park else 1, kind="PARK_ZONE" if park else "DISTRICT",
                name="area", source_raw="CityPark", grid_cell=10,
                grid_outline=dict(origin=[-240, -240],
                                  rings=[square(4, 44), square(12, 36)[::-1], square(20, 28)]))


def document(park=False, legacy=False):
    area = district(park)
    if legacy:
        del area["grid_outline"]
        area["grid_points"] = [[x, z] for x in range(-195, 200, 10) for z in range(-195, 200, 10)
                               if not 40 < max(abs(x), abs(z)) < 120]
    return MapDocument.from_dict(dict(metadata={"origin": {"game": "cs1"}}, districts=[area]))


@pytest.mark.parametrize("park", [True, False])
@pytest.mark.parametrize("vector", [False, True])
def test_donut_nested_island_preserves_hole_and_preview_fill(park, vector, monkeypatch):
    from csmodernmap import zone_geometry
    doc = document(park)
    legacy = document(park, True)
    style = {key: dict(vector_smoothing=vector, fill_alpha=255, border_width=0)
             for key in ("zone", "district")}

    def render(city):
        image = Image.new("RGB", (512, 512))
        ctx = RenderContext(image, None, lambda x, z: (256-z, 256-x), style,
                            -256, -256, 256, 256)
        (ZoneLayer() if park else DistrictLayer()).render(ctx, city)
        return np.asarray(image)

    if vector:
        monkeypatch.setattr(zone_geometry, "district_grid_mask",
                            lambda *a: pytest.fail("vector path created a grid"))
    img = render(doc)
    assert img[256, 256].any() and not img[336, 256].any() and img[416, 256].any()
    assert not img[500, 256].any()
    data = _area_features(doc, {"style": style})
    poly = shape(data[int(park)][0]["geometry"])
    assert poly.is_valid and len(poly.geoms) == 2
    assert sum(len(p.interiors) for p in poly.geoms) == 1 and poly.contains(Point(0, 0))
    if not vector:
        assert np.array_equal(img, render(legacy))
        assert data == _area_features(legacy, {"style": style})


def test_outline_clipping_facility_ownership_and_surface():
    rings = document(True)
    points = document(True, True)
    bounds = (-8640, -8640, 8640, 8640)
    for view in (bounds, (-75, 0, 140, 140), (300, 110, 400, 500)):
        a, b = [district_grid_mask(d.districts, 10, bounds, view)[0] for d in (rings, points)]
        assert np.array_equal(a, b)
    outline = rings.districts[0].grid_outline
    assert outline.cell_count == len(points.districts[0].grid_points)
    assert outline.centroid(10) == (0, 0)
    tr = WorldTransform(-240, -240, 5, 96, 96)
    values = [_district_field(city, tr)[0] for city in (rings, points)]
    assert np.array_equal(*values)
    assert values[0][48, 48] and not values[0][48, 64]
    lookup = build_facility_groups(rings)._zone_lookup
    assert lookup.containing(0, 0) == {-2}
    assert not lookup.containing(80, 0)
    assert lookup.containing(-150, 0) == {-2}
    before = document_surface_fingerprint(rings)
    rings.districts[0].grid_outline = None
    assert document_surface_fingerprint(rings) != before


def test_legacy_grid_points_in_cmm12(tmp_path):
    city = document(legacy=True)
    city.schema_version = "cmm1.2"
    filename = tmp_path / "points.cmm"
    write_archive(city, filename)
    restored = load_document(filename)
    assert restored.schema_version == "cmm1.2"
    assert restored.districts == city.districts
    assert restored.districts[0].grid_outline is None


def test_outline_archive_roundtrip_and_anonymization(tmp_path):
    city = document()
    filename = tmp_path / "test.cmm"
    write_archive(city, filename)
    with ZipFile(filename) as archive:
        raw = json.loads(archive.read("city.json"))
        assert raw["schema_version"] == "cmm1.2"
        assert "grid_points" not in raw["districts"][0]
    restored = load_document(filename)
    assert restored.districts == city.districts
    assert restored.anonymize(keep_geometry=False).districts[0].grid_outline is None
    assert restored.anonymize().districts[0].grid_outline.origin != (-240, -240)


@pytest.mark.parametrize("ring", [[], [[0, 0], [1, 2], [2, 2], [0, 2]],
                                  [[0, 0], [1, 0], [1, 1], [0, .5]]])
def test_invalid_outline_rejected(ring):
    raw = district()
    raw["grid_outline"]["rings"] = [ring]
    with pytest.raises(ValueError):
        MapDocument.from_dict(dict(districts=[raw]))


@pytest.mark.parametrize("scale", [1, 2, 3, 4])
def test_local_water_preserves_full_contour_vertices_and_offsets(scale):
    depth = np.zeros((195, 261), dtype=np.float32)
    depth[:130, :129] = 1.
    depth[40:85, 55:84] = 0.
    depth[63:66, 63:66] = 2.
    depth[128:, 194:] = 0.2
    depth[55:143, 105:159] = np.random.default_rng(68).random((88, 54)) * .4
    full = np.asarray(Image.fromarray(depth).resize(
        (depth.shape[1]*scale, depth.shape[0]*scale), Image.BILINEAR), dtype=np.float64)
    a = water._extract_filled_contours(full)
    b = water._extract_filled_contours(water._shoreline_grid(depth, scale))
    for old, new in zip(a, b):
        assert len(old) == len(new) > 0
        for x, y in zip(old, new):
            assert np.array_equal(x, y)


def test_island_candidates_reject_disjoint_rings(monkeypatch):
    from csmodernmap import built_area, preview_geojson
    from unittest.mock import Mock
    original = Mock(wraps=built_area._point_in_poly)
    monkeypatch.setattr(built_area, "_point_in_poly", original)
    regions = preview_geojson._ring_geometries([square(i, i+9) for i in range(0, 500, 10)]
                                                + [square(1, 8), square(2, 7)])
    assert len(regions) == 51 and len(regions[0]["coordinates"]) == 2
    assert original.call_count == 2
