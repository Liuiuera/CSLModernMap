"""Build WinUI and exercise its player-facing open commands on a private desktop."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from PIL import Image
from verify import check_buildings, cli

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "outputs/dualbay-work"
CITY = ROOT / "outputs/dualbay/双湾市.cmm"
PROJECT = ROOT / "dev/CSLModernMapRenderer/winui/CSLModernMapWinUI.csproj"


def build(configuration):
    artifacts = WORK / "winui-build"
    subprocess.run(["dotnet", "build", str(PROJECT), "--artifacts-path", str(artifacts),
                    "-c", configuration, "-p:Platform=x64", "-v:q"],
                   cwd=ROOT, check=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", DOTNET_CLI_TELEMETRY_OPTOUT="1"))
    exe, = (artifacts / "bin").glob(f"*/{configuration.lower()}*/CSLModernMapRenderer.exe")
    assembly = exe.with_suffix(".dll").read_bytes()
    for marker in ("CSLMM_DUALBAY".encode("utf-16le"), b"RunDualBayAsync"):
        if (marker in assembly) != (configuration == "Debug"):
            raise RuntimeError(f"Unexpected DualBay entry point in {configuration} build")
    return exe


class Startup(c.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                ("fields", w.DWORD * 7), ("flags", w.DWORD), ("show", w.WORD), ("reserved_size", w.WORD),
                ("reserved_ptr", w.LPVOID), ("stdio", w.HANDLE * 3)]


class Process(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def launch(exe, folder, args):
    # No desktop switch, system input or changes to the user's session.
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    user.CreateDesktopW.restype = w.HANDLE
    desktop = folder.parent.name
    handle = user.CreateDesktopW(desktop, None, None, 0, 0x01FF, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    process = Process()
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CSLMM_", "WEBVIEW2_"))}
        env.update(CSLMM_DUALBAY="1", CSLMM_USER_DATA_DIR=str(folder / "UserData"), CSLMM_LANG="zh",
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        block = c.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items())))
        startup = Startup(cb=c.sizeof(Startup), desktop=desktop)
        cmd = c.create_unicode_buffer(subprocess.list2cmdline([exe, *args]))
        if not kernel.CreateProcessW(str(exe), cmd, None, None, False, 0x400, block, str(folder),
                                     c.byref(startup), c.byref(process)):
            raise c.WinError(c.get_last_error())
        code = w.DWORD()
        if kernel.WaitForSingleObject(w.HANDLE(process.process), 90000) != 0:
            kernel.TerminateProcess(w.HANDLE(process.process), 1)
            raise TimeoutError("WinUI did not finish within 90 s")
        if not kernel.GetExitCodeProcess(w.HANDLE(process.process), c.byref(code)):
            raise c.WinError(c.get_last_error())
        if code.value:
            raise RuntimeError(f"WinUI exited with 0x{code.value:08X}")
    finally:
        for h in (process.thread, process.process):
            if h:
                kernel.CloseHandle(w.HANDLE(h))
        user.CloseDesktop(w.HANDLE(handle))


def upgrade_files(folder):
    # 6.7.3 (8e5ea8e) settings_store, guir_backend, view_settings 和 UserData 的最小字段集。
    return {
        "settings.json": {"version": 3, "values": {"recent_0": str(folder / CITY.name),
            "language": "zh-CN", "style_var": "amap", "rotation_var": "90°",
            "layer_building": False, "accurate_intersections": False}},
        "views.json": {"version": 2, "display_contract": 2, "schematic_contract": 2,
            "transit": {"mask": .35, "stations": {"size": 9}}, "metro": {"diagram": {"spacing": 307}}},
    }


def prepare_upgrade(folder, restart):
    if restart:
        (folder / "result.json").unlink()
    else:
        for name, value in upgrade_files(folder).items():
            (folder / name).write_text(json.dumps(value), encoding="utf-8")
        # Only inert text files are needed to check transfer and conflicting resources.
        for path, content in (("custom_fonts/NOTICE.txt", b"license"),
                              ("user_icon_libraries/city/LICENSE.txt", b"license"),
                              ("user_icon_libraries/city/NOTICE.txt", b"old"),
                              ("UserData/user_icon_libraries/city/NOTICE.txt", b"current")):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(content)
        (folder / "preferences").mkdir()
    language = "fr" if restart else "en"
    (folder / "preferences/settings.json").write_text(
        json.dumps({"version": 3, "values": {"language": language}}), encoding="utf-8")


def check_upgrade(folder, row, restart):
    data = folder / "UserData"
    settings = json.loads((data / "settings.json").read_bytes())
    views = json.loads((data / "views.json").read_bytes())
    values = settings["values"]
    assert settings["version"] == 3.1 and views["version"] == 3, "Expected settings 3.1 and views 3"
    before, after = (180, 270) if restart else (90, 180)
    steps = {step["stage"]: step["detail"] for step in row["steps"]}
    actual = steps["upgraded-settings"]
    assert actual == {"language": "en", "buildings": False, "rotation": before, "mask": .35,
                      "spacing": 307, "theme": values["style_var"], "error": ""}, actual
    assert steps["map.rotate_clockwise"] == after and values["rotation_var"] == f"{after}°", "Rotation not saved"
    assert values["recent_0"] == str(folder / CITY.name), "Recent map lost"
    assert values["accurate_intersections"] is False, "Explicit intersection preference lost"
    assert values["language"] == "en", "Language not saved"
    assert (folder / "preferences/settings.json").exists() == restart, "Old preferences consumed incorrectly"
    assert len(values["user_themes"]) == 1, "View conversion duplicated the personal theme"
    theme = values["user_themes"][values["style_var"]]
    diameter = theme["data"]["transports"]["station"]["diameter"]
    assert theme["legacyBase"] == "bright" and diameter == 9, "Wrong theme or station size"
    for name, value in upgrade_files(folder).items():
        assert json.loads((folder / name).read_bytes()) == value, f"Old {name} not preserved"
    assert (folder / "custom_fonts/NOTICE.txt").read_bytes() == b"license", "Old font notice changed"
    assert not (data / "custom_fonts/NOTICE.txt").exists(), "Unexpected font migration"
    assert not (folder / "user_icon_libraries/city/LICENSE.txt").exists(), "Icon license not moved"
    assert (data / "user_icon_libraries/city/LICENSE.txt").read_bytes() == b"license", "Icon license changed"
    assert (folder / "user_icon_libraries/city/NOTICE.txt").read_bytes() == b"old", "Old icon notice changed"
    assert (data / "user_icon_libraries/city/NOTICE.txt").read_bytes() == b"current", "New icon notice changed"
    row["upgrade"] = {"source": "6.7.3 (8e5ea8e)", "restart": restart, "settings": settings["version"],
                      "views": views["version"], "theme": values["style_var"], "stationDiameter": diameter,
                      "moved": "user_icon_libraries/city/LICENSE.txt",
                      "untouched": "custom_fonts/NOTICE.txt", "conflictPreserved": "user_icon_libraries/city/NOTICE.txt"}


def prepare(folder, name):
    data = folder / "UserData"
    data.mkdir(parents=True)
    # Skip onboarding. Only the isolated upgrade scene starts without settings.
    values = {"recent_0": str(folder / CITY.name)} if name.startswith("recent-") else {}
    if name != "recent-upgrade":
        (data / "settings.json").write_text(json.dumps({"version": 3.1, "values": values}), encoding="utf-8")
    for key, value in {"preview-ui": {"mapInteractionGuideSeen": True},
                       "ribbon-layout": {"simplifiedIntroSeen": True},
                       "theme-editor-choice": {"useDraft": False},
                       "export-choice": {"useDraft": False}}.items():
        (data / f"{key}.json").write_text(json.dumps(value), encoding="utf-8")
    (data / "draft-welcome.seen").touch()
    shutil.copyfile(CITY, folder / CITY.name)
    if name in ("latest-export", "empty-picker"):
        registry = folder / "ExportDirectories"
        registry.mkdir()
        maps = folder if name == "latest-export" else folder / "无有效导出"
        maps.mkdir(exist_ok=True)
        (registry / "CS2.txt").write_text(str(maps), encoding="utf-8")
        invalid = maps / "较新的坏图.cmm"
        invalid.write_bytes(CITY.read_bytes()[:256])
        earlier = invalid.stat().st_mtime - 60
        os.utime(folder / CITY.name, (earlier, earlier))
    if name == "broken":
        (folder / "broken.cmm").write_bytes(CITY.read_bytes()[:256])
        (folder / "future.cmm").write_text('{"schema_version":"cmm9.0","metadata":{"origin":{"game":"cs2"}}}',
                                           encoding="utf-8")


def run(exe, root, name, params):
    restart = name == "upgrade-restart"
    folder = root / ("recent-upgrade" if restart else name)
    if not restart:
        prepare(folder, name)
    if folder.name == "recent-upgrade":
        prepare_upgrade(folder, restart)
    launch(exe, folder, [str(folder / arg) if arg != "gui" else arg for arg in params])
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    if folder.name == "recent-upgrade" and result["error"] is None:
        check_upgrade(folder, result, restart)
    if name == "path" and result["error"] is None:
        png = folder / "desktop.png"
        with Image.open(png) as image:
            image.load()
            if image.format != "PNG" or image.size != (2048, 2048):
                raise ValueError(f"Unexpected output {image.format} {image.size}")
        visible = folder / "visible.png"
        cli("export", folder / CITY.name, "--size", 2048, "-o", visible)
        check_buildings(visible, png)
        shutil.copyfile(png, WORK / "windows.png")
        result["png"] = {"size": 2048, "buildingCheck": True, "sha256": hashlib.sha256(png.read_bytes()).hexdigest()}
    return result


def main():
    if not __debug__:
        raise SystemExit("运行检查时请关闭 Python 优化")
    if sys.argv[1:] not in ([], ["upgrade"]):
        raise SystemExit("Usage: windows.py [upgrade]")
    upgrade_only = sys.argv[1:] == ["upgrade"]
    target = WORK / ("windows-upgrade.json" if upgrade_only else "windows.json")
    WORK.mkdir(parents=True, exist_ok=True)
    report = {"ok": False, "runs": {}, "limits": [
        "Upgrade uses selected 6.7.3 settings and UserData.Migrate with only a temporary source directory."]}
    if not upgrade_only:
        report["limits"].extend(["Native file pickers use a fixed path.",
            "Ctrl+O checks the registered accelerator and dispatches its command without sending OS keys."])
    try:
        report["sha256"] = hashlib.sha256(CITY.read_bytes()).hexdigest()
        exe = build("Debug")
        build("Release")
        report["releaseDriverAbsent"] = True
        commands = set()
        root = Path(tempfile.mkdtemp(prefix="winui-", dir=WORK))
        try:
            os.environ["CSLMM_USER_DATA_DIR"] = str(root / "cli")
            entries = ["empty-picker", "ribbon-picker", "file-menu-picker", "ctrl-o", "recent-ribbon", "recent-menu"]
            cases = [] if upgrade_only else [*((entry, []) for entry in entries), ("latest-export", ["gui"]),
                                             ("path", [CITY.name]), ("gui-path", ["gui", CITY.name]),
                                             ("appearance", [CITY.name]),
                                             ("broken", ["broken.cmm"])]
            for name, args in [*cases, ("recent-upgrade", []), ("upgrade-restart", [])]:
                try:
                    row = run(exe, root, name, args)
                    commands.update(row.pop("commands"))
                    if name == "upgrade-restart" and row["error"] is None:
                        first = report["runs"]["recent-upgrade"]
                        assert not first["error"], "Cannot validate restart after failed migration"
                        assert first["upgrade"]["theme"] == row["upgrade"]["theme"], "Theme changed on restart"
                except (OSError, RuntimeError, ValueError, KeyError, AssertionError) as error:
                    row = {"error": repr(error)}
                report["runs"][name] = row
                print(name, row.get("error") or "OK", flush=True)
        finally:
            # WebView2 may briefly retain its profile after the window closes.
            for attempt in range(21):
                try:
                    shutil.rmtree(root)
                    break
                except PermissionError:
                    if attempt == 20:
                        raise
                    time.sleep(.25)
        report["commands"] = sorted(commands)
        report["ok"] = all(not r["error"] for r in report["runs"].values())
    finally:
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(not report["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
