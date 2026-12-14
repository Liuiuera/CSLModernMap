"""Check direct and queued macOS JSONL calls against the registered engine command table."""
import io
from pathlib import Path
import re

from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler


def test_macos_literal_engine_requests_have_handlers(tmp_path):
    sources = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer.macOS/Sources"
    requests = {
        name
        for source in sources.glob("*.swift")
        for name in re.findall(r'\b(?:engine\.request|update)\(\s*"([a-zA-Z0-9]+)"', source.read_text(encoding="utf-8"))
    }
    assert {"hello", "setField", "getObjectInspector", "resetFields", "setOutputOption"} <= requests
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        assert not requests - server.commands.keys()
    finally:
        backend.close()
        server._preview_files.cleanup()
