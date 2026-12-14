"""在 CPU 上采样并合成共享表面字段。"""
from __future__ import annotations

from math import ceil, floor

import numpy as np
from PIL import Image

from ..cmm.surface_model import SurfaceField, WorldTransform


_HARD_EDGE = 1e-6


def smooth_coverage(distance: np.ndarray, buffer_meters: float,
                    edge_meters: float) -> np.ndarray:
    """计算与着色器一致的距离阈值平滑覆盖率。"""
    distance = np.asarray(distance, dtype=np.float32)
    edge = max(float(edge_meters), 0.0)
    threshold = float(buffer_meters)
    if edge <= _HARD_EDGE:
        return (distance <= threshold).astype(np.float32)
    t = np.clip((threshold + edge - distance) / (2.0 * edge), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _inverse_field_affine(transform, world: WorldTransform) -> tuple[float, ...]:
    """返回输出像素到表面字段索引的仿射变换系数。"""
    cell = world.cell_meters
    p00 = transform(world.origin_x + 0.5 * cell,
                    world.origin_z + 0.5 * cell)
    p10 = transform(world.origin_x + 1.5 * cell,
                    world.origin_z + 0.5 * cell)
    p01 = transform(world.origin_x + 0.5 * cell,
                    world.origin_z + 1.5 * cell)
    forward = np.asarray((
        (p10[0] - p00[0], p01[0] - p00[0]),
        (p10[1] - p00[1], p01[1] - p00[1]),
    ), dtype=np.float64)
    determinant = float(np.linalg.det(forward))
    if abs(determinant) < 1e-12:
        raise ValueError("surface transform is singular")
    inverse = np.linalg.inv(forward)
    offset = -inverse @ np.asarray(p00, dtype=np.float64)
    return (
        float(inverse[0, 0]), float(inverse[0, 1]), float(offset[0]),
        float(inverse[1, 0]), float(inverse[1, 1]), float(offset[1]),
    )


def _hard_blocks(image, grid, affine, threshold):
    """无旋转的硬边底色按块采样，只跳过整个插值邻域都在阈值外的块。"""
    _, b, c, d, _, f = affine
    block = 512
    for top in range(0, image.height, block):
        bottom = min(image.height, top + block)
        # 世界网格的行与画布 x 对应，列与画布 y 对应。保留双线性采样邻格。
        col0 = max(0, floor(b * bottom + c) - 2)
        col1 = max(0, ceil(b * top + c) + 2)
        for left in range(0, image.width, block):
            right = min(image.width, left + block)
            row0 = max(0, floor(d * right + f) - 2)
            row1 = max(0, ceil(d * left + f) + 2)
            window = grid[row0:row1, col0:col1]
            if not window.size or window.min() > threshold:
                continue
            yield left, top, right, bottom


def composite_distance_fill(
    image: Image.Image,
    field: SurfaceField,
    world: WorldTransform,
    transform,
    color: tuple[int, int, int],
    *,
    buffer_meters: float,
    edge_meters: float,
    opacity: float = 1.0,
) -> None:
    """当有符号距离字段达到阈值时合成指定颜色。"""
    grid = np.asarray(field.data, dtype=np.float32)
    source = Image.fromarray(grid)
    affine = _inverse_field_affine(transform, world)
    a, b, c, d, e, f = affine
    linear = field.sampling == "linear"
    resampling = Image.Resampling.BILINEAR if linear else Image.Resampling.NEAREST
    hard = edge_meters <= _HARD_EDGE and opacity == 1
    if (hard and linear and buffer_meters < 32767 and a == e == 0 and b < 0 and d < 0):
        boxes = _hard_blocks(image, grid, affine, buffer_meters)
    else:
        # 任意旋转、柔边或半透明填色仍按行带控制峰值内存。
        boxes = ((0, y, image.width, min(y + 1024, image.height))
                 for y in range(0, image.height, 1024))
    fill = (*color, 255) if image.mode == "RGBA" else color
    for box in boxes:
        left, top, right, bottom = box
        local = (a, b, a * left + b * top + c, d, e, d * left + e * top + f)
        sampled = np.asarray(source.transform(
            (right - left, bottom - top), Image.Transform.AFFINE, local,
            resample=resampling, fillcolor=32767.0))
        if hard:
            alpha = (sampled <= buffer_meters).astype(np.uint8) * 255
        else:
            coverage = smooth_coverage(sampled, buffer_meters, edge_meters)
            alpha = np.clip(coverage * opacity * 255.0, 0, 255).astype(np.uint8)
        if alpha.any():
            image.paste(fill, box, Image.fromarray(alpha))
