"""命令、参数校验和机器帮助使用同一份定义。"""
import argparse
import math

from ..export_region import OUTPUT_ROTATIONS
from ..city_growth import DEFAULT_PLAYBACK, GROWTH_GIF_DEFAULT_SIZE, GROWTH_GIF_SIZES, validate_playback, validate_stage
from ..output_profiles import HTML_QUALITY_PRESETS, OUTPUT_SIZE_MAX, OUTPUT_SIZE_MIN, default_output_profile
from ..transit import TYPE_REGISTRY, normalize_type


MAP_VIEWS = ["normal", "transit"]
IMAGE_VIEWS = [*MAP_VIEWS, "interchanges"]
SCENES = ["overall", "buildings", "transports", "water", "poi", "roads"]


class CliError(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status = status
        self.error = dict(code=code, message=message, **details)


class HelpRequested(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(add_help=False, allow_abbrev=False,
                         formatter_class=argparse.RawDescriptionHelpFormatter, **kwargs)
        self.schema = dict(command=self.prog, description=self.description, options=[])
        self.allowed_views = {}
        self.option("-h", "--help", action="help", help="查看帮助")
        self.option("--json", action="store_true", help="输出一个 JSON 对象")

    def error(self, message):
        raise CliError(2, "INVALID_ARGUMENT", message, command=self.prog)

    def print_help(self, file=None):
        raise HelpRequested(self)

    def option(self, *names, meta=None, group=None, **kwargs):
        arg = (group or self).add_argument(*names, **kwargs)
        kind = {int: "integer", float: "number"}.get(arg.type, "boolean" if arg.nargs == 0 else "string")
        item = dict(names=list(names), type=kind, required=arg.required,
                    repeatable=kwargs.get("action") == "append", description=arg.help)
        if arg.choices:
            item["choices"] = list(arg.choices)
        if arg.nargs == 4:
            item["values"] = arg.metavar
        if arg.default is not None and arg.default != argparse.SUPPRESS:
            item["default"] = arg.default
        item.update(meta or {})
        if "views" in item:
            self.allowed_views[arg.dest] = item["views"]
        self.schema["options"].append(item)

    def commands(self, descriptions):
        self.schema["commands"] = descriptions
        group = self.add_subparsers(dest="command" if self.prog == "cmm" else "catalog", metavar="命令")
        return {key: group.add_parser(key, help=value, description=value)
                for key, value in descriptions.items()}


FIELDS = {
    "info": ("name", "game", "version", "exportedAt", "bounds", "worldBounds", "counts", "features", "stats"),
    "themes": ("id", "name"),
    "fonts": ("id", "name"),
    "layers": ("id", "name", "default", "formats"),
    "lines": ("id", "name", "type", "stops", "length_m", "color"),
    "districts": ("id", "name", "type", "available"),
    "buildings": ("id", "name", "category", "service", "asset", "parentId"),
    "roads": ("id", "name", "level", "mode", "width_m", "asset", "class", "startId", "endId"),
    "traffic": ("id", "name", "congestion", "directions", "vehicles"),
}
MAP_CATALOGS = ("lines", "districts", "buildings", "roads", "traffic")


def parser():
    root = Parser(prog="cmm", description="CSLModernMap · 读取城市地图，导出图片和离线网页",
                  epilog="""示例
  cmm info city.cmm
  cmm theme get modern --section labels.road
  cmm export city.cmm -o map.png --theme urban_white
  cmm export city.cmm -o bus.html --view transit

用 cmm export --help 查看导出选项。加 --json 获取机器可读帮助。""")
    root.option("--version", action="store_true", help="显示程序版本")
    commands = root.commands(dict(info="查看城市概况和可用数据", check="检查文件、记录和对象引用",
                                  list="查询资源和地图对象", theme="查看或另存主题", export="导出 PNG、HTML、城市发展 GIF 或 RMG 目录"))
    catalogs = commands["list"].commands(dict(themes="内置主题", fonts="可选字体", layers="可切换图层",
                                             lines="公共交通线路", districts="行政区", buildings="建筑",
                                             roads="道路分段", traffic="路况快照，按路段 ID 排列"))
    maps = [catalogs[name] for name in MAP_CATALOGS]
    for p in (commands["info"], commands["check"], *maps, commands["export"]):
        p.option("file", metavar="FILE", help="输入地图文件")
    for name, fields in FIELDS.items():
        p = commands["info"] if name == "info" else catalogs[name]
        p.option("--fields", metavar="FIELDS", help="逗号分隔字段 " + ", ".join(fields), meta={"fields": fields})
    for p in (commands["check"], catalogs["fonts"], *maps):
        p.option("--limit", type=int, default=20, meta={"minimum": 1, "maximum": 200}, help="每页 1–200 条，默认 20")
        p.option("--offset", type=int, default=0, meta={"minimum": 0}, help="跳过的记录数，默认 0")
    for p in (*maps, catalogs["fonts"]):
        p.option("--search", metavar="TEXT", help="按名称、类型或资源名搜索")
    for p in maps:
        p.option("--id", type=int, help="按对象 ID 精确查询")
    theme = commands["theme"].commands(dict(get="查看可编辑字段及当前值", save="另存为桌面端可用的 YAML 主题"))
    for p in theme.values():
        p.option("theme", metavar="THEME", help="内置主题 ID 或 YAML 文件路径")
    theme["get"].option("--section", metavar="PATH", help="仅列指定分组或字段，如 labels.road")
    theme["save"].option("-o", "--output", required=True, metavar="PATH", help="新主题文件 .yaml 或 .yml")
    export = commands["export"]
    catalogs["layers"].option("--view", choices=IMAGE_VIEWS, default="normal", help="要查询的视图")
    export.option("--view", choices=[*IMAGE_VIEWS, "rmg"], default="normal",
                  help="普通地图、公共交通图、立交拼图或 RMG 工程，默认 normal")
    export.epilog = """示例
  cmm export city.cmm -o map.png --size 2048 --hide building
  cmm export city.cmm -o bus.html --view transit --line 1 --quality fine
  cmm export city.cmm -o detail.png --random roads --seed 42
  cmm export city.cmm -o junctions.png --view interchanges --count 3
  cmm export city.cmm -o map.png --set "water.color=#80BDDF"
  cmm export city.cmm -o growth.gif --size 512 --duration-ms 3000
  cmm export city.cmm -o railway --view rmg

同一图层不能同时显示和隐藏。显示 poi 会启用 label，卫星影像与地形互斥。
用 --dry-run 检查范围和文件冲突，默认保留已有文件。"""
    export.option("-o", "--output", required=True, metavar="PATH", help="目标 .png、.html、.gif 文件或新的 RMG 目录")
    export.option("--theme", metavar="THEME", help="内置 ID 或 YAML 文件，默认 modern",
                  meta=dict(views=IMAGE_VIEWS, default="modern"))
    for p in (*theme.values(), export):
        p.option("--set", action="append", metavar="PATH=VALUE", help="覆盖主题字段，可重复。用 theme get 查询",
                 meta=dict(views=IMAGE_VIEWS) if p is export else None)
    profile = default_output_profile("normal_png")
    png = export.add_argument_group("单图尺寸（normal / transit）")
    html = export.add_argument_group("HTML 网页")
    export.option("--size", group=png, type=int, metavar="PX",
                  help=f"PNG 长边 {OUTPUT_SIZE_MIN}–{OUTPUT_SIZE_MAX} 像素，默认 {profile['size']}。GIF 默认 {GROWTH_GIF_DEFAULT_SIZE}",
                  meta=dict(views=MAP_VIEWS, formats=["png", "gif"], minimum=OUTPUT_SIZE_MIN,
                            maximum=OUTPUT_SIZE_MAX, default=profile["size"], gifChoices=GROWTH_GIF_SIZES,
                            gifDefault=GROWTH_GIF_DEFAULT_SIZE))
    export.option("--element-scale", group=png, type=float, metavar="N", help="PNG 元素倍率，默认随长边同比缩放",
                  meta=dict(views=MAP_VIEWS, formats=["png"], exclusiveMinimum=0))
    export.option("--quality", group=html, choices=HTML_QUALITY_PRESETS, help="画质，默认 standard",
                  meta=dict(views=MAP_VIEWS, formats=["html"], default=profile["htmlQuality"]))
    export.option("--rotate", type=int, choices=OUTPUT_ROTATIONS, help="顺时针旋转角度",
                  meta=dict(views=IMAGE_VIEWS, default=0))
    export.option("--watermark-text", metavar="TEXT", help="显示自定义水印，立交拼图除外",
                  meta=dict(views=MAP_VIEWS))
    region = export.add_argument_group("地图范围（normal / transit）")
    export.option("--bounds", group=region, type=float, nargs=4, metavar=("X0", "Z0", "X1", "Z1"),
                  help="世界坐标范围，单位米，默认全城", meta=dict(views=MAP_VIEWS, conflicts=["--random"]))
    export.option("--random", group=region, choices=SCENES, metavar="SCENE",
                  help="随机特写，可选 " + ", ".join(SCENES), meta=dict(views=MAP_VIEWS, conflicts=["--bounds"]))
    export.option("--seed", group=region, metavar="TEXT", help="复现 --random 的取景，省略时自动生成",
                  meta=dict(views=MAP_VIEWS, requires=["--random"]))
    export.option("--line", type=int, action="append", metavar="ID", help="transit 或 rmg 的线路 ID，可重复",
                  meta=dict(views=["transit", "rmg"]))
    transit = export.add_argument_group("公共交通图（--view transit）")
    export.option("--transit-types", group=transit, metavar="TYPES", help="逗号分隔的交通类型，如 Bus,Metro",
                  meta=dict(views=["transit"], values=list(TYPE_REGISTRY), separator=","))
    export.option("--transit-mask", group=transit, type=float, metavar="N", help="白色底图蒙版强度 0–1",
                  meta=dict(views=["transit"], minimum=0, maximum=1))
    mosaic = export.add_argument_group("立交拼图（--view interchanges，仅 PNG）")
    export.option("--count", group=mosaic, type=int, metavar="N", help="最多选取 1–24 处，默认 3",
                  meta=dict(views=["interchanges"], formats=["png"], minimum=1, maximum=24, default=3))
    export.option("--tile-size", group=mosaic, type=int, metavar="PX", help="单格边长 256–4096 像素，默认 1024",
                  meta=dict(views=["interchanges"], formats=["png"], minimum=256, maximum=4096, default=1024))
    growth = export.add_argument_group("城市发展（normal，GIF 长边可选 512、1024、2048）")
    for name, label in (("stage", "PNG 阶段"), ("start", "GIF 起点，默认 0"), ("end", "GIF 终点，默认 100")):
        export.option("--growth-" + name, group=growth, type=int, metavar="N", help=label + "（0–100）",
                      meta=dict(views=["normal"], formats=["png" if name == "stage" else "gif"], minimum=0, maximum=100))
    export.option("--duration-ms", group=growth, type=int, metavar="MS", help="GIF 时长 500–60000 毫秒，步长 100，默认 3000",
                  meta=dict(views=["normal"], formats=["gif"], minimum=500, maximum=60000, step=100, default=DEFAULT_PLAYBACK[2]))
    for key, label in (("show", "显示"), ("hide", "隐藏")):
        export.option("--" + key, action="append", metavar="ID", help=f"{label}图层，可重复。用 list layers 查询",
                      meta=dict(views=IMAGE_VIEWS, conflictsOnSameId="--hide" if key == "show" else "--show"))
    for p in (export, theme["save"]):
        p.option("--dry-run", action="store_true", help="只检查输入和目标，显示计划")
        p.option("--overwrite", action="store_true", help="允许替换已有文件，不覆盖目录",
                 meta=dict(views=IMAGE_VIEWS) if p is export else None)
    export.set_defaults(allowed_views=export.allowed_views)
    return root


def validate_export(args, root):
    for name, views in args.allowed_views.items():
        value = getattr(args, name)
        if args.view not in views and value is not None and value is not False:
            option = "--" + name.replace("_", "-")
            raise CliError(2, "OPTION_NOT_APPLICABLE", f"{option} 仅适用于 {' / '.join(views)}",
                           option=option, view=args.view, allowedViews=views)
    if args.view == "rmg":
        return
    if args.theme is None:
        args.theme = "modern"
    args.rotate = args.rotate or 0
    args.playback = None
    suffix = args.output.lower()
    if args.growth_stage is not None and not suffix.endswith(".png"):
        root.error("--growth-stage 仅适用于普通 PNG")
    playback = (args.growth_start, args.growth_end, args.duration_ms)
    if suffix.endswith(".gif"):
        if args.view != "normal" or args.size is not None and args.size not in GROWTH_GIF_SIZES:
            root.error("GIF 仅用于普通地图的城市发展，长边可选 512、1024 或 2048")
        args.playback = {key: value if value is not None else default for key, value, default
                         in zip(("start", "end", "durationMs"), playback, DEFAULT_PLAYBACK)}
    elif any(v is not None for v in playback):
        root.error("--growth-start、--growth-end、--duration-ms 仅适用于 GIF")
    try:
        if args.playback:
            args.growth_stage = validate_playback(args.playback)[0]
        elif args.growth_stage is not None:
            validate_stage(args.growth_stage)
    except ValueError as exc:
        root.error(str(exc))
    if args.element_scale is not None and (not math.isfinite(args.element_scale) or args.element_scale <= 0):
        root.error("--element-scale 必须是有限正数")
    if args.size is not None and not OUTPUT_SIZE_MIN <= args.size <= OUTPUT_SIZE_MAX:
        raise CliError(2, "INVALID_SIZE", f"--size 必须在 {OUTPUT_SIZE_MIN}–{OUTPUT_SIZE_MAX} 之间",
                       option="--size", minimum=OUTPUT_SIZE_MIN, maximum=OUTPUT_SIZE_MAX)
    if args.random and args.bounds:
        root.error("--random 与 --bounds 只能选一个")
    if args.seed is not None and (not args.random or not args.seed.strip()):
        root.error("--seed 需要 --random 和非空种子")
    if args.watermark_text is not None:
        args.watermark_text = args.watermark_text.strip()
        if not args.watermark_text:
            root.error("--watermark-text 不能为空")
        if "watermark" in (args.hide or ()):
            raise CliError(2, "LAYER_CONFLICT", "--watermark-text 与 --hide watermark 冲突")
    if args.transit_mask is not None and not 0 <= args.transit_mask <= 1:
        root.error("--transit-mask 必须在 0–1 之间")
    if args.transit_types is not None:
        types = [normalize_type(key.strip()) for key in args.transit_types.split(",")]
        if None in types:
            raise CliError(2, "UNKNOWN_TRANSIT_TYPE", "交通类型无效，用 cmm list lines 查看地图中的类型",
                           option="--transit-types", value=args.transit_types, allowed=list(TYPE_REGISTRY))
        args.transit_types = list(dict.fromkeys(types))
    if args.count is not None and not 1 <= args.count <= 24:
        root.error("--count 必须在 1–24 之间")
    if args.tile_size is not None and not 256 <= args.tile_size <= 4096:
        root.error("--tile-size 必须在 256–4096 之间")


def parse(argv):
    root = parser()
    if not argv or argv == ["--json"]:
        raise HelpRequested(root)
    args = root.parse_args(argv)
    if args.version:
        if args.command:
            root.error("--version 只能单独使用")
        return args
    if not args.command or args.command in {"list", "theme"} and not args.catalog:
        root.error("请指定命令，用 --help 查看用法")
    if hasattr(args, "limit") and (args.offset < 0 or not 1 <= args.limit <= 200):
        root.error("--offset 不能为负数，--limit 必须在 1–200 之间")
    if hasattr(args, "fields"):
        key = args.catalog if args.command == "list" else "info"
        allowed = FIELDS[key]
        if args.fields is None:
            args.fields = {"lines": allowed[:4], "info": allowed[:-1]}.get(key, allowed)
        else:
            args.fields = list(dict.fromkeys(f.strip() for f in args.fields.split(",")))
            if not set(args.fields) <= set(allowed):
                raise CliError(2, "UNKNOWN_FIELD", "存在不支持的字段", option="--fields", allowed=allowed)
    if args.command == "export":
        validate_export(args, root)
    return args
