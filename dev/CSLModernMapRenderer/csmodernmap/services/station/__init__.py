"""公开站点分组与派生服务。"""

from .grouping import group_stations, is_transfer_station
from .sidecar import (
    EDIT_KINDS,
    SCHEMA_SCOPE,
    SCHEMA_VERSION,
    StationFix,
    StationFixApplication,
    StationSidecar,
    StationSidecarError,
    StationSidecarIssue,
    apply_station_fixes,
    load_station_sidecar,
    load_station_sidecar_if_present,
    merge_params_with_sidecar,
    parse_station_sidecar,
    resolve_station_sidecar_path,
    station_sidecar_to_json,
    validate_station_invariants,
    validate_station_sidecar,
)


__all__ = [
    "group_stations", "is_transfer_station",
    "EDIT_KINDS", "SCHEMA_SCOPE", "SCHEMA_VERSION", "StationFix",
    "StationFixApplication", "StationSidecar", "StationSidecarError",
    "StationSidecarIssue", "apply_station_fixes",
    "load_station_sidecar", "load_station_sidecar_if_present",
    "merge_params_with_sidecar", "parse_station_sidecar",
    "resolve_station_sidecar_path", "station_sidecar_to_json",
    "validate_station_invariants", "validate_station_sidecar",
]
