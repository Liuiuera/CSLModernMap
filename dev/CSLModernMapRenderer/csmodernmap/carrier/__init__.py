"""轨道客运示意图与公交地理走廊入口。"""

from .bus_corridors import build_bus_corridors
from .bus_ordering import order_corridors
from .rail_graph import KINDS
from .rail_layout import build_rail_layout

__all__ = ["build_bus_corridors", "order_corridors", "build_rail_layout", "supports_rail_layout"]


def supports_rail_layout(lines):
    return bool(lines) and all(line.type.upper() in KINDS for line in lines)
