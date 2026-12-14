"""迁移旧版地表配色，并为地表编译器提供网格距离计算。"""
from __future__ import annotations

import math

import numpy as np

# 山地带缺省色阶（相对 mountain_threshold 的海拔偏移）：
# 主题未配置 mountain_colors 时使用，保证硬切换后仍有"更深一档绿"。
_DEFAULT_MOUNTAIN_RAMP = (
    (0.0, "#9FC37F"),
    (380.0, "#82AA65"),
    (980.0, "#6F995B"),
)


def _hex_to_rgb(color: str):
    """解析 #RRGGBB / #RGB 为 (r,g,b)。"""
    c = str(color).strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def parse_ground_cfg(cfg) -> dict | None:
    """解析主题中的 ``terrain.ground`` 配置；未启用返回 None。

    返回 {"near", "far", "ramp", "mt", "m_thr", "m_lut"}：
    - near/far: 郊区渐变两端色 (r,g,b)；ramp: 渐变带长度（米）；
    - mt: 山地硬切换阈值（显示海拔，相对海平面）；
    - m_thr/m_lut: 山地带阈值/颜色表（带内连续插值，与地形设色同逻辑）。
    """
    if not isinstance(cfg, dict) or not bool(cfg.get("enabled", False)):
        return None
    try:
        near = _hex_to_rgb(cfg.get("near_green", "#E2ECB6"))
        far = _hex_to_rgb(cfg.get("far_green", "#CBE2A6"))
        ramp = max(1.0, float(cfg.get("ramp_meters", 2400.0)))
        mt = float(cfg.get("mountain_threshold", 220.0))
    except (TypeError, ValueError):
        return None

    entries = cfg.get("mountain_colors") or []
    entries = [e for e in entries if isinstance(e, dict)
               and isinstance(e.get("threshold"), (int, float))
               and isinstance(e.get("color"), str)]
    if not entries:
        entries = [{"threshold": mt + off, "color": color}
                   for off, color in _DEFAULT_MOUNTAIN_RAMP]
    entries.sort(key=lambda e: float(e["threshold"]))
    m_thr = np.asarray([float(e["threshold"]) for e in entries],
                       dtype=np.float32)
    try:
        m_lut = np.asarray([_hex_to_rgb(e["color"]) for e in entries],
                           dtype=np.uint8)
    except (ValueError, IndexError):
        m_lut = np.asarray([_hex_to_rgb(c) for _, c in _DEFAULT_MOUNTAIN_RAMP],
                           dtype=np.uint8)
        m_thr = np.asarray([mt + off for off, _ in _DEFAULT_MOUNTAIN_RAMP],
                           dtype=np.float32)
    return {"near": near, "far": far, "ramp": ramp,
            "mt": mt, "m_thr": m_thr, "m_lut": m_lut}


# ---------------------------------------------------------------- 距离场


def _chamfer_distance(inside: np.ndarray, cell: float,
                      clamp: float) -> np.ndarray:
    """两遍 chamfer（3-4 距离）求各格到最近建成区格的距离（米）。

    行内传播用 ``np.minimum.accumulate`` 精确等价顺序扫描
    （min-plus 与 [0,1,2,...] 核的卷积 = j + min_{k<=j}(base[k]-k)），
    行间只依赖上一完整行，与标准两遍扫描语义一致。
    """
    sq2 = math.sqrt(2.0)
    inf = np.float32(clamp / max(cell, 1e-9) + 1e6)
    d = np.where(inside, np.float32(0.0), inf).astype(np.float32)
    h, w = d.shape
    col_idx = np.arange(w, dtype=np.float32)

    def relax_row(i: int, nb) -> None:
        """用相邻行 nb 松弛第 i 行，再做行内双向距离传播。"""
        row = d[i]
        if nb is not None:
            row = np.minimum(row, nb + 1.0)
            cand = np.empty_like(row)
            cand[1:] = nb[:-1] + sq2
            cand[0] = inf
            row = np.minimum(row, cand)
            cand = np.empty_like(row)
            cand[:-1] = nb[1:] + sq2
            cand[-1] = inf
            row = np.minimum(row, cand)
        # 左→右：d[j] = min_k<=j(base[k] + (j-k))
        left = np.minimum.accumulate(row - col_idx) + col_idx
        # 右→左（翻转同法）
        rr = row[::-1]
        right = (np.minimum.accumulate(rr - col_idx) + col_idx)[::-1]
        d[i] = np.minimum(left, right)

    for i in range(h):
        relax_row(i, d[i - 1] if i > 0 else None)
    for i in range(h - 1, -1, -1):
        relax_row(i, d[i + 1] if i < h - 1 else None)

    return np.minimum(d * np.float32(cell), np.float32(clamp))


def effective_elevation_colors(p: dict) -> list[dict]:
    """把旧地表配色转换为海拔色阶，低地使用远端色，山地保留原分档。"""
    far_hex = "#{:02X}{:02X}{:02X}".format(*p["far"])
    mt = float(p["mt"])
    entries = [{"threshold": 0.0, "color": far_hex},
               {"threshold": mt, "color": far_hex}]
    for thr, rgb in zip(p["m_thr"], p["m_lut"]):
        entries.append({
            "threshold": float(thr),
            "color": "#{:02X}{:02X}{:02X}".format(*rgb),
        })
    return entries
