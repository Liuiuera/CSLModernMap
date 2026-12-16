"""High-resolution water sample equivalence."""
import numpy as np
from PIL import Image
import pytest

from csmodernmap.layers import water_layer as water


def square(a, b):
    return [[a, a], [b, a], [b, b], [a, b]]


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
