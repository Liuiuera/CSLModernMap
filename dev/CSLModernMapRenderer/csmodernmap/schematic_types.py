"""示意图布局结果、布局异常与世界坐标方向。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


def orient_world(x: float, z: float, rotation: int = 0) -> Tuple[float, float]:
    """按主图同源方向把世界 ``(x, z)`` 转成屏幕布局坐标。

    主图的基础方向为 ``(-z, -x)``，再施加用户选择的顺时针旋转。
    示意图必须在进入 snap/A* 前使用同一矩阵；若直接使用 ``(x, z)``，
    90° 时会得到 ``(x, z)`` 对 ``(x, -z)`` 的垂直镜像。
    """
    rot = int(rotation or 0) % 360
    if rot == 0:
        return (-z, -x)
    if rot == 90:
        return (x, -z)
    if rot == 180:
        return (z, x)
    if rot == 270:
        return (-x, z)
    raise ValueError(f"rotation must be 0/90/180/270, got {rotation!r}")


def edge_key(a: Tuple[int, int], b: Tuple[int, int]) -> Tuple[int, int, int, int]:
    """无向网格边归一化 key（小端在前）。布局与绘制层共用。"""
    if a <= b:
        return (a[0], a[1], b[0], b[1])
    return (b[0], b[1], a[0], a[1])


class SchematicLayoutError(Exception):
    """一次网格布局不可行（数据异常 / 搜索超限）。"""


@dataclass
class SchematicResult:
    """布局输出（网格域 + 像素变换参数）。

    严格模式 routes / edge_lines 在网格域；地理草图的 routes / node_grid
    保留定向后的世界坐标，不经过网格走线。绘制层经 ``to_px`` 转像素。
    positions 已是像素（站点绘制直接用）。
    """

    positions: Dict[int, Tuple[float, float]] = field(default_factory=dict)
    # 新渲染使用站点语义键到像素位置的映射；旧数字节点视图仅用于兼容，避免不同交通模式的同址站点合并。
    stop_positions: Dict[str, Tuple[float, float]] = field(default_factory=dict)
    # id(transport) → 网格点列（含站点与拐点，环线首尾闭合）
    routes: Dict[int, List[Tuple[float, float]]] = field(default_factory=dict)
    # id(transport) → 站点顶点索引（routes 下标，有序）
    station_indices: Dict[int, List[int]] = field(default_factory=dict)
    # 分支线路除主链外的独立几何部件；每个部件拥有自己的站点索引。
    route_parts: Dict[int, List[List[Tuple[float, float]]]] = field(default_factory=dict)
    part_station_indices: Dict[int, List[List[int]]] = field(default_factory=dict)
    # 归一化网格边 (ax,ay,bx,by) a<b → [id(transport)]（稳定线序）
    edge_lines: Dict[Tuple[int, int, int, int], List[int]] = field(default_factory=dict)
    # 物理走廊：无向站对 (min_gid,max_gid) → 经过的线路 id（稳定线序）
    corridor_lines: Dict[Tuple[int, int], List[int]] = field(default_factory=dict)
    # 逻辑组 id → 网格格点
    node_grid: Dict[int, Tuple[float, float]] = field(default_factory=dict)
    # 布局域近距站合并（P4）：组 id → 簇代表组 id（未合并组无条目）
    cluster_of: Dict[int, int] = field(default_factory=dict)
    # 簇代表组 id → 成员站名（有序去重，绘制并列显示）
    cluster_names: Dict[int, List[str]] = field(default_factory=dict)
    # 对向线路合并（P6）：id(transport) → 主线 id(transport)
    # （主线无条目；绘制层徽章去重 / 方向区分用）
    route_alias: Dict[int, int] = field(default_factory=dict)
    # 对向线路双向映射（P6+）：主线 id(transport) → [对向线 id(transport), ...]
    # 绘制层用此信息做方向感知的对称并行偏移
    alias_pairs: Dict[int, List[int]] = field(default_factory=dict)
    # id(transport) → (拓扑类型, 原始腿数, 折叠腿数)
    topology_stats: Dict[int, Tuple[str, int, int]] = field(default_factory=dict)
    # 网格 → 像素：px = gx*scale+ox, py = gy*scale+oz
    transform: Tuple[float, float, float] = (1.0, 0.0, 0.0)
    spacing_px: float = 0.0   # fit 后站距像素（绘制 stub/偏移参考）
    # 动态比例尺的非均匀网格坐标（整数网格坐标 → 像素）。保留 transform
    # 作为旧调用方的线性回退；动态坐标只在示意图布局内部使用。
    adaptive_x: Optional[Dict[int, float]] = None
    adaptive_y: Optional[Dict[int, float]] = None
    spacing_m: float = 0.0
    adaptive_strength: float = 0.0
    # 实际动态轴局部间距 / 固定网格间距，便于图例和调试信息展示。
    adaptive_scale_range: Tuple[float, float] = (1.0, 1.0)
    fallback_strategy: str = "requested"
    layout_failures: Tuple[str, ...] = ()
    needs_visual_adjustment: bool = False
    # 保留稳定的源线路和逻辑站点标识，供后续编辑使用。
    source_chains: Dict[int, Tuple[Tuple[int, ...], ...]] = field(default_factory=dict)
    placement_metrics: dict = field(default_factory=dict)
    rotation: int = 0
    # 统一的走廊中心线、源线路 ID 和证据类型；空所有者表示可选底轨。
    carrier_paths: Optional[List[Tuple[List[Tuple[float, float]], List[int], str]]] = None
    # 实体站台可能不连续；绘图片段的停靠点独立于完整的源站序。
    part_station_ids: Dict[int, List[List[str]]] = field(default_factory=dict)

    def to_px(self, gx: float, gy: float) -> Tuple[float, float]:
        s, ox, oz = self.transform
        if self.adaptive_x is None or self.adaptive_y is None:
            return (gx * s + ox, gy * s + oz)

        def value(mapping: Dict[int, float], coord: int) -> float:
            if coord in mapping:
                return mapping[coord]
            keys = sorted(mapping)
            if not keys:
                return coord * s + (ox if mapping is self.adaptive_x else oz)
            if coord <= keys[0]:
                return mapping[keys[0]] + (coord - keys[0]) * s
            if coord >= keys[-1]:
                return mapping[keys[-1]] + (coord - keys[-1]) * s
            lo = max(k for k in keys if k < coord)
            hi = min(k for k in keys if k > coord)
            t = (coord - lo) / (hi - lo)
            return mapping[lo] + (mapping[hi] - mapping[lo]) * t

        return (value(self.adaptive_x, gx), value(self.adaptive_y, gy))
