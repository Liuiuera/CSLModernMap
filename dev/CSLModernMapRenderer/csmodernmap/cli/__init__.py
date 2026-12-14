"""cmm 的终端输出及退出状态。"""
from contextlib import redirect_stdout
import json
import sys

from .. import __version__
from .arguments import CliError, HelpRequested, parse


def run(args, warnings):
    if args.version:
        return {"version": __version__}
    if args.command == "export":
        from .export import export_map
        return export_map(args, warnings)
    if args.command == "theme":
        from .themes import theme_command
        return theme_command(args)
    from . import queries
    from ..cmm.file_format import file_warnings

    document = None
    if hasattr(args, "file"):
        document = queries.read_map(args.file, validate=args.command == "check")
        if args.command != "check":
            warnings.extend(file_warnings(document))
    if args.command == "info":
        return queries.info(document, args.fields)
    if args.command == "check":
        return queries.check(document, args)
    return queries.catalog(args, document)


_LABELS = dict(name="名称", game="游戏", version="版本", exportedAt="导出时间",
               bounds="城市范围（米）", worldBounds="可选范围（米）",
               counts="对象数量", features="可用数据", nodes="节点", networks="路网", buildings="建筑",
               districts="行政区", transit_lines="线路", stops="站点", routes="路径", satellite="卫星影像",
               traffic="路况", growth="城市发展", type="类型", length_m="长度（米）", default="默认开启",
               formats="格式", id="ID", error="错误", warn="警告", info="提示",
               stats="分类统计", roadLevels="道路等级", buildingServices="建筑服务", transitTypes="交通类型",
               trafficSegments="路况路段", trafficLights="信号灯节点", available="可绘制", category="分类",
               service="服务", asset="资源名", parentId="父建筑 ID", level="等级", mode="位置", width_m="宽度（米）",
               startId="起点 ID", endId="终点 ID", congestion="拥堵值", directions="分方向拥堵值", vehicles="车辆数",
               path="字段", label="名称", value="当前值", kind="类型", unit="单位", color="颜色（RGBA）")
_LABELS["class"] = "类别"


def display(value):
    if isinstance(value, dict):
        return "  ".join(f"{_LABELS.get(k, k)} {display(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(map(display, value))
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None:
        return "—"
    return str(value).replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t").replace("\x1b", "\\e")


def print_table(fields, items):
    from unicodedata import east_asian_width

    def width(text):
        return sum(2 if east_asian_width(char) in ("W", "F") else 1 for char in text)

    rows = [[_LABELS[key] for key in fields]]
    rows.extend([display(item[key]) for key in fields] for item in items)
    widths = [max(map(width, column)) for column in zip(*rows)]
    for row in rows:
        print("  ".join(text + " " * (size - width(text)) for text, size in zip(row, widths)).rstrip())


def print_data(args, data):
    if args.version:
        print("cmm", data["version"])
    elif args.command == "info":
        for key, value in data.items():
            print(_LABELS[key], display(value), sep="  ")
    elif args.command == "theme":
        if args.catalog == "get":
            def compact(value):
                if isinstance(value, float):
                    return f"{value:.12g}"
                if not isinstance(value, list):
                    return value
                text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                return text if len(text) <= 60 else f"[{len(value)} 项，完整值见 --json]"

            print_table(("path", "label", "value", "kind", "unit"), [
                dict(path=path, label=spec["label"], value=compact(spec["value"]), kind=spec["kind"], unit=spec.get("unit", ""))
                for path, spec in data["fields"].items()])
        else:
            print("预检通过，尚未写入" if args.dry_run else "已保存主题", data["target"])
    elif args.command == "export":
        print("预检通过，尚未写入" if args.dry_run else "已导出", data["target"])
        if data["format"] == "rmg":
            print("RMG 线路", display(data["lineIds"]), "  跳过", data["skippedLineCount"])
            return
        if data["format"] in ("png", "gif"):
            detail = f"{data['width']} × {data['height']} px"
            if "tileSize" in data:
                detail += f"   共 {data['count']} 处立交，单格 {data['tileSize']} px"
            else:
                detail += f"   元素倍率 {data['elementScale']:g}"
        else:
            detail = f"画质 {data['quality']}"
        print(f"{data['format'].upper()}   {data['view']}   {data['theme']}   {detail}   {data['rotation']}°")
        if data.get("themeOverrides"):
            print("主题修改", display(data["themeOverrides"]))
        if "growthStage" in data:
            print(f"城市发展 {data['growthStage']}%")
        if "growthStart" in data:
            print(f"城市发展 {data['growthStart']}% → {data['growthEnd']}%   {data['durationMs']} ms")
        if "scene" in data:
            print("特写", data["scene"], "  种子", display(data["seed"]))
        if "bounds" in data:
            print("范围（米）", display(data["bounds"]))
        if "transitTypes" in data:
            print("交通类型", display(data["transitTypes"]), "  蒙版", data["transitMask"])
        if "watermarkText" in data:
            print("水印", display(data["watermarkText"]))
        if data.get("lineIds"):
            print("线路 ID", display(data["lineIds"]))
        print("图层", display(data["layers"]))
    else:
        if args.command == "check":
            print(f"共 {data['total']} 项问题", display(data["severity"]))
            for item in data["items"]:
                print(item["severity"], item["code"], display(item["message"]), display(item["refs"]))
        else:
            print_table(args.fields, data["items"])
            print(f"共 {data['total']} 项")
        if data["nextOffset"] is not None:
            print("下一页加 --offset", data["nextOffset"])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    machine = "--json" in (argv[:argv.index("--")] if "--" in argv else argv)
    status, warnings = 0, []
    response = dict(schemaVersion=1, ok=True, warnings=warnings)
    try:
        with redirect_stdout(sys.stderr):
            args = parse(argv)
            data = run(args, warnings)
            response["data"] = data
            if args.command == "check" and data["severity"].get("error"):
                raise CliError(3, "INVALID_MAP", "地图检查发现错误，详见检查结果")
    except HelpRequested as help_request:
        parser = help_request.args[0]
        if not machine:
            print(parser.format_help(), end="")
            return 0
        response["data"] = parser.schema
    except CliError as exc:
        status, response["error"] = exc.status, exc.error
    except KeyboardInterrupt:
        status, response["error"] = 130, dict(code="CANCELLED", message="已取消")
    except Exception as exc:
        status, response["error"] = 1, dict(code="INTERNAL_ERROR", message=f"{type(exc).__name__} {exc}")

    response["ok"] = status == 0
    if machine:
        print(json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    else:
        if "data" in response:
            print_data(args, response["data"])
        for message in warnings:
            print("警告", display(message), file=sys.stderr)
        if status:
            error = response["error"]
            print(f"cmm [{error['code']}] {display(error['message'])}", file=sys.stderr)
    return status


def entry(argv=None):
    import os

    if os.environ.pop("CSLMM_CLI_CANCEL_PIPE", None) == "1":
        # Windows 无窗口引擎收不到控制台的 Ctrl+C，启动器通过关闭管道通知。
        import _thread
        import threading

        def watch_launcher():
            os.read(sys.stdin.fileno(), 1)
            _thread.interrupt_main()

        threading.Thread(target=watch_launcher, daemon=True).start()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    return main(argv)
