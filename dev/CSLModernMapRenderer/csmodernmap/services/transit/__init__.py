"""交通派生服务和模型构建入口。"""

from .color import effective_color, resolve_auto_colors
from .facility import match_facilities
from .geometry import GeometryResult, WorldPoint, resolve_route_geometry
from .grouping import NormalizedTransit, build_line_groups, normalize_transit
from .loop import effective_sequence, is_loop_route
from .model import TransitSelection, build_transit_model
from .visibility import build_visibility

__all__ = [
    "NormalizedTransit", "normalize_transit", "build_line_groups",
    "GeometryResult", "WorldPoint", "resolve_route_geometry",
    "effective_sequence", "is_loop_route", "resolve_auto_colors", "effective_color",
    "build_visibility", "build_transit_model", "TransitSelection", "match_facilities",
]
