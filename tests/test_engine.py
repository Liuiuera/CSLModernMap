"""Small integration checks for public file and export entry points."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "dev/CSLModernMapRenderer"
FIXTURES = Path(__file__).parent / "fixtures"
sys.path.insert(0, str(ENGINE))

from csmodernmap.cmm.loader import load_document
from csmodernmap.output_profiles import OUTPUT_SIZE_MIN


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.source = self.work / "中文 城市.cmm"
        self.source.write_bytes((FIXTURES / "tiny-city.cmm").read_bytes())
        self.source_hash = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1",
                        CSLMM_USER_DATA_DIR=str(self.work / "settings"),
                        CSLMM_NATIVE_DATA_DIR=str(self.work / "settings"),
                        PYTHONDONTWRITEBYTECODE="1",
                        XDG_CONFIG_HOME=str(self.work / "config"))

    def run_engine(self, source, *, output=None, context="normal", missing=False):
        # Opening and exporting are asynchronous. Wait for each terminal event
        # before submitting the next command or closing the engine.
        log = self.work / "engine.stderr"
        with log.open("w", encoding="utf-8") as errors, subprocess.Popen(
            [sys.executable, str(ENGINE / "main.py"), "engine"],
            cwd=self.work, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, encoding="utf-8",
        ) as process:
            def request(method, params, event=None):
                frame = {"id": method, "method": method, "params": params}
                process.stdin.write(json.dumps(frame) + "\n")
                process.stdin.flush()
                for line in process.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == method:
                        self.assertNotIn("error", reply, reply)
                        if event is None:
                            return reply["result"]
                        self.assertTrue(reply["result"]["started"], reply)
                    elif reply.get("event") == event:
                        return reply["payload"]
                    elif reply.get("event") in {"documentOpenFailed", "error", "exportCancelled"}:
                        self.fail(reply)
                self.fail(f"Engine stopped during {method}: {log.read_text(encoding='utf-8')}")

            timeout = threading.Timer(90, process.kill)
            timeout.start()
            try:
                opened = request("openDocument", {"path": str(source)},
                                 "documentOpenFailed" if missing else "meta")
                if output:
                    kind = output.suffix[1:].upper()
                    args = {"documentEpoch": opened["documentEpoch"], "target": str(output),
                            "context": context, "format": kind}
                    if kind == "PNG":
                        args["output"] = {"size": OUTPUT_SIZE_MIN}
                    done = request("export", args, "exportDone")
                    self.assertEqual(done["context"], context)
                    self.assertEqual(Path(done["path"]), output)
                self.assertTrue(request("close", {})["closed"])
                self.assertEqual(process.wait(timeout=10), 0)
            finally:
                timeout.cancel()
                if process.poll() is None:
                    process.kill()
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.source_hash)
        return opened

    def test_cmm_plain_and_gzip(self):
        compressed = self.work / "中文 城市.cmm.gz"
        with gzip.open(compressed, "wb") as stream:
            stream.write(self.source.read_bytes())
        for path in (self.source, compressed):
            with self.subTest(path=path.name):
                document = load_document(path)
                self.assertEqual(document.metadata.origin.source_name, "测试城 Test City")
                self.assertEqual(len(document.networks), 2)
                self.assertEqual(len(document.buildings), 1)
                self.assertEqual(document.transit_lines[0].user_color, (220, 40, 30, 255))
                self.assertFalse([i for i in document.issues if i.severity == "error"])

    def test_cs1_origin_uses_same_cmm_reader(self):
        raw = json.loads(self.source.read_text(encoding="utf-8"))
        raw["metadata"]["origin"]["game"] = "cs1"
        path = self.work / "cs1.cmm"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(load_document(path).metadata.origin.game, "cs1")

    def test_legacy_plain_and_gzip(self):
        source = FIXTURES / "tiny-legacy.mmap"
        compressed = self.work / "legacy.mmap.gz"
        with gzip.open(compressed, "wb") as stream:
            stream.write(source.read_bytes())
        for path in (source, compressed):
            with self.subTest(path=path.name):
                document = load_document(path)
                self.assertEqual(document.metadata.origin.source_name, "旧格式测试城")
                self.assertEqual(len(document.nodes), 2)
                self.assertEqual(document.networks[0].display_name, "测试路")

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

    def test_missing_road_level_preserves_network(self):
        raw = json.loads(self.source.read_text(encoding="utf-8"))
        del raw["networks"][0]["level"]
        path = self.work / "missing-level.cmm"
        path.write_text(json.dumps(raw), encoding="utf-8")
        document = load_document(path)
        road = document.network(raw["networks"][0]["id"])
        self.assertIsNotNone(road)
        self.assertIsNone(road.level)
        self.assertEqual((road.start_id, road.end_id), (1, 2))
        self.assertFalse(any(issue.code == "READ_RECORD_SKIPPED" for issue in document.issues))

    def test_dangling_node_is_diagnosed(self):
        raw = json.loads(self.source.read_text(encoding="utf-8"))
        raw["networks"][0]["start_id"] = 999
        path = self.work / "dangling.cmm"
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.assertIn("DANGLING_REF", {i.code for i in load_document(path).issues})

    def test_engine_parse_and_missing_file(self):
        opened = self.run_engine(self.source)
        self.assertEqual(opened["info"]["name"], "测试城 Test City")
        failure = self.run_engine(self.work / "missing.cmm", missing=True)
        self.assertEqual(failure["category"], "missing_file")
        self.assertEqual(failure["operation"], "open")

    def test_png_is_decodable_and_contains_map_content(self):
        output = self.work / "地图.png"
        self.run_engine(self.source, output=output)
        with Image.open(output) as image:
            image.load()
            self.assertEqual(image.format, "PNG")
            self.assertEqual(max(image.size), OUTPUT_SIZE_MIN)
            self.assertGreater(len(image.convert("RGB").getcolors(image.width * image.height) or []), 8)

    def test_transit_png_exports(self):
        output = self.work / "公交.png"
        self.run_engine(self.source, output=output, context="transit")
        with Image.open(output) as image:
            image.load()
            self.assertEqual(image.format, "PNG")
            self.assertEqual(max(image.size), OUTPUT_SIZE_MIN)

    def test_html_export_embeds_viewer(self):
        output = self.work / "地图.html"
        self.run_engine(self.source, output=output)
        html = output.read_text(encoding="utf-8")
        self.assertIn("<html", html.lower())
        self.assertIn("maplibre", html.lower())
        self.assertGreater(output.stat().st_size, 100_000)
        self.assertNotRegex(html, r'<script\b[^>]*\bsrc=["\']https?://')
        self.assertNotRegex(html, r'<link\b[^>]*\bhref=["\']https?://')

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


if __name__ == "__main__":
    unittest.main()
