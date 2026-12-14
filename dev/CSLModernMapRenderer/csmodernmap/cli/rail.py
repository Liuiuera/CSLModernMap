"""从地图生成 RMG 文件夹，所有文件写完后再交付。"""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from ..external_edit import ExportSnapshot, ExternalExportRequest, export_rmg
from ..external_edit.rmg import RAIL_KINDS, prepare_rmg
from .arguments import CliError


def export_rail(session, args, target, warnings):
    lines = {line.id: line.kind.value for line in session.document.transit_lines}
    ids = sorted(set(args.line or ()))
    missing = sorted(set(ids) - lines.keys())
    if missing:
        raise CliError(3, "LINE_NOT_FOUND", f"找不到线路 {missing}", lineIds=missing)
    invalid = [key for key in ids if lines[key] not in RAIL_KINDS]
    if invalid:
        raise CliError(2, "LINE_TYPE_CONFLICT", f"RMG 不支持这些线路 {invalid}", lineIds=invalid)
    if not RAIL_KINDS.intersection(lines.values()):
        raise CliError(3, "FEATURE_UNAVAILABLE", "该地图没有地铁、火车或单轨线路", feature="rmg")
    snapshot = ExportSnapshot.capture(session)
    request = ExternalExportRequest(target, line_ids=ids or None)
    projects, skipped = prepare_rmg(snapshot, request)
    warnings.extend(skipped)
    if not projects:
        raise CliError(3, "FEATURE_UNAVAILABLE", "没有拓扑可导出的轨道线路，请查看 warnings", feature="rmg")
    data = dict(status="planned", target=str(target), format="rmg", view="rmg",
                lineIds=[row["line_id"] for row, _ in projects], skippedLineCount=len(skipped),
                files=[row["file"] for row, _ in projects] + ["manifest.json"])
    if not args.dry_run:
        target.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".csl-rmg-", dir=target.parent) as folder:
            staged = replace(request, output_root=Path(folder))
            result = export_rmg(snapshot, staged, prepared=(projects, skipped))
            size = sum(path.stat().st_size for path in result.files)
            if target.exists() or target.is_symlink():
                raise FileExistsError(str(target))
            result.directory.rename(target)
            data.update(status="written", bytes=size)
    return data
