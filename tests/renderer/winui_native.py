"""Run explicitly on Windows with the App SDK and WebView2."""
import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[2]
RENDERER = ROOT / "dev/CSLModernMapRenderer"


@pytest.mark.parametrize("entry, log, timeout", [
    ("CSLModernMapWinUI.RuntimeChecks", "runtime.log", 180),
    ("RibbonChecks.SatelliteChecks", "satellite-checks.log", 360),
])
def test_native_winui(tmp_path, entry, log, timeout):
    # Compile each entry point with the application's XAML and packaged resources.
    name = entry.split(".")[-1]
    project = ElementTree.Element("Project")
    ElementTree.SubElement(ElementTree.SubElement(project, "ItemGroup"), "Compile",
                           Include=str(ROOT / "tests/winui-native" / f"{name}.cs"))
    targets = tmp_path / f"{name}.targets"
    ElementTree.ElementTree(project).write(targets, encoding="utf-8")
    output = tmp_path / "app"
    subprocess.run(["dotnet", "build", RENDERER / "winui/CSLModernMapWinUI.csproj",
                    "-c", name, "-o", output, f"-p:StartupObject={entry}",
                    f"-p:CustomAfterMicrosoftCommonTargets={targets}"], check=True)
    city = tmp_path / "city.cmm"
    shutil.copyfile(ROOT / "tools/dualbay/东北新城.cmm", city)
    settings = tmp_path / "settings"
    settings.mkdir()
    result = subprocess.run([output / "CSLModernMapRenderer.exe", city, RENDERER],
                            env={**os.environ, "CSLMM_USER_DATA_DIR": str(settings),
                                 "WEBVIEW2_USER_DATA_FOLDER": str(tmp_path / "WebView2")}, timeout=timeout)
    message = (settings / log).read_text(encoding="utf-8")
    assert result.returncode == 0 and message.splitlines()[-1:] == ["PASS"], message
