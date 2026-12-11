"""轨道物理载体骨架引擎的单元测试与集成校验。"""
from pathlib import Path
import pytest

from csmodernmap._paths import resource_dir
from csmodernmap.carrier import build_rail_layout, supports_rail_layout
from csmodernmap.cmm import DocumentSession, load_document
from csmodernmap.rmp_generation import generate_rmp
from csmodernmap.style import load_metro_style
from csmodernmap.transit_context import build_transit_context


def _basan_document():
    return load_document(Path(__file__).parent / "fixtures/basan_rings.mmap")


def _metro_cfg():
    return load_metro_style(str(resource_dir("styles"))).data["transports"]


def test_supports_rail_layout_filters_by_line_type():
    doc = _basan_document()
    session = DocumentSession(doc)
    cfg = _metro_cfg()
    _, metro_lines, _ = build_transit_context(session._legacy_view(), cfg, ["Metro"], facilities=False)
    assert supports_rail_layout(metro_lines) is True
    assert supports_rail_layout([]) is False

    class _BusLine:
        type = "Bus"

    assert supports_rail_layout([*metro_lines, _BusLine()]) is False


@pytest.mark.parametrize("bend_mode", ["standard", "aggressive"])
def test_build_rail_layout_generates_corridors_and_respects_bend_mode(bend_mode):
    doc = _basan_document()
    session = DocumentSession(doc)
    cfg = _metro_cfg()
    model, lines, _ = build_transit_context(session._legacy_view(), cfg, ["Metro"], facilities=False)

    layout, corridors = build_rail_layout(
        doc,
        model,
        lines,
        canvas=(2048, 2048),
        spacing=281,
        bend_mode=bend_mode,
        show_unused_tracks=False,
    )
    assert layout.node_grid
    assert layout.routes
    assert corridors
    assert all(row["points"] and row["turns"] is not None for row in corridors)


def test_build_rail_layout_validates_options():
    doc = _basan_document()
    session = DocumentSession(doc)
    cfg = _metro_cfg()
    model, lines, _ = build_transit_context(session._legacy_view(), cfg, ["Metro"], facilities=False)

    with pytest.raises(ValueError, match="bend mode"):
        build_rail_layout(doc, model, lines, canvas=(1024, 1024), bend_mode="unknown")
    with pytest.raises(ValueError, match="spacing"):
        build_rail_layout(doc, model, lines, canvas=(1024, 1024), spacing=0)


def test_generate_rmp_uses_carrier_rail_engine_with_bend_mode():
    result = generate_rmp(
        _basan_document(),
        {"types": ["Metro"], "schematic_options": {"bend_mode": "aggressive"}},
    )
    assert result["stations"]
    assert result["lines"]
    assert result["corridors"]
    assert result["diagnostics"]["corridor_layout"] == "shared"
