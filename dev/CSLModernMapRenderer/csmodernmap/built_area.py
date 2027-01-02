"""把建筑和可选公园栅格化为建成区掩膜，提供预览轮廓和 PNG 孔洞分组。"""
from __future__ import annotations

import numpy as np
import contourpy
from PIL import Image, ImageDraw, ImageFilter

from .map_extent import grid_window, layer_grid_bounds, layer_grid_cell
from .natural_landscape import is_natural_landscape

WORLD_MIN = -8640.0

# 忽略面积小于该值的多边形（平方米，过滤孤立小碎片）
MIN_POLY_AREA = 400.0

# 掩膜 BILINEAR 放大倍数：放大后提取 50% 过渡带等值线，轮廓更平滑
# （对齐 water_layer 的网格放大思路；8m 格 × 2 = 4m 精度）
CONTOUR_UPSCALE = 2

# 默认排除的非房屋类 service（PascalCase，对应 Building.service）：
# 电力设施（风力发电机/太阳能电厂/变电站）、供水设施（抽水站）、
# 道路设施、景观美化（岩石/巨石等装饰道具）都不是"房子"，不构成建成区。
DEFAULT_EXCLUDE_SERVICES = ("Electricity", "Water", "Road", "Beautification")


def built_surface_options(cfg):
    """PNG 和预览共享形状参数。公园与已扩张的建筑取并集，不能再整体扩张。"""
    if str(cfg.get("backend", "surface")).casefold() == "legacy":
        return None
    parks = bool(cfg.get("include_parks"))
    return {
        "include_water": False, "include_districts": False,
        "include_parks": parks,
        "built_area_buffer_meters": float(cfg.get("buffer_meters", 60.0)) if parks else 0.0,
        "cell_meters": float(cfg.get("surface_cell_meters", 8.0) or 8.0),
        "exclude_services": tuple(cfg.get("exclude_services") or DEFAULT_EXCLUDE_SERVICES),
    }


def _poly_area(poly) -> float:
    """多边形面积（世界坐标 m²）。"""
    points = np.asarray(poly, dtype=np.float64).reshape(-1, 2)
    if not len(points):
        return 0.0
    nxt = np.roll(points, -1, axis=0)
    cross = points[:, 0] * nxt[:, 1] - nxt[:, 0] * points[:, 1]
    # 保持与原标量循环相同的累加顺序；成对求和会改变面积相近的环的排序和身份。
    return abs(np.add.accumulate(cross)[-1]) / 2.0


def _poly_centroid(poly):
    return (
        float(np.mean(poly[:, 0])),
        float(np.mean(poly[:, 1])),
    )


def _point_in_poly(px: float, pz: float, poly) -> bool:
    """射线法判断点 (px,pz) 是否在多边形内。poly = (N,2) 的 (x,z)。

    numpy 向量化：逐边测试一次完成（原纯 Python 逐边循环是 _group_regions
    O(N²) 的耗时大头，大图下可达数秒）。
    """
    x = poly[:, 0]
    z = poly[:, 1]
    xj = np.roll(x, -1)
    zj = np.roll(z, -1)
    dz = zj - z
    dz = np.where(dz == 0.0, 1e-12, dz)  # 原 `(zj - zi) or 1e-12`
    cond1 = (z > pz) != (zj > pz)
    cond2 = px < (xj - x) * (pz - z) / dz + x
    return bool(np.count_nonzero(cond1 & cond2) & 1)


def _dilate_binary(arr: np.ndarray, r: int) -> np.ndarray:
    """二值掩膜方形膨胀 r 格（3×3 最大值迭代 r 次）。

    数学上：3×3 结构元素自卷积（Minkowski 和）r 次 ≡ 一次 (2r+1)×(2r+1)
    最大值滤波，与 PIL MaxFilter(2r+1) 像素级等价（已实测 0 差异）；
    但代价从 O(像素×窗口²) 降为 O(像素×r)，cell=4m 下 4320² 掩膜由
    ~15s 降到 ~1.2s。越界按 0 处理（与 MaxFilter 的零填充一致）。
    """
    out = arr
    for _ in range(r):
        t = out
        top = np.zeros_like(t); top[1:] = t[:-1]
        bot = np.zeros_like(t); bot[:-1] = t[1:]
        left = np.zeros_like(t); left[:, 1:] = t[:, :-1]
        right = np.zeros_like(t); right[:, :-1] = t[:, 1:]
        tl = np.zeros_like(t); tl[1:, 1:] = t[:-1, :-1]
        tr = np.zeros_like(t); tr[1:, :-1] = t[:-1, 1:]
        bl = np.zeros_like(t); bl[:-1, 1:] = t[1:, :-1]
        br = np.zeros_like(t); br[:-1, :-1] = t[1:, 1:]
        out = np.maximum.reduce([t, top, bot, left, right, tl, tr, bl, br])
    return out


def _source_polys(source, include_parks):
    game = source.metadata.origin.game.lower()
    buildings = ((b.service or b.role.value.lower(), [(p.x, p.z) for p in b.footprint.points])
                 for b in source.buildings if not is_natural_landscape(b, game))
    parks = [[(p.x, p.z) for p in district.boundary.points]
             for district in source.park_zones if district.boundary] if include_parks else []
    return buildings, parks


def _build_area_mask(
    source,
    cell_meters: float,
    buffer_meters: float,
    exclude_services: tuple[str, ...],
    include_parks: bool,
    world_x0: float, world_z0: float, world_x1: float, world_z1: float,
):
    """构建掩膜（可裁剪到可见世界范围）。

    返回 (mask_img, origin_x, origin_z) 或 None：
    - mask_img: L 模式图像，尺寸 (gw, gh)，像素 (col=gx, row=gz)，
      255=建成区；原点 (0,0) 对应世界坐标 (origin_x, origin_z)。
    """
    bounds = layer_grid_bounds(source)
    window = grid_window(bounds, (world_x0, world_z0, world_x1, world_z1), cell_meters)
    if window is None:
        return None
    gx0, gz0, gx1, gz1 = window
    ox, oz = bounds[:2]
    gw = gx1 - gx0 + 1
    gh = gz1 - gz0 + 1

    building_polys, park_polys = _source_polys(source, include_parks)
    mask = Image.new("L", (gw, gh), 0)
    d = ImageDraw.Draw(mask)
    for service, pts_world in building_polys:
        if service in exclude_services or len(pts_world) < 3:
            continue
        pts = [
            ((x - ox) / cell_meters - gx0,
             (z - oz) / cell_meters - gz0)
            for x, z in pts_world
        ]
        d.polygon(pts, fill=255)

    # 形态学膨胀：外扩 buffer_meters 弥合建筑间隙。
    # 用 numpy 迭代 3×3 膨胀（等价一次 MaxFilter(2r+1)，但快一个数量级）。
    if buffer_meters > 0:
        r = max(1, int(round(buffer_meters / cell_meters)))
        arr = np.asarray(mask, dtype=np.uint8)
        arr = _dilate_binary(arr, r)
        mask = Image.fromarray(arr, "L")

    # 可选：公园本体在建筑膨胀之后独立并入，不受建成区 buffer 影响。
    if include_parks:
        d2 = ImageDraw.Draw(mask)
        for pts_world in park_polys:
            if len(pts_world) < 3:
                continue
            pts = [
                ((x - ox) / cell_meters - gx0,
                 (z - oz) / cell_meters - gz0)
                for x, z in pts_world
            ]
            d2.polygon(pts, fill=255)
        for district in getattr(source, "park_zones", ()):
            if district.boundary is not None:
                continue
            if district.grid_outline:
                for x0, z0, x1, z1 in district.grid_outline.rectangles(district.grid_cell):
                    d2.rectangle(((x0-ox)/cell_meters-gx0, (z0-oz)/cell_meters-gz0,
                                  (x1-ox)/cell_meters-gx0, (z1-oz)/cell_meters-gz0), fill=255)
                continue
            radius = max(float(district.grid_cell or cell_meters) * 0.5, 0.5)
            for point in district.grid_points:
                x0 = (point.x - radius - ox) / cell_meters - gx0
                z0 = (point.z - radius - oz) / cell_meters - gz0
                x1 = (point.x + radius - ox) / cell_meters - gx0
                z1 = (point.z + radius - oz) / cell_meters - gz0
                d2.rectangle((x0, z0, x1, z1), fill=255)

    return mask, ox + gx0 * cell_meters, oz + gz0 * cell_meters


def _extract_rings(arr: np.ndarray, cell: float, origin_x: float,
                   origin_z: float, upscale: int = 1) -> list[np.ndarray]:
    """从（可放大的）掩膜提取等值线环并转世界坐标。

    arr: 行=gz（南→北），列=gx（西→东），0..255 渐变（BILINEAR 放大后
    边缘为过渡带，非 0=建成区）；(origin_x, origin_z) 为 (0,0) 对应的
    世界坐标。
    返回 [(N,2) (x,z) 世界坐标, ...]，含外环与内部孔洞环。
    """
    # 归一化 0..1，filled 提取 50% 过渡带等值线（几何位置与硬边一致）
    z = arr.astype(np.float32) / 255.0
    return [ring for polygon in _mask_polygons(z, cell / upscale, origin_x, origin_z)
            for ring in polygon if _poly_area(ring) >= MIN_POLY_AREA]


def _mask_polygons(values, step, origin_x, origin_z):
    """保留等值线生成器给出的外环和孔洞关系，坐标对齐栅格中心。"""
    lines, offsets = contourpy.contour_generator(z=values).filled(0.5, 1.5)
    for line, stops in zip(lines, offsets):
        points = (line + 0.5) * step + (origin_x, origin_z)
        yield [points[a:b] for a, b in zip(stops, stops[1:])]


def _group_regions(rings: list[np.ndarray]) -> list[dict]:
    """按包含关系把环分组为区域：外环 + 内部孔洞环。

    返回 [{"outer": idx, "holes": [idx, ...]}, ...]（idx 为 rings 下标）。
    外环/岛环（偶数层）为填充区；孔洞环（奇数层）挂到包含它的、
    面积最小的偶数环下。

    性能：预计算全部环的 AABB 与质心（O(N)），每次点内判定先用 4 次比较
    跳过明显不相交的环，再走 numpy 向量化射线法——原纯 Python 逐边射线
    在 8192 输出（cell=4m、41 环、10 万+ 顶点）时占 ~7s，本实现降到亚秒。
    """
    # 调用方必须先完成唯一排序，并把同一份列表继续向下返回。
    # 这里不能再次生成局部排序副本，否则 regions 中的索引会与调用方
    # 持有的 rings 脱节，外环可能被渲染成孔洞。
    n = len(rings)
    bxs0 = np.array([r[:, 0].min() for r in rings])
    bzs0 = np.array([r[:, 1].min() for r in rings])
    bxs1 = np.array([r[:, 0].max() for r in rings])
    bzs1 = np.array([r[:, 1].max() for r in rings])
    cents = np.array([_poly_centroid(r) for r in rings])
    areas = np.array([_poly_area(r) for r in rings])

    def contains(cx: float, cz: float, j: int) -> bool:
        """质心 (cx,cz) 是否在环 j 内（先 AABB 粗筛，再精确射线法）。"""
        if not (bxs0[j] <= cx <= bxs1[j] and bzs0[j] <= cz <= bzs1[j]):
            return False
        return _point_in_poly(cx, cz, rings[j])

    depth = [0] * n
    for i in range(n):
        cx, cz = cents[i]
        depth[i] = sum(1 for j in range(i) if contains(cx, cz, j))
    regions = [{"outer": i, "holes": []} for i in range(n) if depth[i] % 2 == 0]
    for i in range(n):
        if depth[i] % 2 == 1:
            cx, cz = cents[i]
            best = -1
            for j in range(n):
                if depth[j] % 2 == 0 and contains(cx, cz, j):
                    if best < 0 or areas[j] < areas[best]:
                        best = j
            if best >= 0:
                for reg in regions:
                    if reg["outer"] == best:
                        reg["holes"].append(i)
                        break
    return regions


def built_area_outlines(
    source,
    cell_meters: float = 8.0,
    buffer_meters: float = 60.0,
    exclude_services: list[str] | tuple[str, ...] | None = None,
    include_parks: bool = False,
    contour_upscale: int = CONTOUR_UPSCALE,
    smooth_blur: float = 1.0,
    world_x0: float = -float("inf"),
    world_z0: float = -float("inf"),
    world_x1: float = float("inf"),
    world_z1: float = float("inf"),
) -> list[np.ndarray]:
    """提取世界坐标轮廓。预览在平滑后才判断外环和孔洞。"""
    if not getattr(source, "buildings", None) and not include_parks:
        return []
    cell_meters = layer_grid_cell(source, layer_grid_bounds(source), cell_meters)
    excl = DEFAULT_EXCLUDE_SERVICES if exclude_services is None else tuple(exclude_services)
    got = _build_area_mask(
        source, cell_meters, buffer_meters, excl, include_parks,
        world_x0, world_z0, world_x1, world_z1,
    )
    if got is None:
        return []
    mask, ox, oz = got
    up = max(1, int(contour_upscale or 1))
    # 高斯模糊：把二值阶梯转成连续场，50% 等值线平滑（核心平滑手段）
    if smooth_blur is not None and smooth_blur > 0.05:
        mask = mask.filter(ImageFilter.GaussianBlur(smooth_blur))
    gw, gh = mask.size
    # BILINEAR 放大：加密等值线采样点
    if up > 1:
        mask = mask.resize((gw * up, gh * up), Image.BILINEAR)
    arr = np.asarray(mask, dtype=np.uint8)
    if not (arr > 0).any():
        return []

    return _extract_rings(arr, cell_meters, ox, oz, up)


def compute_built_area_rings(source, *args, **kwargs) -> tuple[list[dict], list[np.ndarray]]:
    """PNG 使用同一份按面积排序的轮廓和孔洞下标。"""
    rings = built_area_outlines(source, *args, **kwargs)
    rings.sort(key=_poly_area, reverse=True)
    return _group_regions(rings), rings


def _build_mask(
    source,
    cell_meters: float,
    exclude_services: tuple[str, ...],
    world_x0: float, world_z0: float, world_x1: float, world_z1: float,
):
    return _build_area_mask(source, cell_meters, 0, exclude_services, False,
                            world_x0, world_z0, world_x1, world_z1)
