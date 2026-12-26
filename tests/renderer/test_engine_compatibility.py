"""Backwards compatibility of legacy roads, transport choices and the engine protocol."""
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from csmodernmap.cmm.loader import load_document
from csmodernmap.engine.transit_data import options_for_view
from csmodernmap.ribbon_schema import TRANSIT_TYPES
from csmodernmap.transit import TYPE_REGISTRY, normalize_type
from csmodernmap.view_settings import default_view_settings

ENGINE = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"


def test_transit_choices_match_exported_types_and_read_legacy_blimps():
    choices = [key for key, _ in TRANSIT_TYPES]
    assert sorted(choices) == sorted(TYPE_REGISTRY)
    assert normalize_type("Blimp") == "Airplane"
    for view in ("transit", "metro"):
        section = default_view_settings()[view]
        for types in (["Blimp"], ["Airplane", "Blimp"]):
            section["types"] = types
            assert options_for_view(section, metro=view == "metro", style={})["types"] == ["Airplane"]


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1",
                        CSLMM_USER_DATA_DIR=str(self.work / "settings"),
                        CSLMM_NATIVE_DATA_DIR=str(self.work / "settings"),
                        PYTHONDONTWRITEBYTECODE="1",
                        XDG_CONFIG_HOME=str(self.work / "config"))

    def test_legacy_lane_width_and_node_modes_reach_road_scene(self):
        from csmodernmap.cmm.session import DocumentSession

        # No segment width or geometry. The loader must use the lanes and endpoints.
        xml = """<CSLExportXML version="4.1">
          <City>Legacy roads</City>
          <Nodes>
            <Node id="1" og="true"><Pos x="-100" y="0" z="0"/></Node>
            <Node id="2" {mode}><Pos x="100" y="0" z="0"/></Node>
          </Nodes>
          <SegmentTypes><ST name="Road" highway="true"><Lanes>
            <Lane type="Vehicle" vType="Car" dir="Forward" pos="-2" width="4"/>
            <Lane type="Vehicle" vType="Car" dir="Forward" pos="2" width="4"/>
          </Lanes></ST></SegmentTypes>
          <Segments><Seg id="10" sn="1" en="2" icls="Road"/></Segments>
        </CSLExportXML>"""
        for mode, expected in [('og="true"', 'ground'), ('og="false"', 'elevated'), ('ug="true"', 'tunnel')]:
            with self.subTest(mode=expected):
                path = self.work / "roads.mmap.gz"
                path.write_bytes(gzip.compress(xml.format(mode=mode).encode()))
                session = DocumentSession(load_document(path))
                road, = session.road_scene().roads
                self.assertEqual((road.id, road.start_node_id, road.end_node_id), (10, 1, 2))
                self.assertEqual((road.level.value, road.mode), ("highway", expected))
                self.assertEqual((road.width, road.length), (8.0, 200.0))
                lanes = road.segment.lane_summary
                self.assertEqual((lanes.car_lane_count, lanes.direction), (2, 1))

    def test_engine_protocol_handshake_error_and_close(self):
        requests = [
            {"id":1,"method":"hello","params":{"protocolVersion":1.1}},
            {"id":2,"method":"getSnapshot","params":{}},
            {"id":3,"method":"hello","params":{"protocolVersion":999}},
            {"id":5,"method":"startPreview","params":{}},
            {"id":4,"method":"close","params":{}},
        ]
        result = subprocess.run([sys.executable, str(ENGINE / "main.py"), "engine"],
                                input="".join(json.dumps(r) + "\n" for r in requests),
                                cwd=self.work, env=self.env, capture_output=True,
                                encoding="utf-8", timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        frames = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        replies = {f["id"]: f for f in frames if "id" in f}
        self.assertEqual(replies[1]["result"]["protocolVersion"], 1.1)
        self.assertRegex(replies[5]["result"]["viewerUrl"], r"^http://127\.0\.0\.1:")
        self.assertFalse(replies[2]["result"]["hasDocument"])
        self.assertEqual(replies[3]["error"]["code"], "ValueError")
        self.assertTrue(replies[4]["result"]["closed"])
