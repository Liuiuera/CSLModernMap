"""公共交通类型、站名解析和线路配色。

类型映射参考 CSLMapView 的 TransportInfo.cs，配色参考 AutoTransportColoring.cs。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .data import MapData
from .building_names import is_unresolved_building_name

# ---------------------------------------------------------------------------
# 类型注册表
# ---------------------------------------------------------------------------
# 轨道标志：data.build_track_graph(kinds) 用的轨道段标志；None = 无轨道图（示意型）。
# line_network：该类型停靠线段网络段名的关键词（Path 链重建匹配 seg.name，小写）。
# chain_preferred：轨道型线路优先用 Path 链（实际行驶路线，精确且天然闭合环线）；
#                 链缺失时回退轨道 BFS。
# schematic_fallback：允许回退"站点直连示意图"（Bus/Ferry 等无轨道图类型用）。
_TRACK_FLAGS = {
    "Metro": "metro",
    "Train": "rail",
    "Tram": "tram",
    "Monorail": "monorail",
    "CableCar": "cablecar",
}

# 站点合并用的 Node.SubService 关键词（按类型）
_STATION_SUBSRV = {
    "Bus": ("PublicTransportBus", "PublicTransportTrolleybus"),
    "Trolleybus": ("PublicTransportBus", "PublicTransportTrolleybus"),
    "Tram": ("PublicTransportTram",),
    "Metro": ("PublicTransportMetro",),
    "Train": ("PublicTransportTrain",),
    "Monorail": ("PublicTransportMonorail",),
    "CableCar": ("PublicTransportCableCar",),
    "Ship": ("PublicTransportShip",),
    "Ferry": ("PublicTransportShip",),
    "Airplane": ("PublicTransportPlane", "PublicTransportBlimp"),
    "Helicopter": ("PublicTransportHelicopter",),
}

_STATION_ICLS_KEYWORDS = (
    "metro", "train", "station", "monorail", "tram", "cablecar",
    # 机场 DLC 的一体化地铁站常把玩家名称保存在紧邻站台的航站楼
    # （Airplane Facility）上，而不是 Stop.name / Metro Facility 上。
    # station_building_name 仍要求建筑有实际显示名且位于 90m 内，
    # 因而不会把无名机坪或远处机场设施误当作普通站名。
    "airplane facility",
)


def _named_station_buildings(mapdata):
    """按原建筑顺序返回有实际名称的车站候选及中心。"""
    is_cs1 = getattr(mapdata, "game", "").lower() == "cs1"
    for building in mapdata.buildings:
        name = (building.custom_name or "").strip()
        source = "custom" if name else ""
        if not name:
            display = getattr(building, "display_name", "")
            name = str(getattr(display, "text", display) or "").strip()
            source = str(getattr(display, "source", "") or
                         getattr(building, "name_source", "") or "game")
        if not name:
            continue
        if is_cs1 and is_unresolved_building_name(name, source):
            continue
        icls = (building.icls or "").lower()
        if not any(keyword in icls for keyword in _STATION_ICLS_KEYWORDS):
            continue
        if not building.points:
            continue
        cx = sum(point.x for point in building.points) / len(building.points)
        cz = sum(point.z for point in building.points) / len(building.points)
        yield cx, cz, name, source if source in {"custom", "game"} else "game"


def station_building_display_name(mapdata: MapData, node_id: int,
                                  max_distance: float = 90.0) -> tuple[str, str]:
    """返回邻近车站建筑的实际显示名及其来源。"""
    node = mapdata.node(node_id)
    if node is None:
        return "", "empty"
    best_name = ""
    best_source = "empty"
    best_distance = float(max_distance)
    for cx, cz, name, source in _named_station_buildings(mapdata):
        distance = math.hypot(cx - node.pos.x, cz - node.pos.z)
        if distance < best_distance:
            best_distance = distance
            best_name = name
            best_source = source
    return best_name, best_source


def station_building_name(mapdata: MapData, node_id: int,
                          max_distance: float = 90.0) -> str:
    """兼容旧调用：仅返回邻近车站建筑的实际显示文本。"""
    return station_building_display_name(mapdata, node_id, max_distance)[0]


@dataclass(frozen=True)
class TransitLineType:
    """交通线路类型定义（类型注册表条目）。"""

    key: str                     # 注册表键（XML type 归一化后）
    label_key: str               # i18n 翻译键（gui.transit.type.*）
    track_flag: Optional[str]    # 轨道标志（build_track_graph kinds）；None=示意型
    line_network: str            # 停靠线段网络段名关键词（Path 链重建）
    chain_preferred: bool        # 轨道型优先 Path 链（链缺失回退 BFS）
    schematic_fallback: bool     # 允许回退"站点直连示意图"（无轨道图类型必须 True）
    default_enabled: bool        # 公共交通视图默认是否启用
    airborne: bool = False       # 空中直飞型（不沿线段 Path 链，站点直连）
    station_subsrv: Tuple[str, ...] = ()
    style: dict = field(default_factory=dict)  # 类型级样式默认（YAML 可覆盖）


def _mk(key: str, track_flag=None, chain_preferred: bool = True,
        schematic_fallback: bool = False, airborne: bool = False,
        default_enabled: bool = False,
        style: Optional[dict] = None) -> TransitLineType:
    """构造注册表条目（默认值收敛，避免每条重复写）。"""
    return TransitLineType(
        key=key,
        label_key=f"gui.transit.type.{key}",
        track_flag=track_flag,
        line_network=(key + " Line").lower().replace("cablecar", "cable car"),
        chain_preferred=chain_preferred and track_flag is not None,
        schematic_fallback=schematic_fallback,
        airborne=airborne,
        default_enabled=default_enabled,
        station_subsrv=_STATION_SUBSRV.get(key, ()),
        style=style or {},
    )


TYPE_REGISTRY: Dict[str, TransitLineType] = {
    # 轨道型：Path 链优先，链缺失回退轨道 BFS；公共交通视图默认全部启用
    "Metro": _mk("Metro", "metro", default_enabled=True,
                 style={"width": 1.4, "dash": (), "color_hint": "line"}),
    "Train": _mk("Train", "rail", default_enabled=True,
                 style={"width": 1.4, "dash": (), "color_hint": "line"}),
    "Monorail": _mk("Monorail", "monorail", default_enabled=True,
                    style={"width": 1.2, "dash": (), "color_hint": "line"}),
    "Tram": _mk("Tram", "tram", default_enabled=False,
                style={"width": 1.0, "dash": (), "color_hint": "line"}),
    "CableCar": _mk("CableCar", "cablecar", default_enabled=False,
                    style={"width": 1.0, "dash": (), "color_hint": "line"}),
    # 示意型：无轨道图，站点直连（Catmull-Rom 平滑在图层层做）；
    # 若对应停靠线段 Path 链可解析则优先沿链（链缺失回退示意图）
    "Ship": _mk("Ship", None, schematic_fallback=True, default_enabled=True,
                style={"width": 1.1, "dash": (8, 6), "color_hint": "water"}),
    "Ferry": _mk("Ferry", None, schematic_fallback=True, default_enabled=True,
                 style={"width": 1.1, "dash": (8, 6), "color_hint": "water"}),
    "Bus": _mk("Bus", None, schematic_fallback=True, default_enabled=True,
               style={"width": 0.9, "dash": (), "color_hint": "line"}),
    "Trolleybus": _mk("Trolleybus", None, schematic_fallback=True,
                      default_enabled=False,
                      style={"width": 0.9, "dash": (4, 4), "color_hint": "line"}),
    "Airplane": _mk("Airplane", None, schematic_fallback=True,
                    airborne=True, default_enabled=False,
                    style={"width": 1.0, "dash": (10, 8), "color_hint": "water"}),
    "Helicopter": _mk("Helicopter", None, schematic_fallback=True,
                      airborne=True, default_enabled=False,
                      style={"width": 0.8, "dash": (6, 6), "color_hint": "line"}),
}


_TYPE_ALIASES = {key.casefold(): key for key in TYPE_REGISTRY}
_TYPE_ALIASES.update({"plane": "Airplane", "blimp": "Airplane", "cable car": "CableCar"})


def normalize_type(raw: str) -> Optional[str]:
    """Mod 导出的 TransportType → 注册表键；未知类型返回 None。"""
    return _TYPE_ALIASES.get((raw or "").casefold())


def type_def(key: str) -> Optional[TransitLineType]:
    """注册表键（或原始类型名）→ TransitLineType；未知返回 None。"""
    return TYPE_REGISTRY.get(key) or TYPE_REGISTRY.get(normalize_type(key))


def resolve_enabled(types: List[str], *, view_all: bool = False) -> List[str]:
    """把样式/配置里的类型列表解析为最终启用集。

    view_all=True（公共交通视图）：只按 default_enabled 过滤（默认全开）。
    否则按传入列表原样归一化（未知类型丢弃、别名归一化）。
    """
    out: List[str] = []
    for raw in types:
        key = normalize_type(raw) or raw
        if key in TYPE_REGISTRY and key not in out:
            if view_all and not TYPE_REGISTRY[key].default_enabled:
                continue
            out.append(key)
    return out


# ---------------------------------------------------------------------------
# 自动配色（参考 AutoTransportColoring.cs）
# ---------------------------------------------------------------------------
# 逆向项目用段级 ForwardTransports/BackwardTransports 判共享线路；本实现用
# 「站点集合重叠」近似（两条线路有共同站点即视为换乘共享、避免同色），
# 不依赖段级导出数据，效果接近。

# 默认色板（参考 DefaultStyleBuilder.RouteMapColors 的 7 色）
DEFAULT_PALETTE: List[Tuple[int, int, int]] = [
    (255, 0, 0),      # 红
    (0, 130, 0),      # 绿
    (0, 0, 255),      # 蓝
    (0, 170, 255),    # 青
    (230, 80, 0),     # 橙
    (100, 0, 190),    # 紫
    (160, 0, 100),    # 品红
]

# 自动配色分组（参考 AutoTransportColoring：公交/电车一组、地铁一组、其他一组）
def _is_user_color(color) -> bool:
    """XML color 是否携带用户自定义色：纯白 (255,255,255,255) 视为无用户色。"""
    if not color or len(color) < 3:
        return False
    return not (color[-3] == 255 and color[-2] == 255 and color[-1] == 255)


def line_display_color(tr, td=None):
    """线路展示色（RGB 三元组）：玩家用户色 → 自动配色；都没有返回 None。

    用于公共交通建筑/站点按线路色上色（transit 单元不读 YAML，类型默认色
    由各图层从样式取）。
    """
    td = td or type_def(tr.type)
    if _is_user_color(tr.color):
        return (int(tr.color[-3]), int(tr.color[-2]), int(tr.color[-1]))
    if tr.auto_color:
        return tuple(int(c) for c in tr.auto_color)
    return None


def building_line_colors(mapdata: MapData) -> Dict[int, Tuple[int, int, int]]:
    """公共交通建筑（PublicTransport* 服务）→ 线路色（建筑轮廓内站点的线路）。

    地铁站/火车站/码头等站房建筑按其覆盖的站点节点所属线路取色，
    供公共交通图把公共交通建筑从普通建筑中抽离出来按线路色单独上色。
    结果可按 mapdata 缓存（分块渲染每瓦片只算一次）。
    """
    # node_id → 线路色集合
    node_colors: Dict[int, set] = {}
    for tr in mapdata.transports:
        c = line_display_color(tr)
        if c is None:
            continue
        for s in tr.stops:
            node_colors.setdefault(s.node_id, set()).add(c)

    out: Dict[int, Tuple[int, int, int]] = {}
    for b in mapdata.buildings:
        if not b.sub_service.lower().startswith("publictransport"):
            continue
        if len(b.points) < 3:
            continue
        xs = [p.x for p in b.points]
        zs = [p.z for p in b.points]
        colors: set = set()
        for nid, cs in node_colors.items():
            n = mapdata.node(nid)
            if n is None:
                continue
            if (min(xs) <= n.pos.x <= max(xs)
                    and min(zs) <= n.pos.z <= max(zs)):
                colors.update(cs)
        if colors:
            # 换乘站取注册表顺序靠前的线路色（sorted 稳定）
            out[b.id] = sorted(colors)[0]
    return out
