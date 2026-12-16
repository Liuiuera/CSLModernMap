"""对外只返回地图摘要和显式请求的明细。"""
from collections import Counter
from contextlib import closing
from pathlib import Path

from ..cmm import DocumentSession, load_document
from ..cmm.file_format import MapFileError
from ..engine import document as documents
from ..engine.theme_catalog import THEME_CHOICES
from ..engine.transit_data import supported_lines
from ..export_region import document_bounds
from ..i18n import tr
from ..layers.registry import layer_directory
from ..map_extent import document_city_bounds
from ..traffic import ensure_snapshot
from .arguments import MAP_CATALOGS, CliError


def check_target(target, inputs, overwrite):
    if target.is_file() and any(path.is_file() and target.samefile(path) for path in inputs):
        raise CliError(4, "INPUT_IS_OUTPUT", "输出不能替换输入文件", path=str(target))
    if target.is_symlink() or target.exists() and not target.is_file():
        raise CliError(4, "INVALID_TARGET", f"目标必须是普通文件 {target}", path=str(target))
    if target.exists() and not overwrite:
        raise FileExistsError(str(target))
    for parent in target.parents:
        if parent.exists():
            if not parent.is_dir():
                raise NotADirectoryError(str(parent))
            break


def read_map(filename, *, validate=False):
    path = Path(filename)
    if not path.is_file():
        raise CliError(3, "INPUT_NOT_FOUND", f"找不到地图文件 {filename}", path=filename)
    try:
        return load_document(path, validate=validate)
    except (OSError, ValueError) as exc:
        details = {"reason": exc.code} if isinstance(exc, MapFileError) else {}
        raise CliError(3, "INVALID_MAP", str(exc), path=filename, **details) from exc


def page(rows, args):
    end = args.offset + args.limit
    return dict(items=rows[args.offset:end], total=len(rows), nextOffset=end if end < len(rows) else None)


def check(document, args):
    counts = Counter(item.severity for item in document.issues)
    data = page(document.issues, args)
    data["items"] = [item.to_dict() for item in data["items"]]
    data["severity"] = dict(counts)
    data["codes"] = dict(Counter(item.code for item in document.issues))
    return data


def has_traffic(document):
    snapshot = ensure_snapshot(document.traffic)
    return bool(snapshot and snapshot.segments)


def statistics(document):
    snapshot = ensure_snapshot(document.traffic)
    return dict(roadLevels=Counter(item.source_level or "unknown" for item in document.networks if item.is_road),
                buildingServices=Counter(item.service or "unknown" for item in document.buildings),
                transitTypes=Counter(kind for _, kind in supported_lines(document)),
                trafficSegments=len(snapshot.segments) if snapshot else 0,
                trafficLights=len(snapshot.lights) if snapshot else 0)


def info(document, fields):
    meta = document.metadata
    legacy = any(i.code in {"LEGACY_XML_FORMAT", "MISSING_XML_VERSION"} for i in document.issues)
    data = dict(name=document.city_name or None, game=meta.origin.game or None,
                version="legacy-xml" if legacy else document.schema_version, exportedAt=meta.exported_at or None)
    if "counts" in fields:
        data["counts"] = {name: len(getattr(document, name)) for name in
                          ("nodes", "networks", "buildings", "districts", "transit_lines", "stops", "routes")}
    if "bounds" in fields:
        data["bounds"] = document_city_bounds(document)
    if "worldBounds" in fields:
        data["worldBounds"] = document_bounds(document)
    if "features" in fields:
        from ..city_growth import GrowthIndex

        data["features"] = dict(satellite=document._satellite_info is not None,
                                traffic=has_traffic(document), growth=GrowthIndex.build(document).available)
    if "stats" in fields:
        data["stats"] = statistics(document)
    return {key: data[key] for key in fields}


def backend_for(session=None):
    from ..guir_backend import GuirBackend

    backend = GuirBackend(None, persistent=False)
    if session is not None:
        document = session.document
        documents.set_session(backend, document.metadata.source_path, session, documents.city_info(document))
        backend.reset_region_selection()
    return backend


def layers(view):
    for item in layer_directory():
        if view == "interchanges" and item.key not in {"terrain", "water", "road", "building", "poi", "label"}:
            continue
        # 交通视图自行绘制线路、站点和文字，不使用普通地图的这几个开关。
        if view == "transit" and item.key in {"satellite", "transit", "label", "poi"}:
            continue
        yield item


def layer_rows(view):
    if view == "interchanges":
        return [dict(id=item.key, name=tr(item.title), default=True, formats=["png"]) for item in layers(view)]
    with closing(backend_for()) as backend:
        visibility = backend.map_layer_visibility() if view == "normal" else backend.layer_visibility
        return [dict(id=item.key, name=tr(item.title), default=visibility[item.settings_key],
                     formats=["png", "html"]) for item in layers(view)]


def matching_page(rows, args):
    needle = (args.search or "").strip().casefold()
    ident = getattr(args, "id", None)
    items = []
    total = 0
    for row in rows:
        if ident is not None and row["id"] != ident:
            continue
        if needle and not any(needle in v.casefold() for v in row.values() if isinstance(v, str)):
            continue
        if args.offset <= total < args.offset + args.limit:
            items.append(row)
        total += 1
    end = args.offset + args.limit
    return dict(items=items, total=total, nextOffset=end if end < total else None)


def lines(document, args):
    rows = [dict(id=line.id, name=line.name, type=kind, color=line.user_color)
            for line, kind in supported_lines(document)]
    rows.sort(key=lambda row: (row["type"], row["name"].casefold(), row["id"]))
    data = matching_page(rows, args)
    if "length_m" in args.fields and data["items"]:
        from ..engine.transit_data import build_line_catalog
        ids = {row["id"] for row in data["items"]}
        lengths = {row["id"]: row["length_m"]
                   for row in build_line_catalog(DocumentSession(document), line_ids=ids)}
        for row in data["items"]:
            row["length_m"] = lengths.get(row["id"])
    if "stops" in args.fields:
        for row in data["items"]:
            row["stops"] = len(document.stops_of_line(row["id"]))
    return data


def object_rows(document, args):
    if args.catalog == "fonts":
        from ..fonts import FontPicker
        for option in FontPicker().options:
            yield dict(id=option["value"], name=option["label"])
    elif args.catalog == "districts":
        from ..engine.selection import region_catalog
        yield from region_catalog(document)["districts"]
    elif args.catalog == "buildings":
        from ..building_categories import building_categories
        categories = building_categories(document) if args.search or "category" in args.fields else {}
        for item in sorted(document.buildings, key=lambda b: b.id):
            yield dict(id=item.id, name=item.display_name.text, category=categories.get(item.id),
                       service=item.service, asset=item.name, parentId=item.parent_id)
    elif args.catalog == "roads":
        for item in sorted((s for s in document.networks if s.is_road), key=lambda s: s.id):
            yield {"id": item.id, "name": item.display_name or item.game_name, "level": item.source_level,
                   "mode": item.mode.value, "width_m": item.width, "asset": item.name, "class": item.kind.value,
                   "startId": item.start_id, "endId": item.end_id}
    elif args.catalog == "traffic":
        snapshot = ensure_snapshot(document.traffic)
        if snapshot:
            for segment in sorted(snapshot.segments, key=lambda s: s.segment_id):
                stats = segment.seg_stats
                congestion = stats.weighted_avg_congestion
                yield dict(id=segment.segment_id, name=segment.road_name, vehicles=stats.total_vehicles,
                           congestion=congestion if 0 <= congestion <= 1 else None,
                           directions=segment.directional_congestion() if "directions" in args.fields else {})


def catalog(args, document):
    if args.catalog == "lines":
        data = lines(document, args)
    elif args.catalog in MAP_CATALOGS or args.catalog == "fonts":
        data = matching_page(object_rows(document, args), args)
    else:
        rows = (layer_rows(args.view) if args.catalog == "layers" else
                [dict(id=key, name=tr(label)) for label, key in THEME_CHOICES])
        data = dict(items=rows, total=len(rows), nextOffset=None)
    data["items"] = [{k: row[k] for k in args.fields} for row in data["items"]]
    return data
