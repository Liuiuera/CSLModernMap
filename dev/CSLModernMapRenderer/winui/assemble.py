"""Build the Windows WinUI viewer with its Python engine."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DIST = HERE.parent / "dist"


def source_engine() -> Path:
    root = REPO / "dev" / "CSLModernMapRenderer" / "dist" / "nuitka"
    choices = [item for item in root.glob("*.dist") if complete_engine(item)]
    if not choices:
        raise FileNotFoundError("请先运行 dev/CSLModernMapRenderer/build_nuitka.py --mode standalone")
    return max(choices, key=lambda item: item.stat().st_mtime)


def complete_engine(directory: Path) -> bool:
    if not all((directory / relative).exists() for relative in (
        "CSLModernMapEngine.exe", "viewer/dist/index.html", "styles",
        "resources/i18n/catalogs.json", "resources/i18n/languages.json",
        "resources/theme-pixel-defaults.json", "resources/theme-sizing-calibration.json",
    )):
        return False
    expected = json.loads((HERE.parent / "resources/i18n/languages.json").read_text(encoding="utf-8"))
    options = json.loads((directory / "resources/i18n/languages.json").read_text(encoding="utf-8"))
    languages = {option["code"] for option in expected}
    if languages != {option["code"] for option in options}:
        return False
    catalogs = json.loads((directory / "resources/i18n/catalogs.json").read_text(encoding="utf-8"))
    return languages <= catalogs.keys() and all(
        (directory / f"resources/i18n/{language}/LC_MESSAGES/cslmodernmap.mo").is_file()
        for language in languages)


def build_cli(target: Path) -> None:
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    launcher = target / "cmm.exe"
    subprocess.run([compiler, "/nologo", "/target:exe", "/platform:x64", "/optimize+",
                    f"/out:{launcher}", HERE.parent / "cli-windows/Launcher.cs"], check=True)
    result = subprocess.run([launcher, "--version", "--json"], capture_output=True, encoding="utf-8", timeout=45)
    if result.returncode or not json.loads(result.stdout).get("ok"):
        raise RuntimeError(f"命令行无法启动，请检查引擎版本。{result.stderr or result.stdout}")
    shutil.copy2(REPO / "docs/CLI.md", target / "CLI.md")
    (target / "examples").mkdir(exist_ok=True)
    shutil.copy2(REPO / "examples/cli-lines.cmm", target / "examples")


def assemble(*, publish: bool, engine_source: Path | None, payload: bool = False,
             android: bool = True) -> Path:
    published = DIST / "publish"
    if publish:
        # publish 不会移除已退役依赖，避免旧 DLL 混入新发行目录。
        if published.exists():
            if not published.resolve().is_relative_to(DIST.resolve()):
                raise RuntimeError("publish 目标超出 WinUI dist 目录")
            shutil.rmtree(published)
        subprocess.run([
            "dotnet", "publish", str(HERE / "CSLModernMapWinUI.csproj"),
            "-c", "Release", "-r", "win-x64", "--self-contained", "true",
            "-o", str(published),
        ], check=True)
    if not (published / "CSLModernMapRenderer.exe").is_file():
        raise FileNotFoundError("缺少 WinUI publish 产物；先运行 assemble.py --publish")
    legacy = [path.relative_to(published).as_posix() for path in published.rglob("*")
              if path.is_file() and (path.name.lower() == "syncfusion.license"
                  or (path.name.lower().startswith("syncfusion.") and path.suffix.lower() == ".dll"))]
    if legacy:
        raise ValueError(f"publish 目录含旧 Syncfusion 文件；清理后重新 publish：{', '.join(legacy)}")
    if not (published / "CSLModernMapRenderer.pri").is_file():
        raise FileNotFoundError("缺少 WinUI 本地化资源 CSLModernMapRenderer.pri；请重新 publish")
    for relative in ("embed.html", "build-info.json", "licenses/dependencies.json", "licenses/RMP-LICENSE.txt"):
        if not (published / "Assets" / "Rmp" / relative).is_file():
            raise FileNotFoundError(f"缺少内嵌 RMP 资源 {relative}；请重新 publish")
    engine = engine_source or source_engine()
    if not complete_engine(engine):
        raise FileNotFoundError(f"引擎目录不完整：{engine}")
    if android:
        project = REPO / "dev/CSLModernMapAndroid"
        subprocess.run([sys.executable, project / "load.py", "--release"], cwd=project, check=True)
        apk = project / "app/build/outputs/apk/release/CMM.apk"
    target = DIST / "winui" / "CSLModernMapRenderer"
    # Target is fixed under this script's dist/. Never accept a caller-supplied
    # deletion path, and leave the Qt/Nuitka source directory untouched.
    if target.exists():
        if not target.resolve().is_relative_to(DIST.resolve()):
            raise RuntimeError("装配目标超出 WinUI dist 目录")
        shutil.rmtree(target)
    shutil.copytree(published, target)
    shutil.copytree(engine, target / "engine")
    if android:
        shutil.copy2(apk, target / "engine/CMM.apk")
    build_cli(target)
    if payload:
        sys.path.insert(0, str(REPO))
        from tools.renderer_payload import RENDERER_PAYLOAD, build_renderer_payload

        artifact = DIST / "winui" / RENDERER_PAYLOAD
        digest = build_renderer_payload(target, artifact, version=json.loads((REPO / 'version.json').read_text(encoding='utf-8'))['version'])
        (artifact.parent / (artifact.name + ".sha256")).write_text(
            digest + "\n", encoding="ascii")
        print(f"载荷：{artifact} SHA-256 {digest}")
    print(f"WinUI 装配目录：{target}")
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true", help="先构建 WinUI Release 产物")
    parser.add_argument("--payload", action="store_true", help="生成随模组分发的查看器 ZIP 与校验值")
    parser.add_argument("--engine-source", type=Path, help="已有 Nuitka standalone 引擎目录")
    parser.add_argument("--skip-android", action="store_true", help="仅供本地开发，跳过 Android 构建和装配")
    args = parser.parse_args()
    if args.skip_android and args.payload:
        parser.error("模组发行载荷需要正式签名的 CMM.apk")
    assemble(publish=args.publish, engine_source=args.engine_source, payload=args.payload, android=not args.skip_android)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
