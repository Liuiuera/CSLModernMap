"""分岔只改变绘图路径，不能增加站点或改变各条线路的站序。"""
from types import SimpleNamespace

import pytest

from csmodernmap.rmp_generation import RmpCancelled
from csmodernmap.rmp_river import apply_river_layout


def branch_layout(reverse_segments, check=lambda: None):
    stations = [
        dict(id=name, x=x, y=y, name=name, transfer=name == "A")
        for name, x, y in (("A", 0, 0), ("B", 120, 120), ("C", 120, -120))
    ]
    model = SimpleNamespace(
        stations=[SimpleNamespace(id=s["id"], position=SimpleNamespace(x=s["x"], z=s["y"]),
                                  member_stop_ids=()) for s in stations],
        lines=[SimpleNamespace(id=k, name=str(k), user_color=None) for k in (1, 2)],
        physical_legs={
            1: [SimpleNamespace(stations=("A", "B"), segment_ids=(10, 11, 12))],
            2: [SimpleNamespace(stations=("C", "A"), segment_ids=reverse_segments)],
        },
    )
    layout = SimpleNamespace(source_chains={1: [("A", "B")], 2: [("C", "A")]},
                             spacing_m=1, to_px=lambda x, y: (x, y))
    return apply_river_layout(None, model, layout, None, stations, [], display_water=False, check=check)


def test_reverse_shared_track_keeps_both_station_sequences():
    stations, lines, water, _, extra = branch_layout((13, 11, 10))
    assert water is None
    branch, = [s["id"] for s in stations if s.get("virtual")]
    assert extra["corridors"][branch]["segments"] == [10, 11]
    assert {line["source_line_id"]: line["chains"] for line in lines} == {
        1: [["A", branch, "B"]], 2: [["C", branch, "A"]],
    }


@pytest.mark.parametrize("segments", [(), (13, 14, 10), (11, 13, 10)])
def test_missing_single_or_discontinuous_tracks_do_not_create_a_branch(segments):
    stations, lines, _, _, extra = branch_layout(segments)
    assert not extra["corridors"] and len(stations) == 3
    assert [line["chains"] for line in lines] == [[["A", "B"]], [["C", "A"]]]


def test_cancellation_is_not_a_layout_fallback():
    def cancel():
        raise RmpCancelled()

    with pytest.raises(RmpCancelled):
        branch_layout((13, 11, 10), check=cancel)
