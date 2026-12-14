"""地图文件边界的格式与版本检查，不受模型 validate 开关影响。"""
from __future__ import annotations

import re
from collections import Counter

from ..i18n import tr

CMM_ARCHIVE_VERSIONS = ("cmm1.1", "cmm1.2")
CMM_VERSIONS = ("cmm-v1", *CMM_ARCHIVE_VERSIONS)

CITY_KINDS = {
    "nodes": "node", "networks": "network", "buildings": "building",
    "districts": "district", "stops": "stop", "transit_lines": "line",
    "routes": "route", "forests": "forest", "procedural_objects": "procedural_object",
    "issues": "issue",
}
DERIVED_KINDS = {
    "stations": "station", "pois": "poi",
    "facility_groups": "facility_group", "labels": "label", "water_bodies": "water_body",
}


class MapFileError(ValueError):
    def __init__(self, code: str, **values):
        self.code = code
        super().__init__(tr("gui.file." + code, **values))


def check_version(value, *, format: str, supported: str, pattern: str) -> None:
    if value is None or value == "":
        raise MapFileError("missing_version", format=format)
    if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
        raise MapFileError("invalid_version", format=format)
    if value == supported:
        return
    actual = tuple(int(part) for part in re.findall(r"\d+", value))
    current = tuple(int(part) for part in re.findall(r"\d+", supported))
    raise MapFileError("old_version" if actual < current else "unsupported_version",
                       format=format, version=value, supported=supported)


def check_cmm_version(raw, *, archived: bool = False) -> None:
    if not isinstance(raw, dict) or ("schema_version" not in raw and "metadata" not in raw):
        raise MapFileError("invalid_cmm")
    if raw.get("schema_version") not in (CMM_ARCHIVE_VERSIONS if archived else CMM_VERSIONS):
        check_version(raw.get("schema_version"), format="CMM", supported=CMM_ARCHIVE_VERSIONS[-1],
                      pattern=r"(?:cmm-v[0-9]+|cmm[0-9]+\.[0-9]+)")


def check_cmm(raw, *, recover_records: bool = False, archived: bool = False) -> None:
    check_cmm_version(raw, archived=archived)
    # 空城市允许空数组；配置文件或错误的顶层结构不能被默认值变成空地图。
    metadata = raw.get("metadata")
    if not isinstance(metadata, dict) or not isinstance(metadata.get("origin"), dict):
        raise MapFileError("invalid_cmm")
    for key in CITY_KINDS:
        if key in raw and (not isinstance(raw[key], list)
                           or (not recover_records and any(not isinstance(item, dict) for item in raw[key]))):
            raise MapFileError("invalid_cmm")
    for key in ("terrain", "derived", "extensions"):
        if key in raw and not isinstance(raw[key], dict):
            raise MapFileError("invalid_cmm")
    derived = raw.get("derived", {})
    for key in DERIVED_KINDS:
        if key in derived and not isinstance(derived[key], list):
            raise MapFileError("invalid_cmm")


def check_cslmap(root) -> str:
    if root.tag != "CSLExportXML" or not any(child.tag in {
            "City", "Nodes", "Segments", "Buildings", "Terrains", "Transports"
    } for child in root):
        raise MapFileError("invalid_xml")
    version = (root.get("version") or "").strip()
    # 历史 XML 允许省略版本；保留读取能力，但不再宣称它是 4.1。
    if not version:
        return "MISSING_XML_VERSION"
    check_version(version, format="CSLMap",
                  supported="4.1", pattern=r"[0-9]+\.[0-9]+")
    return "LEGACY_XML_FORMAT"


def file_warnings(document) -> list[str]:
    return read_information(document, include_format=True)


def read_information(document, *, include_format=False) -> list[str]:
    counts = Counter(issue.code for issue in document.issues)
    messages = []
    if include_format:
        keys = {"LEGACY_XML_FORMAT": "legacy_xml", "MISSING_XML_VERSION": "unversioned_xml"}
        messages.extend(tr("gui.file." + keys[code]) for code in counts if code in keys)
    if counts["READ_SATELLITE_SKIPPED"] or counts["SATELLITE_CAPTURE_FAILED"]:
        messages.append(tr("gui.file.satellite_skipped"))
    skipped = counts["READ_RECORD_SKIPPED"] + counts["READ_EDITS_SKIPPED"]
    if skipped:
        messages.append(tr("gui.file.records_skipped", count=skipped))
    if counts["READ_DEPENDENCY_SKIPPED"]:
        messages.append(tr("gui.file.dependencies_skipped", count=counts["READ_DEPENDENCY_SKIPPED"]))
    return messages
