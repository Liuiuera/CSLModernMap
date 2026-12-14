"""桌面引擎、命令行与打包自检的启动入口。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path


def _app_version() -> str:
    try:
        from csmodernmap import __version__

        return str(__version__)
    except Exception:
        return "unknown"


def _self_check(target: Path | None = None) -> int:
    """验证打包引擎导入及所需运行时资源。"""
    import importlib
    import json
    from csmodernmap._paths import bundle_root
    from csmodernmap.engine.theme_catalog import PRESET_LABELS

    modules = ["csmodernmap.winui_engine", "csmodernmap.theme_metadata", "csmodernmap.web_export_v2"]
    for name in modules:
        importlib.import_module(name)
    root = bundle_root()
    resources = [*(f"styles/{key}.yaml" for key in PRESET_LABELS),
                 "styles/presets.updates.json", "styles/metro_map.yaml",
                 "resources/theme-pixel-defaults.json", "resources/theme-sizing-calibration.json",
                 "resources/i18n", "viewer/dist/index.html",
                 "csmodernmap/services/poi/poi_mapping.yaml",
                 "csmodernmap/services/poi/building_type_inventory.yaml",
                 "csmodernmap/labeling/rules.yaml"]
    missing = [name for name in resources if not (root / name).exists()]
    report = {"version": _app_version(), "ok": not missing,
              "modules": modules, "missing_resources": missing}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(text)
    return 1 if missing else 0


def main(argv=None) -> int:
    match sys.argv[1:] if argv is None else argv:
        case ["cli", *args]:
            from csmodernmap.cli import entry

            return entry(args)
        case ["engine"]:
            from csmodernmap.i18n import detect_lang, set_lang

            set_lang(detect_lang())
            from csmodernmap.winui_engine import main as engine_main

            return engine_main()
        case ["self-check"]:
            return _self_check()
        case ["self-check", "--report", path] if path and not path.startswith("-"):
            return _self_check(Path(path))
        case _:
            print("Invalid CSLModernMap engine startup arguments.", file=sys.stderr)
            return 2


def _startup_error_candidates() -> list[Path]:
    """启动错误日志的候选落点：先程序目录，再用户本地目录。"""
    from csmodernmap._paths import writable_dir

    candidates = [writable_dir() / "startup-error.log"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "CSLModernMap" / "logs" / "startup-error.log")
    candidates.append(Path.home() / ".cslmodernmap" / "logs" / "startup-error.log")
    return candidates


def _write_startup_error(text: str) -> Path | None:
    for path in _startup_error_candidates():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(text)
            return path
        except OSError:
            continue
    return None


def _has_console() -> bool:
    if sys.platform != "win32":
        return sys.stderr is not None
    try:
        import ctypes

        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:
        return False


def _notify_startup_error(message: str) -> None:
    """没有控制台时用原生消息框把失败暴露出来，而不是静默退出。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None, message, "CSLModernMap 启动失败", 0x10
        )
    except Exception:
        pass


def _startup_error_hook(exc_type, exc_value, exc_tb) -> None:
    """未处理异常落盘；无控制台版本再弹出提示框指出日志位置。"""
    import traceback

    from csmodernmap._paths import is_bundled

    detail = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    header = (
        f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动失败 =====\n"
        f"版本 {_app_version()} / Python {sys.version.split()[0]}"
        f" / 打包运行 {is_bundled()}\n"
        f"程序 {sys.executable}\n"
        f"命令行 {' '.join(sys.argv)}\n\n"
    )
    try:
        sys.stderr.write(header + detail)
    except Exception:
        pass
    log_path = _write_startup_error(header + detail)
    if _has_console():
        return
    _notify_startup_error(
        "CSLModernMap 渲染器启动失败。\n\n"
        f"{exc_type.__name__}: {exc_value}\n\n"
        f"完整信息：\n{log_path if log_path else '（日志写入失败）'}"
    )


if __name__ == "__main__":
    # Windows 中基于 spawn 的进程池和独立 Nuitka 构建需要冻结支持，子进程不能重入界面入口。
    import multiprocessing

    multiprocessing.freeze_support()
    # 无控制台的发版产物里，未处理异常以前只会让进程安静地以退出码 1 结束。
    if sys.argv[1:2] != ["cli"]:
        sys.excepthook = _startup_error_hook
    sys.exit(main())
