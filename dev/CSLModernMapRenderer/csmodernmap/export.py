"""将渲染结果保存为 PNG。"""
from __future__ import annotations

from pathlib import Path


def export_png(image, path: str) -> str:
    """保存 PIL Image 为 PNG，返回实际路径。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    image.save(p, format="PNG", compress_level=3)
    return str(p)
