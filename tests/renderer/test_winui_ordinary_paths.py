"""Engine contracts and optional WinUI checks for everyday operations."""
import io
import os
from pathlib import Path
import subprocess
from xml.etree import ElementTree

import pytest

from csmodernmap.cmm.archive import write_archive
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.winui_engine import EngineServer, LoopScheduler
from theme_editor_fixture import theme_editor_document


def test_winui_relative_rotation_and_theme_response(tmp_path):
    backend = GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    try:
        hello = server.dispatch("hello", {"protocolVersion": 1, "compactSnapshot": True})
        assert hello["language"]
        before = server.dispatch("getSnapshot", {})
        angle = before["output"]["rotation"]
        for delta in (-90, 90, 90, 90, 90, 90):
            angle = (angle + delta) % 360
            result = server.dispatch("setOutputOption", {
                "key": "rotationDelta", "value": delta, "documentEpoch": before["documentEpoch"],
            })
            assert result["rotation"] == angle

        choice = next(row["id"] for row in before["themes"]
                      if row["id"] not in (before["theme"], "satellite"))
        for _ in range(2):
            response = server.dispatch("setTheme", {"theme": choice})
            assert response["snapshot"]["theme"] == choice
            assert response["snapshot"] == server.dispatch("getSnapshot", {})
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.skipif(os.environ.get("CSLMM_NATIVE_RUNTIME_TEST") != "1",
                    reason="opt-in Windows App SDK check")
def test_native_winui_requests(tmp_path):
    root = Path(__file__).resolve().parents[2]
    renderer = root / "dev/CSLModernMapRenderer"
    project = ElementTree.Element("Project")
    ElementTree.SubElement(ElementTree.SubElement(project, "ItemGroup"), "Compile",
                           Include=str(root / "tests/winui-native/RuntimeChecks.cs"))
    targets = tmp_path / "RuntimeChecks.targets"
    ElementTree.ElementTree(project).write(targets, encoding="utf-8")
    output = tmp_path / "app"
    subprocess.run(["dotnet", "build", str(renderer / "winui/CSLModernMapWinUI.csproj"),
                    "-c", "RuntimeChecks", "-o", str(output),
                    "-p:StartupObject=CSLModernMapWinUI.RuntimeChecks",
                    f"-p:CustomAfterMicrosoftCommonTargets={targets}"], check=True)
    city = tmp_path / "city.cmm"
    write_archive(theme_editor_document(), city)
    settings = tmp_path / "settings"
    settings.mkdir()
    result = subprocess.run([str(output / "CSLModernMapRenderer.exe"), str(city), str(renderer)],
                            env={**os.environ, "CSLMM_USER_DATA_DIR": str(settings)}, timeout=180)
    message = (settings / "runtime.log").read_text(encoding="utf-8")
    assert result.returncode == 0 and message == "PASS", message
