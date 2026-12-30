"""将命令行选项应用到独立会话，预检和执行共用导出快照。"""
from contextlib import closing
from pathlib import Path
import secrets
import threading

from ..city_growth import GROWTH_LAYERS, GrowthParameterError
from ..cmm import DocumentSession
from ..cmm.file_format import file_warnings
from ..engine import exports, file_export, file_jobs
from ..engine.output import GrowthUnavailable, Output, format_capabilities
from ..engine.theme_catalog import PRESET_LABELS
from ..engine.transit_data import line_types_by_id
from ..export import export_png
from ..output_profiles import OUTPUT_SIZE_MAX, OUTPUT_SIZE_MIN, OutputProfileValidationError, OutputSizeError
from ..ui_contracts import ContextMode, ExportRequest, RenderRegion
from ..web_export_v2 import ViewerAssetsError, viewer_assets
from .arguments import CliError
from .queries import backend_for, check_target, has_traffic, layers, read_map
from .themes import apply_theme


def output_options(args, context, fmt):
    if args.view == "interchanges":
        if fmt != "PNG":
            raise CliError(2, "INVALID_FORMAT", "立交拼图仅支持 .png 输出", option="--output")
        return dict(top_count=args.count, tile_size=args.tile_size), None
    capabilities = format_capabilities(context, growth=args.growth_stage is not None or fmt == "GIF")
    if fmt not in capabilities:
        raise CliError(2, "INVALID_FORMAT", "此视图支持 " + "、".join(capabilities), option="--output")
    result = {}
    for name, field in (("size", "size"), ("element_scale", "elementScale"), ("quality", "htmlQuality")):
        value = getattr(args, name)
        if value is None:
            continue
        if field not in capabilities[fmt]["outputFields"]:
            option = "--" + name.replace("_", "-")
            allowed = [key.lower() for key, spec in capabilities.items() if field in spec["outputFields"]]
            raise CliError(2, "OPTION_NOT_APPLICABLE", f"{fmt} 导出不接受 {option}，请移除该参数",
                           option=option, format=fmt.lower(), allowedFormats=allowed)
        result[field] = value
    return result, capabilities[fmt]


def configure_layers(backend, args):
    show, hide = set(args.show or ()), set(args.hide or ())
    if args.watermark_text:
        backend.watermark_text = args.watermark_text
        show.add("watermark")
    if show & hide or "poi" in show and "label" in hide or {"terrain", "satellite"} <= show:
        raise CliError(2, "LAYER_CONFLICT", "图层开关冲突。地点图标需要标注，卫星影像与地形互斥。",
                       show=sorted(show), hide=sorted(hide))
    keys = {layer.key: layer.settings_key for layer in layers(args.view)}
    unknown = (show | hide) - keys.keys()
    if unknown:
        raise CliError(2, "UNKNOWN_LAYER", f"{args.view} 视图不支持图层 {', '.join(sorted(unknown))}",
                       layers=sorted(unknown), allowed=sorted(keys))
    if args.view == "interchanges":
        if "label" in hide:
            hide.add("poi")
        show.update(keys.keys() - hide)
    if "traffic" in show and not has_traffic(backend.document):
        raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有路况数据", feature="traffic")
    if "satellite" in show:
        from ..satellite_image import COVERING_LAYERS

        if backend.document._satellite_info is None:
            raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有卫星影像", feature="satellite")
        hide.update(set(COVERING_LAYERS) - show)
    if "poi" in show or "poi" in hide:
        visibility = backend.poi_visibility_snapshot()
        visibility["icons"] = dict.fromkeys(visibility["icons"], "poi" in show)
        backend.set_poi_visibility_snapshot(visibility)
        if "poi" in show:
            show.add("label")
    for key, setting in keys.items():
        if key in show or key in hide:
            # 桌面端的卫星开关会立即解码影像，CLI 延至实际导出时读取。
            if key == "satellite":
                backend.layer_visibility[setting] = key in show
            elif key != "poi":
                backend.set_layer_visibility(setting, key in show)


def select_lines(backend, args, warnings):
    types = line_types_by_id(backend.document)
    ids = sorted(set(args.line or ()))
    missing = [key for key in ids if key not in types]
    if missing:
        raise CliError(3, "LINE_NOT_FOUND", f"找不到线路 {missing}", lineIds=missing)
    if not types:
        raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有可显示的公共交通线路", feature="transit")
    if args.view != "transit":
        return
    selected = set(types.values())
    excluded = [key for key in ids if args.transit_types and types[key] not in args.transit_types]
    if excluded:
        raise CliError(2, "LINE_TYPE_CONFLICT", f"线路 {excluded} 不属于指定的交通类型", lineIds=excluded)
    if args.transit_types:
        missing = sorted(set(args.transit_types) - selected)
        selected.intersection_update(args.transit_types)
        if not selected:
            raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有所选类型的线路",
                           feature="transit", transitTypes=missing, available=sorted(set(types.values())))
        if missing:
            warnings.append(f"地图中没有这些类型的线路，已跳过 {', '.join(missing)}。")
    options = {}
    if ids:
        options["line_ids"] = ids
        selected = {types[key] for key in ids}
    if args.transit_mask is not None:
        options["transit_mask"] = args.transit_mask
    if ids or args.transit_types:
        options["types"] = sorted(selected)
    if options:
        backend.update_transit_options(False, options)


def check_viewer():
    from .._paths import resource_dir
    viewer_assets(resource_dir("viewer") / "dist")


def capture(backend, args, target, context, fmt, options, capability, warnings):
    if context == ContextMode.TRANSIT or "transit" in (args.show or ()):
        select_lines(backend, args, warnings)
    output = Output(backend, lambda: 0, None)
    region = None
    if args.bounds:
        try:
            selection = RenderRegion(tuple(args.bounds), "custom")
            region = output.normalize_region(selection)
        except ValueError as exc:
            raise CliError(2, "INVALID_BOUNDS", f"无效的地图范围。{exc}", option="--bounds") from exc
        if region.bounds != selection.bounds:
            warnings.append("选区超出地图，已裁剪到地图范围内。")
    elif args.random:
        args.seed = args.seed or secrets.token_hex(8)
        bounds = backend.pick_random_preview_region(scene=args.random, seed=args.seed, require_features=True)
        if bounds is None:
            raise CliError(3, "FEATURE_UNAVAILABLE", f"没有可用于 {args.random} 特写的区域",
                           feature="random", scene=args.random)
        region = output.normalize_region(RenderRegion(bounds, "random_spot"))
    request = ExportRequest(format=fmt, target=target, region=region, context=context, auto_open=False)
    params = dict(output=options, growthStage=args.growth_stage, growthPlayback=args.playback)
    request = output.capture_request(request, params, capability=capability, prepare_satellite=not args.dry_run)
    if request.render_snapshot.get("growthStage", 100) < 100:
        invalid = set(args.show or ()) - GROWTH_LAYERS
        if invalid:
            raise CliError(2, "OPTION_NOT_APPLICABLE", "城市发展阶段不支持这些图层", layers=sorted(invalid))
    return request


def plan(request, args):
    job = request.render_snapshot
    profile = job["output_profile"]
    view = request.context.value
    data = dict(status="planned", target=request.target, format=request.format.lower(), view=view,
                theme=args.theme, bounds=job["region"], rotation=profile["rotation"],
                layers=[item.key for item in layers(view) if request.layer_snapshot.get(item.settings_key, False)])
    if request.context == ContextMode.TRANSIT:
        opts = job["view"]["options"] if request.format == "HTML" else job["opts"]
        data.update(lineIds=opts.get("line_ids"), transitTypes=opts["types"], transitMask=opts["transit_mask"])
    if args.random:
        data.update(scene=args.random, seed=args.seed)
    if args.watermark_text:
        data["watermarkText"] = args.watermark_text
    if request.format == "GIF":
        start, end, duration = job["growthPlayback"]
        data.update(growthStart=start, growthEnd=end, durationMs=duration)
    elif "growthStage" in job:
        data["growthStage"] = job["growthStage"]
    if request.format in ("PNG", "GIF"):
        width, height = job["output_size"]
        data.update(width=width, height=height, elementScale=profile["elementScale"], aa=profile["aa"])
    else:
        data["quality"] = profile["htmlQuality"]
    return data


def write_image(backend, job, target, overwrite, warnings):
    task = file_jobs.image_job(job, target, backend.session, None, {}, threading.Event(), None, export_png, preview=False)
    size, stats = task.run_sync(overwrite=overwrite)
    warnings.extend(exports.result_warnings(stats))
    return size


def write(backend, request, overwrite, warnings, *, include_paired_theme=True):
    if request.format in ("PNG", "GIF"):
        return write_image(backend, request.render_snapshot, request.target, overwrite, warnings)
    task = file_jobs.web_job(None, {}, threading.Event(), None,
                             **file_export.web_job_inputs(backend, request, include_paired_theme=include_paired_theme))
    size, roads = task.run_sync(overwrite=overwrite)
    warnings.extend(exports.result_warnings({}, road_order=roads))
    return size


def export_interchanges(backend, args, target, options, warnings):
    from ..interchanges import mosaic_layout

    visibility = backend.map_layer_visibility()
    enabled = [item for item in layers(args.view) if visibility[item.settings_key]]
    job = file_export.interchange_job_inputs(backend, dict(options, layers=[item.settings_key for item in enabled]))
    layout = job["request"]
    items = layout.select(backend.session.document)
    if not items:
        raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有可识别的高速立交", feature="interchanges")
    cols, (width, height) = mosaic_layout(len(items), (layout.tile_size, layout.tile_size), layout.cols)
    data = dict(status="planned", target=str(target), format="png", view=args.view, theme=args.theme,
                rotation=job["ui"]["rotation"], layers=[item.key for item in enabled], count=len(items),
                tileSize=layout.tile_size, columns=cols, width=width, height=height,
                regions=[item["region"] for item in items])
    if not args.dry_run:
        job["interchanges"] = items
        data.update(status="written", bytes=write_image(backend, job, target, args.overwrite, warnings))
    return data


def export_map(args, warnings):
    target = Path(args.output).absolute()
    context = ContextMode.TRANSIT if args.view == "transit" else ContextMode.NORMAL
    rmg = args.view == "rmg"
    fmt = "RMG" if rmg else target.suffix[1:].upper()
    if not rmg:
        options, capability = output_options(args, context, fmt)
    try:
        inputs = [Path(args.file)]
        if args.theme and Path(args.theme).suffix.lower() in {".yaml", ".yml"}:
            inputs.append(Path(args.theme))
        check_target(target, inputs, args.overwrite)
        if fmt == "HTML" and args.dry_run:
            check_viewer()
        document = read_map(args.file)
        warnings.extend(file_warnings(document))
        warnings.extend(exports.source_warnings(document, include_read_info=False))
        session = DocumentSession(document)
        if rmg:
            from .rail import export_rail
            return export_rail(session, args, target, warnings)
        with closing(backend_for(session)) as backend:
            theme, changes, _ = apply_theme(args)
            if args.theme in PRESET_LABELS:
                backend.theme_stem = args.theme
            backend.style_overrides[backend.theme_stem] = theme
            backend.set_rotation(args.rotate, persist=False)
            configure_layers(backend, args)
            if args.view == "interchanges":
                data = export_interchanges(backend, args, target, options, warnings)
            else:
                request = capture(backend, args, target, context, fmt, options, capability, warnings)
                data = plan(request, args)
                if not args.dry_run:
                    data.update(status="written", bytes=write(backend, request, args.overwrite, warnings,
                                                              include_paired_theme=args.theme in PRESET_LABELS))
            if changes:
                data["themeOverrides"] = changes
            return data
    except ViewerAssetsError as exc:
        raise CliError(5, "VIEWER_ASSETS_MISSING", f"网页资源不完整。{exc}") from exc
    except OutputSizeError as exc:
        raise CliError(2, "INVALID_SIZE", str(exc), option="--size",
                       minimum=OUTPUT_SIZE_MIN, maximum=OUTPUT_SIZE_MAX) from exc
    except (GrowthParameterError, OutputProfileValidationError) as exc:
        raise CliError(2, "INVALID_ARGUMENT", str(exc)) from exc
    except GrowthUnavailable as exc:
        raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有可用的建设顺序数据", feature="growth") from exc
    except FileExistsError as exc:
        raise CliError(4, "OUTPUT_EXISTS", f"目标已存在，请更换路径或明确指定 --overwrite。{target}",
                       path=str(target)) from exc
    except OSError as exc:
        raise CliError(4, "OUTPUT_WRITE_FAILED", f"无法写入 {target}。{exc}", path=str(target)) from exc
    except (ValueError, RuntimeError, MemoryError) as exc:
        raise CliError(5, "RENDER_FAILED", f"{fmt} 导出失败。{exc or type(exc).__name__}") from exc
