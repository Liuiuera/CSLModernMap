"""PNG world-distance selection contracts independent from render size."""
from dataclasses import replace

import pytest

from PIL import Image, ImageDraw

from csmodernmap.layers.base import RenderContext
from csmodernmap.layers.poi_density import filter_pois_by_distance
from csmodernmap.layers.poi_icon_layer import (
    BuildingPOILayer, POIIconLayer, POIItem, _Occupancy,
)
from csmodernmap.data import Building, MapData
from csmodernmap.style import Style


def _item(poi_id, kind, x, *, group="ordinary", name="", source="empty",
          group_id="", parent="", priority=20):
    return POIItem(
        px=float(x), py=0.0, icon_id=kind, label=name, category=kind,
        priority=priority, source="transport" if group == "transit" else "building",
        name_source=source, poi_id=poi_id, poi_group=group, kind=kind,
        world_x=float(x), world_z=0.0,
        strong_name=(name if source in {"custom", "station", "neighbor"} else ""),
        group_id=group_id, parent_poi_id=parent,
    )


def _profile(*, master=True, transit_distance=10, facility_distance=10,
             ordinary_distance=10, enabled=True):
    return {
        "target": "normal_png",
        "merge_enabled": master,
        "allow_different_station_names": False,
        "groups": {
            group: {
                "merge_enabled": True,
                "distance_m": distance,
                "distance_filter_enabled": enabled,
            }
            for group, distance in (
                ("transit", transit_distance),
                ("facility", facility_distance),
                ("ordinary", ordinary_distance),
            )
        },
    }


def _ids(items):
    return {item.poi_id for item in items}


def test_ordinary_groups_are_same_kind_and_protect_distinct_valid_names():
    items = [
        _item("hospital", "hospital", 0, name="Hospital A", source="custom"),
        _item("school-a", "school", 1, name="School A", source="custom"),
        _item("school-a-near", "school", 2, name="School A", source="custom"),
        _item("school-b", "school", 3, name="School B", source="custom"),
        _item("school-a-far", "school", 20, name="School A", source="custom"),
    ]

    selected = filter_pois_by_distance(items, _profile())

    assert _ids(selected) == {"hospital", "school-a", "school-b", "school-a-far"}


def test_unnamed_transit_candidate_does_not_bridge_two_named_clusters():
    items = [
        _item("station-a", "metro", 0, group="transit",
              name="Station A", source="station"),
        _item("unnamed", "metro", 5, group="transit"),
        _item("station-b", "metro", 8, group="transit",
              name="Station B", source="station"),
    ]

    assert _ids(filter_pois_by_distance(items, _profile())) == {
        "station-a", "station-b",
    }


def test_master_merge_off_does_not_disable_enabled_png_distance_filter():
    items = [_item("a", "school", 0), _item("b", "school", 2)]
    selected = filter_pois_by_distance(items, _profile(master=False))
    assert _ids(selected) == {"a"}


def test_facility_distance_selects_a_display_representative_without_mutating_identity():
    items = [
        _item("facility-a", "airport", 0, group="facility",
              group_id="facility:zone:1"),
        _item("facility-b", "airport", 1, group="facility",
              group_id="facility:zone:2"),
    ]
    identities_before = {item.group_id for item in items}

    selected = filter_pois_by_distance(items, _profile())

    assert len(selected) == 1
    assert {item.group_id for item in items} == identities_before
    assert {item.group_id for item in items} == {
        "facility:zone:1", "facility:zone:2",
    }


def test_points_at_exactly_the_distance_threshold_are_both_retained():
    items = [_item("a", "school", 0), _item("b", "school", 10)]
    assert _ids(filter_pois_by_distance(items, _profile())) == {"a", "b"}


def test_png_distance_ids_are_independent_of_2k_8k_and_aa_pixel_scale():
    logical = [
        _item("same-a", "school", 0, name="School A", source="custom"),
        _item("same-b", "school", 4, name="School A", source="custom"),
        _item("other-name", "school", 5, name="School B", source="custom"),
        _item("hospital", "hospital", 1, name="Hospital", source="custom"),
    ]
    profile = _profile()
    expected = None
    # 2048, 8192, and an antialiased 4096 render all supply the same
    # world-coordinate anchors to the PNG display-distance stage.
    for output_scale, antialias_scale in ((0.5, 1.0), (2.0, 1.0), (1.0, 2.0)):
        pixel_scale = output_scale * antialias_scale
        pixels = [replace(item, px=item.world_x * pixel_scale,
                          py=item.world_z * pixel_scale)
                  for item in logical]
        selected = _ids(filter_pois_by_distance(pixels, profile))
        expected = selected if expected is None else expected
        assert selected == expected
    assert expected == {"same-a", "other-name", "hospital"}


@pytest.mark.parametrize("target", ["normal_png", "transit_png"])
@pytest.mark.parametrize("output_scale,aa,tile_offset", [
    (0.5, 1, 0), (1, 1, 0), (2, 1, 0), (4, 1, 0), (1, 2, 0), (2, 2, 256),
])
def test_png_pixel_grid_thins_distinct_names_without_changing_distance_identity(
        target, output_scale, aa, tile_offset):
    from csmodernmap.poi_profiles import default_poi_profile
    profile = {**default_poi_profile(target), "target": target, "view": target.removesuffix("_png"),
               "density_tier": "extremely_sparse", "distance_filters": _profile()["groups"]}
    logical = [_item(f"place-{i}", "residential", 10 + i * 5,
                     name=f"Home {i}", source="custom") for i in range(12)]
    assert _ids(filter_pois_by_distance(logical, profile)) == _ids(logical)
    scale = output_scale * aa
    items = [replace(p, px=p.px * scale - tile_offset) for p in logical]
    image = Image.new("RGBA", (256, 128))
    cfg = {"active_profile": profile}
    layer = POIIconLayer(sublayer="building")
    layer.ctx = RenderContext(
        image, ImageDraw.Draw(image),
        lambda x, z: (x * scale - tile_offset, z * scale),
        Style({"poi_icons": cfg}), zoom=scale, final_zoom=output_scale,
        canvas_width=int(4096 * scale), canvas_height=int(4096 * scale))
    assert _ids(layer._visual_cluster(items, cfg)) == {"place-0"}
    assert len(logical) == 12


def test_worker_preserves_theme_grid_without_importing_preview_density():
    from csmodernmap.gui_render_worker import _apply_poi_display_settings
    cfg = {"active_profile": _profile(),
           "grid_size": {"fixed":100, "scaled":20}, "max_per_cell": 2}
    _apply_poi_display_settings(cfg, {"poi_density": "dense"})
    assert cfg["grid_size"] == {"fixed":100, "scaled":20}
    assert cfg["max_per_cell"] == 2


class _RecordingOccupancy(_Occupancy):
    def __init__(self):
        super().__init__()
        self.boxes = []

    def add(self, box, object_id=None):
        self.boxes.append(tuple(box))
        super().add(box, object_id)


class _StubIcons:
    def load_sprite(self, path):
        return None

    def render_icon(self, _icon_id, sprite_image=None):
        image = Image.new("RGBA", (20, 16), (0, 0, 0, 0))
        ImageDraw.Draw(image).rounded_rectangle(
            (1, 1, 18, 14), radius=3, fill=(40, 100, 180, 255))
        return image

    def crop_icon(self, _icon_id, sprite_image=None):
        return self.render_icon(_icon_id, sprite_image)

    def get_icon(self, _icon_id):
        return {}

    def icon_status(self, _icon_id):
        return "visible"

    def is_hidden(self, _icon_id):
        return False


def test_text_only_png_paints_the_name_without_reserving_an_icon(monkeypatch):
    from csmodernmap.gui_render_worker import _attach_poi_runtime_state, _apply_poi_display_settings

    image = Image.new("RGBA", (256, 128))
    style = Style({"poi_icons": {"icon_size": 16, "name_size": 13,
                                "name_stroke_width": 1, "name_color": "#111111"}})
    _apply_poi_display_settings(style.data["poi_icons"], {"poi_text_only": True})
    _attach_poi_runtime_state(style, {
        "poi_profile": {"target": "normal_png", "view": "normal", "density_enabled": False},
        "poi_visibility_snapshot": {"icons": {"facility": True}, "names": {"facility": True}}})
    ctx = RenderContext(image, ImageDraw.Draw(image), lambda x, z: (x, z), style,
                        zoom=1.0, final_zoom=1.0)
    layer = BuildingPOILayer(icon_map=_StubIcons())
    poi = replace(_item("school", "school", 60, name="School", source="custom"), py=64, group_id="school")
    monkeypatch.setattr(layer, "_collect_pois", lambda *_: [poi])
    layer.render(ctx, MapData())
    assert "school" in ctx.shared["painted_poi_name_groups"]
    assert image.crop((52, 56, 63, 72)).getbbox() is None
    assert image.getbbox() is not None


def _render_static_layout(scale, final_zoom=None, *, bg_circle=False,
                          station_avoid=False):
    image = Image.new("RGBA", (int(512 * scale), int(256 * scale)), (255, 255, 255, 255))
    cfg = {
        "visibility_snapshot": {
            "icons": {"transit": True, "facility": True, "ordinary": True},
            "names": {"transit": True, "facility": True, "ordinary": True},
        },
        "show_name": False,
        "text_enabled": False,
        "name_filters": {"player": False, "important": False},
        "building": {"enabled": False, "show_name": False},
        "icon_size": 16,
        "name_size": 13,
        "name_color": "#111111",
        "name_offset": 3,
        "name_stroke": "#FFFFFF",
        "name_stroke_width": 1,
    }
    ctx = RenderContext(
        image=image,
        draw=ImageDraw.Draw(image),
        transform=lambda x, z: (x * scale, z * scale),
        style=Style({"poi_icons": cfg, "transports": {
            "station": {"size": 5}}}),
        zoom=scale,
        final_zoom=(scale if final_zoom is None else final_zoom),
        canvas_width=4096,
        canvas_height=2048,
    )
    layer = POIIconLayer(icon_map=_StubIcons(), sublayer="building")
    layer.ctx = ctx
    layer._poi_cfg = cfg
    layer._active_profile = {"target": "normal_png"}
    layer._static_png_profile = True
    layer._raster_scale = scale / ctx.final_zoom
    layer._collision_scale = layer._raster_scale
    layer._overlap_avoidance = True
    layer.render_scale = scale
    layer._logical_icon_size = 16.0
    layer._logical_bg_circle_size = 30.0 if bg_circle else 0.0
    layer._sprite_img = None
    layer._icon_cache = {}
    layer._icon_sources = {}
    layer._color_cache = {}
    layer._font_cache = {}
    font_sizes = []
    get_font = layer._get_font
    layer._get_font = lambda size, text="", **kw: (
        font_sizes.append(float(size)), get_font(size, text, **kw))[1]
    layer._occupancy = _RecordingOccupancy()
    layer._icon_occupancy = _RecordingOccupancy()
    layer._defer_names = False
    layer._pending_names = []
    for poi_id, x in (("first", 100), ("overlapping", 108), ("distant", 260)):
        poi = POIItem(
            px=x * scale, py=100 * scale, icon_id="stub",
            label=f"Place {poi_id}", category="school", priority=20,
            source="transport" if station_avoid else "building",
            name_source="custom", draw_name=True,
            poi_id=poi_id, poi_group="ordinary", kind="school",
            group_id=poi_id,
            station_box=((x - 5) * scale, 95 * scale, (x + 5) * scale, 105 * scale)
                        if station_avoid else None,
        )
        layer._draw_icon(
            poi, max(1, round(16 * layer._raster_scale)), bg_circle,
            max(1, round(30 * layer._raster_scale)) if bg_circle else 0)
    return (
        tuple(layer._icon_occupancy.boxes),
        tuple(layer._occupancy.boxes),
        frozenset(ctx.shared.get("painted_poi_name_groups", ())),
        tuple(font_sizes),
    )


@pytest.mark.parametrize("final_zoom", [0.5, 1.0, 2.0, 4.0])
@pytest.mark.parametrize("bg_circle", [False, True])
def test_final_pixel_icon_and_name_layout_is_independent_of_aa(final_zoom, bg_circle):
    baseline = _render_static_layout(final_zoom, bg_circle=bg_circle)
    aa = _render_static_layout(2 * final_zoom, final_zoom=final_zoom, bg_circle=bg_circle)
    assert baseline[:3] == aa[:3]
    assert "first" in baseline[2] and "distant" in baseline[2]
    assert baseline[3][0] == 13


def test_default_station_avoidance_tracks_the_drawn_station_radius():
    baseline = _render_static_layout(1.0, bg_circle=True, station_avoid=True)
    aa = _render_static_layout(2.0, final_zoom=1.0, bg_circle=True, station_avoid=True)
    assert aa[0] == baseline[0]
    assert baseline[0][0][0] > 105


@pytest.mark.parametrize("target", ["normal_png", "transit_png"])
@pytest.mark.parametrize("zoom", [1, 2, 4])
@pytest.mark.parametrize("aa", [1, 2])
def test_production_png_uses_resolved_pixel_sizes_and_applies_aa_last(target, zoom, aa):
    cfg = {"active_profile": {"target": target, "overlap_avoidance": False, "density_enabled": False},
           "icon_size": 24, "bg_circle_size": 30, "name_size": 13,
           "name_stroke_width": 1, "name_color": "#111111"}
    image = Image.new("RGBA", (512, 512), "white")
    ctx = RenderContext(image, ImageDraw.Draw(image), lambda x,z: (x,z),
                        Style({"poi_icons": cfg}), zoom=zoom * aa, final_zoom=zoom)
    layer = POIIconLayer(icon_map=_StubIcons(), sublayer="building", transit_only=target == "transit_png")
    poi = _item("first", "school", 100, name="Place", source="custom")
    poi.draw_name = True
    layer._collect_pois = lambda *args: [poi]
    layer._load_sprite = lambda *args: None
    sizes = []
    layer._draw_icon = lambda poi, size, circle, circle_size: sizes.append((size, circle_size))
    layer.render(ctx, MapData())
    assert sizes == [(24 * aa, 30 * aa)]
    fonts = []
    layer._get_font = lambda size, text="", **kw: (fonts.append(size), ImageDraw.Draw(image).getfont())[1]
    layer._draw_icon_name(poi, sizes[0][0], 100, 100, sizes[0][0], sizes[0][0])
    assert fonts == [13, 13 * aa]


def test_visibility_snapshot_replaces_legacy_gates_but_keeps_shared_hidden_kinds():
    from cmm_test_factory import document_from_mapdata

    data = document_from_mapdata(MapData(buildings=[Building(
        1, icls="CommercialBuildingAI", custom_name="Shop A")]))
    data.buildings[0].category_id = "ZONEDBUILDING_TITLE[CommercialLow]"
    profile = {
        "target": "normal_png",
        "merge_enabled": True,
        "groups": {
            "transit": {"merge_enabled": True, "distance_m": 150.0,
                        "distance_filter_enabled": True},
            "facility": {"merge_enabled": True, "distance_m": 150.0,
                          "distance_filter_enabled": True},
            "ordinary": {"merge_enabled": True, "distance_m": 150.0,
                          "distance_filter_enabled": True},
        },
    }
    snapshot = {
        "icons": {"transit": True, "facility": True, "ordinary": True},
        "names": {"transit": True, "facility": True, "ordinary": True},
    }
    cfg = {
        "active_profile": profile,
        "visibility_snapshot": snapshot,
        "enabled": False,
        "building": {"enabled": False, "show_name": False},
        "transit": {"enabled": False, "show_name": False},
        "show_name": False,
        "text_enabled": False,
        "name_filters": {"player": False, "important": False},
        "min_priority": 999,
        "categories": ["missing"],
    }
    image = Image.new("RGBA", (16, 16), (255, 255, 255, 255))
    ctx = RenderContext(image, ImageDraw.Draw(image), lambda x, z: (x, z),
                        Style({"poi_icons": cfg}), final_zoom=1.0)
    layer = BuildingPOILayer()
    layer.ctx = ctx

    shown = layer._service_poi_items(data, cfg, 999, {"missing"})
    assert len(shown) == 1
    assert shown[0].label == "Shop A"

    cfg["hidden_categories"] = ["cs1::ZONEDBUILDING_TITLE[CommercialLow]"]
    assert not layer._service_poi_items(data, cfg, 0, set())

    cfg["hidden_categories"] = []
    cfg["visibility_snapshot"] = {
        **snapshot,
        "names": {**snapshot["names"], "ordinary": False},
    }
    hidden_name = layer._service_poi_items(data, cfg, 0, set())
    assert len(hidden_name) == 1
    assert hidden_name[0].label == ""
