"""Differential checks for the footprint sweep, including the old anchor-cell gate."""
import importlib
import random
from types import SimpleNamespace

import pytest
from csmodernmap.cmm import Building, POI, ObjectRef, Vec3
from csmodernmap.services.poi.block_geometry import BlockGeometry

merge = importlib.import_module("csmodernmap.services.poi.merge")


def fixture(rows):
    items, buildings = [], []
    for i, (x, z, width, length, offset) in enumerate(rows):
        items.append(POI(id=i, kind="building", source=ObjectRef("building", i), anchor=Vec3(x+offset, 0, z),
                         priority=i % 3, serving_line_ids=[i], derived_from=[str(i)]))
        if width is not None:
            points = [(x, z), (x+width, z), (x+width, z+length), (x, z+length)]
            buildings.append(Building.from_dict(dict(id=i, footprint=points)))
    return items, BlockGeometry(SimpleNamespace(buildings=buildings), items)


@pytest.mark.parametrize("gap", [0, 0.001, 5, 48])
@pytest.mark.parametrize("size", [15, 16, 17, 90, 300])
def test_same_components_and_representatives(monkeypatch, gap, size):
    rng = random.Random(size)
    rows = [(rng.randint(-500, 500), rng.randint(-400, 400),
             rng.choice([0, 1, 15, None]), rng.randint(1, 25), 0) for _ in range(size)]
    rows[0] = (-500, 0, 1000, 1, 0)
    rows[1] = (0, 0, 12, 3, 100000)
    rows[2] = (12 + gap, 0, 8, 8, 0)
    items, geometry = fixture(rows)

    def cluster():
        return [v.to_dict() for v in merge._union_cluster(
            items, gap, "ordinary", on_member=True, geometry=geometry)]

    with monkeypatch.context() as m:
        m.setattr(merge, "_SWEEP_MIN", size+1)
        expected = cluster()
    assert cluster() == expected


def test_sparse_candidate_pruning():
    items, geometry = fixture([(i*20, 0, 10, 10, 0) for i in range(500)])
    # The global cell may contain all buildings because of an unrelated large footprint.
    assert list(merge._footprint_pairs(items, geometry, 9.999, 20000)) == []
    assert list(merge._footprint_pairs(items, geometry, 10, 20000)) == [(i, i-1) for i in range(1, 500)]
