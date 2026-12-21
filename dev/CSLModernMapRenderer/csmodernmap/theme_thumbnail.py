"""已保存主题的真实城市缩略图；缓存不参与主题持久化。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random


def cache_prefix(identity: str) -> str:
    return hashlib.sha256(identity.encode('utf-8')).hexdigest() + '-'


def cache_path(directory: Path, identity: str, data: dict) -> Path:
    digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                      allow_nan=False).encode('utf-8')).hexdigest()
    return directory / 'theme-previews' / (cache_prefix(identity) + digest + '.pdf')


def preview_url(directory: Path, identity: str, data: dict) -> str | None:
    path = cache_path(directory, identity, data)
    if not path.is_file():
        path = path.with_suffix('.png')
    return path.resolve().as_uri() if path.is_file() else None


def render(data, session, visibility, rotation):
    from .export_region import output_rotation
    from .map_overview import build_map_overview
    from .regions import closeup_region

    document = session.document
    rotation = output_rotation(rotation)
    x0, z0, x1, z1 = closeup_region(document, 'overall', rng=random.Random(0))
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    if rotation in (90, 270):
        dx = min(x1 - x0, 2 * (z1 - z0)) / 2
        dz = dx / 2
    else:
        dz = min(z1 - z0, 2 * (x1 - x0)) / 2
        dx = dz / 2
    return build_map_overview(document, (cx - dx, cz - dz, cx + dx, cz + dz),
                              data, 304, rotation=rotation, visibility=visibility)
