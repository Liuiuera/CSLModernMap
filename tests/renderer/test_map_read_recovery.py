"""坏记录只影响自身及必要依赖，恢复结果以信息通知呈现。"""
import gzip
import io
import json
import zipfile
from pathlib import Path

import pytest

from csmodernmap import i18n
from csmodernmap.cmm import Building, MapDocument, load_document
from csmodernmap.cmm.file_format import MapFileError, file_warnings, read_information
from csmodernmap.guir_backend import GuirBackend, _extract_city_info
from csmodernmap.winui_engine import EngineServer, LoopScheduler


def raw_city():
    return MapDocument.from_dict({}).to_dict()


def write_city(tmp_path, raw, format="json"):
    path = tmp_path / ("city.cmm.gz" if format == "gzip" else "city.cmm" if format == "zip" else "city.cmm.json")
    if format == "zip":
        raw["schema_version"] = "cmm1.1"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("city.json", json.dumps(raw))
    else:
        data = json.dumps(raw).encode()
        path.write_bytes(gzip.compress(data) if format == "gzip" else data)
    return path


@pytest.mark.parametrize("game", ["cs2", "cs1"])
def test_helipad_airspace_blacklist_only_matches_cs2_prefabs(tmp_path, game):
    raw = raw_city()
    raw["metadata"]["origin"]["game"] = game
    raw["metadata"]["counters"] = {"buildings": 5}
    raw["buildings"] = [
        {"id": 1, "name": "Hospital01 Helipad", "child_ids": [2, 3, 4, 5]},
        {"id": 2, "parent_id": 1, "name": "Helipad Airspace - Small"},
        {"id": 3, "parent_id": 1, "name": "Helipad Airspace - Medium"},
        {"id": 4, "parent_id": 1, "name": "Helipad Airspace - Large"},
        {"id": 5, "parent_id": 1, "name": "Hospital01 Helipad mesh 0",
         "display_name": {"text": "Helipad Airspace - Small", "source": "custom"}},
    ]
    raw["derived"]["facility_groups"] = [
        {"id": "hospital", "root_building_ids": [1], "member_building_ids": [1, 2, 3, 4, 5]},
    ]
    source = write_city(tmp_path, raw, "zip")
    original = source.read_bytes()
    document = load_document(source)
    expected = [1, 5] if game == "cs2" else [1, 2, 3, 4, 5]
    assert [b.id for b in document.buildings] == expected
    assert document.building(1).child_ids == expected[1:]
    assert document.derived.facility_groups[0].member_building_ids == expected
    assert document.metadata.counters["buildings"] == len(expected)
    assert source.read_bytes() == original


def test_cs2_building_blacklist_removes_confirmed_duplicate_lot_upgrades(tmp_path):
    from csmodernmap.cmm.loader import _CS2_BUILDING_BLACKLIST

    confirmed = [
        "Airport01 Services",
        "BusDepot01 Electric Bus Maintenance",
        "CoalPowerPlant01 Advanced Furnace",
        "CoalPowerPlant01 Exhaust Filter",
        "Crematorium01 Refrigerator Expansion",
        "GasPowerPlant01 Advanced Furnace",
        "GasPowerPlant01 Exhaust Filter",
        "GeothermalPowerPlant01 Binary Cycle Power Station",
        "GroundwaterPumpingStation01 Advanced Filtering System",
        "Hospital01 Trauma Center",
        "Landfill01 Waste Recycling Unit",
        "Pack7-BusDepot01_Ext01",
        "Pack7-TramStation02_Ext01",
        "ParkingHall01 Car Wash",
        "PostSortingFacility01 Automated Sorting",
        "RadioMast01 Bandwidth Increase",
        "ServerFarm01 Fiber Optic Cable",
        "ServerFarm01 Server Upgrade",
        "SewageOutlet01 Chemical Purification",
        "TaxiDepot01 Dispatch Center",
        "TaxiDepot01 Electric Taxis",
        "TechnicalUniversity01 Workshop Upgrade",
        "TrainStation01 Subway Interface",
        "WindTurbine01 Advanced Rotor System",
    ]
    assert set(confirmed).issubset(_CS2_BUILDING_BLACKLIST)
    assert len(set(confirmed)) == 24

    raw = raw_city()
    raw["metadata"]["origin"]["game"] = "cs2"
    raw["metadata"]["counters"] = {"buildings": len(confirmed) + 2}
    raw["buildings"] = [
        {"id": 1, "name": "Hospital01", "child_ids": [*range(2, 27)]},
        *({"id": i + 2, "parent_id": 1, "name": name} for i, name in enumerate(confirmed)),
        {"id": 26, "parent_id": 1, "name": "Hospital01 Trauma Center mesh 0"},
    ]
    raw["derived"]["facility_groups"] = [
        {"id": "facility", "root_building_ids": [1],
         "member_building_ids": [1, *range(2, 27)]},
    ]
    source = write_city(tmp_path, raw, "json")
    original = source.read_bytes()
    document = load_document(source)

    assert [building.id for building in document.buildings] == [1, 26]
    assert document.building(1).child_ids == [26]
    assert document.derived.facility_groups[0].member_building_ids == [1, 26]
    assert document.metadata.counters["buildings"] == 2
    assert source.read_bytes() == original


@pytest.mark.parametrize("format", ["json", "gzip", "zip"])
def test_bad_records_are_skipped_and_valid_neighbors_preserved(tmp_path, format):
    raw = raw_city()
    raw["buildings"] = [None, {"id": 1}, {"id": 2, "category_id": 7}, {"id": 3},
                        {"id": 4, "footprint": [[0]]}, {"id": 5, "footprint": [[0, "bad"]]}]
    raw["metadata"]["counters"] = {"buildings": 6}
    source = write_city(tmp_path, raw, format)
    original = source.read_bytes()
    document = load_document(source)
    assert [item.id for item in document.buildings] == [1, 3]
    assert document.metadata.counters["buildings"] == 2
    skipped = [issue for issue in document.issues if issue.code == "READ_RECORD_SKIPPED"]
    assert len(skipped) == 4
    assert {issue.severity for issue in skipped} == {"info"}
    assert any("buildings[2]" in issue.message and "category_id" in issue.message for issue in skipped)
    assert source.read_bytes() == original
    before = read_information(document)
    document.validate()
    document.validate()
    assert read_information(document) == before
    for language in i18n.AVAILABLE_LANGS:
        i18n.set_lang(language)
        message = read_information(document)[0]
        assert "4" in message and "gui.file." not in message
    i18n.set_lang("zh-CN")
    assert file_warnings(document) == [i18n.tr("gui.file.records_skipped", count=4)]
    # 回存已恢复的副本不会把历史信息重复计算，也不会修改原始文件。
    saved = tmp_path / "recovered.cmm.json"
    saved.write_text(document.to_json(), encoding="utf-8")
    assert read_information(load_document(saved)) == file_warnings(document)


@pytest.mark.parametrize("collection,bad", [
    ("nodes", {"id": 2, "pos": [0]}),
    ("networks", {"id": 2, "lane_summary": 5}),
    ("routes", {"id": 2, "legs": [{}]}),
    ("procedural_objects", {"id": 2, "pos": [float("nan"), 0, 0]}),
])
def test_record_shape_errors_do_not_escape_as_programming_errors(tmp_path, collection, bad):
    raw = raw_city()
    raw[collection] = [bad]
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert not getattr(document, collection)
    assert len([item for item in document.issues if item.code == "READ_RECORD_SKIPPED"]) == 1


def test_cs2_missing_optional_station_details_preserve_visits(tmp_path):
    raw = raw_city()
    raw["metadata"]["origin"]["game"] = "cs2"
    raw["nodes"] = [{"id": 3, "pos": ["bad", 0, 0]}]
    raw["stops"] = [{"id": 10, "network_node_id": 3, "station_group": {}, "position": [1, 2, 3]},
                    {"id": 11, "station_group": {"entity_id": 77, "source": "Legacy"}}]
    raw["transit_lines"] = [{"id": 12}]
    raw["routes"] = [{"id": 13, "line_id": 12, "stop_ids": [10, 11, 10]}]
    doc = load_document(write_city(tmp_path, raw), validate=False)
    assert doc.stop(10).station_group is None and doc.stop(10).network_node_id is None
    assert doc.stop(10).position.x == 1 and doc.stop(11).station_group["entity_id"] == 77
    assert doc.route(13).stop_ids == [10, 11, 10]


def test_skipped_dependencies_are_removed_separately(tmp_path):
    raw = raw_city()
    raw["nodes"] = [{"id": 1}, {"id": 2}, {"id": 3, "pos": ["bad", 0, 0]}]
    raw["networks"] = [{"id": 7, "start_id": 1, "end_id": 2},
                       {"id": 8, "start_id": 3, "end_id": 2},
                       {"id": 9, "start_id": 1, "end_id": 2, "path_segment_ids": [8]}]
    raw["stops"] = [{"id": 10, "network_node_id": 3}, {"id": 11, "network_node_id": 1}]
    raw["transit_lines"] = [{"id": 12}]
    raw["routes"] = [{"id": 13, "line_id": 12, "stop_ids": [10]},
                     {"id": 14, "line_id": 12, "stop_ids": [11]}]
    raw["buildings"] = [{"id": 15, "category_id": 42}, {"id": 16, "parent_id": 15, "child_ids": [15]}]
    raw["derived"]["pois"] = [{"id": 17, "source": {"kind": "building", "id": 15}},
                              {"id": 18, "source": {"kind": "building", "id": 16}}]
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert [item.id for item in document.networks] == [7]
    assert [item.id for item in document.stops] == [11]
    assert [item.id for item in document.routes] == [14]
    assert [item.id for item in document.derived.pois] == [18]
    assert document.buildings[0].parent_id is None
    assert document.buildings[0].child_ids == []
    skipped = [issue for issue in document.issues if issue.code.startswith("READ_")]
    assert sum(issue.code == "READ_RECORD_SKIPPED" for issue in skipped) == 2
    assert sum(issue.code == "READ_DEPENDENCY_SKIPPED" for issue in skipped) == 5
    assert {issue.severity for issue in skipped} == {"info"}


@pytest.mark.parametrize("damage", ["network", "missing_path", "bad_path"])
def test_broken_path_only_clears_the_affected_leg(tmp_path, damage):
    raw = raw_city()
    raw["networks"] = [{"id": 7}, {"id": 8}, {"id": 9}]
    raw["stops"] = [{"id": 1}, {"id": 2}, {"id": 3}]
    raw["transit_lines"] = [{"id": 12}]
    raw["routes"] = [{"id": 13, "line_id": 12, "stop_ids": [1, 2, 3],
                      "path_segment_ids": [7, 8, 9], "legs": [
                          {"from_stop_index": 0, "to_stop_index": 1, "path_segment_ids": [7, 8]},
                          {"from_stop_index": 1, "to_stop_index": 2, "path_segment_ids": [9]}]}]
    leg = raw["routes"][0]["legs"][0]
    if damage == "network":
        raw["networks"][1]["lane_summary"] = 5
    elif damage == "missing_path":
        del leg["path_segment_ids"]
    else:
        leg["path_segment_ids"] = [7, "broken"]
    document = load_document(write_city(tmp_path, raw), validate=False)
    route, = document.routes
    assert route.stop_ids == [1, 2, 3]
    assert route.path_segment_ids == []
    assert [leg.path_segment_ids for leg in route.legs] == [[], [9]]
    expected = ["READ_RECORD_SKIPPED"]
    if damage == "network":
        expected.append("READ_DEPENDENCY_SKIPPED")
    assert [issue.code for issue in document.issues] == expected


def test_derived_records_also_recover_without_discarding_other_collections(tmp_path):
    raw = raw_city()
    raw["derived"].update(pois=[{"id": 1, "source": 3}, {"id": 2}],
                          stations=[{"id": "bad", "facilities": [None]}, {"id": "good"}],
                          labels=[{"id": 3, "ref": None}, {"id": 4}],
                          water_bodies=[{"id": 5, "depth_range": [1]}, {"id": 6}])
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert [item.id for item in document.derived.pois] == [2]
    assert [item.id for item in document.derived.stations] == ["good"]
    assert [item.id for item in document.derived.labels] == [4]
    assert [item.id for item in document.derived.water_bodies] == [6]
    assert len(read_information(document)) == 1


def test_valid_record_with_same_id_prevents_unnecessary_dependency_loss(tmp_path):
    raw = raw_city()
    raw["buildings"] = [{"id": 1, "category_id": 42}, {"id": 1}]
    raw["derived"]["pois"] = [{"id": 2, "source": {"kind": "building", "id": 1}}]
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert len(document.buildings) == len(document.derived.pois) == 1
    assert [issue.code for issue in document.issues] == ["READ_RECORD_SKIPPED"]


def test_string_group_ids_and_child_pois_propagate_dependency_loss(tmp_path):
    raw = raw_city()
    raw["buildings"] = [{"id": 1, "category_id": 42}]
    raw["derived"]["facility_groups"] = [
        {"id": "parent", "member_building_ids": [1]},
        {"id": "child", "parent_group_id": "parent"}]
    raw["derived"]["pois"] = [{"id": 2, "group_id": "child"},
                              {"id": "child-poi", "parent_poi_id": "2"}, {"id": 3}]
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert not document.derived.facility_groups
    assert [item.id for item in document.derived.pois] == [3]
    assert sum(issue.code == "READ_DEPENDENCY_SKIPPED" for issue in document.issues) == 4


def test_unknown_record_fields_are_not_mistaken_for_invalid_known_fields(tmp_path):
    raw = raw_city()
    raw["buildings"] = [{"id": 1, "refs": 5, "position": "future extension"}]
    document = load_document(write_city(tmp_path, raw), validate=False)
    assert [item.id for item in document.buildings] == [1]
    assert not read_information(document)


def test_legacy_road_and_building_aliases(tmp_path):
    path = tmp_path / "city.mmap"
    path.write_text("""<CSLExportXML version="4.1">
      <SegmentTypes><ST name="Street"><Lanes>
        <Lane type="Vehicle" vType="Car, Bicycle" dir="Backward" width="8"/>
      </Lanes></ST></SegmentTypes>
      <Nodes><Node id="1" ug="true"/><Node id="2"><Pos x="5"/></Node></Nodes>
      <Segments><Seg id="4" sn="1" en="2" icls="Street" customName="Old">
        <CustomName> Main </CustomName></Seg></Segments>
      <Buildings><Buil id="5"/><Buil id="6" ParentBuildingId="5"/></Buildings>
      </CSLExportXML>""", encoding="utf-8")
    document = load_document(path)
    road, = document.networks
    assert road.is_road and road.mode.value == "TUNNEL"
    assert road.width == 8 and road.display_name == "Main"
    assert road.lane_summary.car_lane_count == 1 and road.lane_summary.direction == -1
    assert road.geometry.points == tuple(node.pos for node in document.nodes)
    assert document.buildings[0].child_ids == [6]


def test_legacy_recovery_is_atomic_for_buildings_and_transport(tmp_path):
    source = tmp_path / "city.mmap"
    source.write_text('''<CSLExportXML version="4.1"><Nodes>
      <Node id="1"><Pos x="1"/></Node><Node id="2"><Pos x="bad"/></Node>
      </Nodes><Buildings><Buil id="5" subb="99" park_id="bad"/>
      <Buil id="99"/><Buil id="100"/></Buildings><Transports>
      <Trans id="10" type="Metro"><Stops><Stop node="1" name="Wrong"/><Stop node="bad"/></Stops></Trans>
      <Trans id="11" type="Metro"><Stops><Stop node="1" name="Right"/></Stops></Trans>
      </Transports><Forests><Forest>bad</Forest><Forest>1,2</Forest></Forests>
      <ProceduralObjects><PO id="20" x="bad"/><PO id="21"/></ProceduralObjects>
      </CSLExportXML>''', encoding="utf-8")
    document = load_document(source)
    assert [item.id for item in document.nodes] == [1]
    assert [item.id for item in document.buildings] == [99, 100]
    assert [item.id for item in document.transit_lines] == [11]
    assert len(document.stops) == 1 and document.stops[0].name.text == "Right"
    assert len(document.routes) == 1 and document.routes[0].line_id == 11
    assert len(document.forests) == 1
    assert [item.id for item in document.procedural_objects] == [21]
    assert len([issue for issue in document.issues if issue.code == "READ_RECORD_SKIPPED"]) == 5


def test_model_construction_remains_strict_and_unexpected_errors_propagate(tmp_path, monkeypatch):
    raw = raw_city()
    raw["buildings"] = [{"id": 1, "category_id": 5}]
    with pytest.raises(ValueError, match="category_id"):
        MapDocument.from_dict(raw)
    with pytest.raises(ValueError, match="category_id"):
        MapDocument.from_json(json.dumps(raw))
    def fail(*args):
        raise RuntimeError("programming defect")
    monkeypatch.setattr(Building, "from_dict", fail)
    with pytest.raises(RuntimeError, match="programming defect"):
        load_document(write_city(tmp_path, raw))


@pytest.mark.parametrize("change", ["collection", "derived", "metadata", "version"])
def test_file_level_failures_remain_errors(tmp_path, change):
    raw = raw_city()
    if change == "collection":
        raw["buildings"] = {}
    elif change == "derived":
        raw["derived"]["pois"] = {}
    elif change == "metadata":
        raw["metadata"]["origin"] = []
    else:
        raw["schema_version"] = "cmm-v99"
    with pytest.raises(MapFileError):
        load_document(write_city(tmp_path, raw), validate=False)


def test_recovered_open_is_information_and_export_keeps_notice(tmp_path):
    raw = raw_city()
    raw["buildings"] = [{"id": 1}, {"id": 2, "category_id": 5}]
    source = write_city(tmp_path, raw)
    scheduler = LoopScheduler()
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    events = []
    server.event = lambda name, payload: events.append((name, payload))
    try:
        assert backend.open_file(source, server.callbacks)
        backend._open_thread.join(5)
        assert not backend._open_thread.is_alive()
        scheduler.pump()
        assert backend.has_document
        assert not any(name == "error" for name, _ in events)
        notices = _extract_city_info(backend.document)["fileWarnings"]
        assert notices == [i18n.tr("gui.file.records_skipped", count=1)]
        assert notices[0] in server._render_warnings()
        assert notices[0] not in server._render_warnings(include_read_info=False)
        native = Path(__file__).parents[2] / "dev/CSLModernMapRenderer/winui/MainWindow.Status.cs"
        assert "OperationError.Severity = InfoBarSeverity.Informational;" in native.read_text(encoding="utf-8")
    finally:
        backend.close()
        server._preview_files.cleanup()


def test_bad_height_payload_retains_water_and_vector_city(tmp_path):
    raw = raw_city()
    raw["terrain"] = {"height": {"data": "AAAA"}, "water_depth": {"rows": 1, "cols": 1, "data": [3]}}
    raw["nodes"] = [{"id": 17}]
    doc = load_document(write_city(tmp_path, raw))
    assert doc.terrain.height.values is None
    assert doc.terrain.water_depth.values.tolist() == [[3]]
    assert [node.id for node in doc.nodes] == [17]
    assert any(issue.code == "READ_RECORD_SKIPPED" and "terrain.height" in issue.message for issue in doc.issues)
