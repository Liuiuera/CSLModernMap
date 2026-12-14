"""Active POI profile authority and semantic group ownership regressions."""

from csmodernmap.cmm import ObjectRef, POI, SemanticLevel, Vec3
from csmodernmap.services.poi.model import POIJobParams
from csmodernmap.services.poi.ownership import poi_group_for
from csmodernmap.services.poi.merge import MergeProfile, merge


def _poi(kind, *, source="building", source_id=1,
         semantic=SemanticLevel.BUILDING, group_id="", parent_poi_id=""):
    return POI(
        id=f"{source}:{kind}:{group_id or parent_poi_id or '1'}:{source_id}",
        kind=kind, source=ObjectRef(source, source_id),
        anchor=Vec3(0, 0, 0), semantic_level=semantic,
        group_id=group_id, parent_poi_id=parent_poi_id,
    )


def test_profile_controls_facility_presentation_over_legacy_theme_values():
    params = POIJobParams.from_style({
        "poi_icons": {
            "active_profile": {
                "target": "preview",
                "merge_enabled": True,
                "groups": {},
                "children_min_zoom": 1.75,
            },
            "facility_hierarchy": {
                "enabled": False,
                "children_enabled": True,
                "child_min_zoom": 0.5,
                "area_labels_enabled": True,
            },
        }
    })

    # Identity hierarchy remains active, while presentation fields come only
    # from the job-local profile.
    assert params.facility_hierarchy_enabled is True
    assert params.children_min_zoom == 1.75


def test_legacy_hierarchy_still_applies_without_an_active_profile():
    params = POIJobParams.from_style({
        "poi_icons": {"facility_hierarchy": {
            "enabled": False,
            "children_enabled": False,
            "child_min_zoom": 0.5,
            "area_labels_enabled": False,
        }}
    })
    assert params.facility_hierarchy_enabled is False
    assert params.children_min_zoom == 0.5


def test_child_zoom_migration_preserves_priority_and_input():
    from copy import deepcopy

    cfg = {
        "facility_child_min_zoom": 0.25,
        "facility_hierarchy": {
            "child_min_zoom": 0.5,
            "children_min_zoom": 0.75,
        },
    }
    original = deepcopy(cfg)
    assert POIJobParams.from_style({"poi_icons": cfg}).children_min_zoom == 0.75
    assert cfg == original
    del cfg["facility_hierarchy"]["children_min_zoom"]
    assert POIJobParams.from_style({"poi_icons": cfg}).children_min_zoom == 0.5
    del cfg["facility_hierarchy"]["child_min_zoom"]
    assert POIJobParams.from_style({"poi_icons": cfg}).children_min_zoom == 0.25


def test_legacy_parent_child_zoom_matches_canonical_visibility():
    from dataclasses import replace
    from csmodernmap.services.poi import PoiCatalog
    from csmodernmap.services.poi.visibility import visible_pois

    parent = replace(_poi("airport", semantic=SemanticLevel.FACILITY), id="facility:airport")
    child = _poi("hospital", source_id=2, parent_poi_id=parent.id)
    catalog = PoiCatalog(pois=(parent, child))
    legacy = {"facility_hierarchy": {"overrides": {parent.id: {"child_min_zoom": 1.8}}}}
    canonical = {"facility_hierarchy": {"overrides": {parent.id: {"children_min_zoom": 1.8}}}}
    before = visible_pois(catalog, legacy)
    after = visible_pois(catalog, canonical)
    assert [(poi.id, poi.min_zoom) for poi in before] == [(poi.id, poi.min_zoom) for poi in after]
    assert next(poi.min_zoom for poi in after if poi.id == child.id) == 1.8


def test_grouping_uses_actual_stops_and_facility_identity_not_transport_icons():
    assert poi_group_for(_poi("bus", source="stop")) == "transit"
    assert poi_group_for(_poi("bus", source="custom")) == "ordinary"
    assert poi_group_for(_poi("ship", source="building")) == "ordinary"
    assert poi_group_for(_poi("hospital")) == "ordinary"
    assert poi_group_for(_poi("airport", source="custom")) == "ordinary"

    assert poi_group_for(_poi("hospital", semantic=SemanticLevel.FACILITY)) == "facility"
    assert poi_group_for(_poi("hospital", group_id="facility:zone:7")) == "facility"
    assert poi_group_for(_poi("hospital", parent_poi_id="facility:zone:7")) == "facility"
    assert poi_group_for(_poi("airport", source="building")) == "facility"


def test_concourse_building_keeps_native_mapping_inside_and_outside_airport():
    from csmodernmap.cmm import DocumentSession, MapDocument

    name = "Concourse Node Building"
    native_id = f"BUILDING_TITLE[{name}]"
    document = MapDocument.from_dict({
        "metadata": {"origin": {"game": "cs1"}},
        "districts": [{
            "id": 7, "kind": "PARK_ZONE", "zone_kind": "AIRPORT", "source_raw": "Airport",
            "position": [4, 4], "grid_cell": 8, "grid_points": [[4, 4]],
        }],
        "buildings": [{
            "id": ident, "icls": "Electricity Facility", "category_id": native_id,
            "display_name": {"text": name, "source": "game"},
            "footprint": [[x, 3], [x + 1, 3], [x + 1, 4], [x, 4]],
        } for ident, x in enumerate((4, 804), 1)],
    })
    session = DocumentSession(document)
    assert session.facility_catalog().building_zone_kind == {1: "airport"}
    buildings = {poi.source.id: (poi.area_id, poi.icon_key)
                 for poi in session.poi_catalog().pois if poi.source.kind == "building"}
    assert buildings == {1: (7, f"cs1::{native_id}"), 2: (None, f"cs1::{native_id}")}


def test_facility_identity_is_not_removed_when_proximity_merge_is_disabled():
    facilities = [
        _poi("hospital", semantic=SemanticLevel.FACILITY),
        POI(
            id="hospital:nearby", kind="hospital",
            source=ObjectRef("building", 2), anchor=Vec3(1, 0, 0),
            semantic_level=SemanticLevel.FACILITY,
        ),
    ]
    disabled = merge(facilities, MergeProfile(merge_enabled=False))
    enabled = merge(facilities, MergeProfile())

    assert len(disabled) == len(enabled) == 2
    assert [poi_group_for(item) for item in disabled] == ["facility", "facility"]


def test_facility_merge_changes_representatives_only_within_identity():
    first = _poi("airport", source="park", source_id=1,
                 semantic=SemanticLevel.FACILITY, group_id="facility:zone:7")
    duplicate_parent = _poi(
        "airport", source="park", source_id=2,
        semantic=SemanticLevel.FACILITY, group_id="facility:zone:7")
    child = _poi("hospital", source="building", source_id=3,
                 parent_poi_id="facility:zone:7")
    independent = _poi("airport", source="park", source_id=4,
                       semantic=SemanticLevel.FACILITY,
                       group_id="facility:zone:8")
    candidates = [first, duplicate_parent, child, independent]

    enabled = merge(candidates, MergeProfile(groups={
        "facility": {"merge_enabled": True},
    }))
    disabled = merge(candidates, MergeProfile(groups={
        "facility": {"merge_enabled": False},
    }))

    assert len(enabled) == 3
    assert len(disabled) == 4
    assert all(poi_group_for(item) == "facility" for item in enabled + disabled)


def test_transport_icon_switch_is_independent_of_merge_identity():
    from csmodernmap.services.poi.ownership import poi_visibility_group_for, sublayer_for
    for kind in ("metro", "train", "bus", "tram", "airport", "ship", "cargo_harbor"):
        for source in ("building", "stop", "park", "custom"):
            candidate = _poi(kind, source=source, semantic=SemanticLevel.FACILITY)
            assert poi_visibility_group_for(candidate) == "transit"
            assert sublayer_for(candidate) == "transit"
            assert poi_group_for(candidate) == ("transit" if source == "stop" else "facility")
    assert poi_visibility_group_for(_poi("hospital", semantic=SemanticLevel.FACILITY)) == "facility"
    assert poi_visibility_group_for(_poi("residential")) == "ordinary"


def test_preview_visibility_dependencies_preserve_explicit_parent_controls():
    from dataclasses import replace
    from itertools import product
    from csmodernmap.services.poi import PoiCatalog
    from csmodernmap.services.poi.visibility import icon_visibility_dependencies, visible_pois
    parent = replace(_poi("airport", semantic=SemanticLevel.FACILITY), id="facility:airport")
    child = _poi("hospital", source_id=2, parent_poi_id=parent.id)
    independent = _poi("hospital", source_id=3, semantic=SemanticLevel.FACILITY)
    catalog = PoiCatalog(pois=(parent, child, independent))
    dependencies = icon_visibility_dependencies(catalog)
    for transit, facility in product((False, True), repeat=2):
        snapshot = {"icons": {"transit": transit, "facility": facility, "ordinary": True}}
        predicted = {poi.id for poi in catalog.pois
                     if all(snapshot["icons"][group] for group in dependencies[poi.id])}
        actual = {poi.id for poi in visible_pois(catalog, {}, visibility_snapshot=snapshot)}
        assert predicted == actual
