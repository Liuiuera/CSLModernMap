"""Decode exported HTML for the Dual Bay checks and renderer tests."""
import json
import re
from typing import Any

_CHUNK_RE = re.compile(
    r'<script\s+type="application/octet-stream"\s+data-cmm-chunk="([^"]+)">([A-Za-z0-9+/=]*)</script>'
)
_SCENE_TAG_START = '<script type="application/json" id="cmm-scene">'


def read_export_html(html: str | bytes) -> dict[str, Any]:
    """从分块离线 HTML 中还原逻辑场景结构（供测试与诊断工具校验）。"""
    text = html if isinstance(html, str) else bytes(html).decode("utf-8")
    start = text.find(_SCENE_TAG_START)
    if start < 0:
        marker = "<script>window.__CSL_SCENE__="
        start = text.find(marker)
        end = text.find(";</script>", start + len(marker))
        if start < 0 or end < 0:
            raise ValueError("Missing cmm-scene metadata block")
        return json.loads(text[start + len(marker):end])
    start += len(_SCENE_TAG_START)
    end = text.find("</script>", start)
    if end < 0:
        raise ValueError("Unterminated cmm-scene metadata block")
    meta = json.loads(text[start:end])
    chunks = dict(_CHUNK_RE.findall(text[end:]))

    def build_embedded(info: dict[str, Any], prefix: str) -> dict[str, Any]:
        src_prefix = f"{prefix}source:"
        img_prefix = f"{prefix}image:"
        sources = {name: {"gzip": chunks[src_prefix + name]} for name in info.get("sources", ())}
        images = {
            name: f"data:{mime};base64,{chunks[img_prefix + name]}"
            for name, mime in info.get("images", {}).items()
        }
        return {
            "sources": sources,
            "images": images,
            "poiAtlasIndex": info.get("poiAtlasIndex", {}),
        }

    result: dict[str, Any] = {
        "manifest": meta["manifest"],
        "embedded": build_embedded(meta, ""),
    }
    if "pairedTheme" in meta:
        p_meta = meta["pairedTheme"]
        result["pairedTheme"] = {
            "dark": p_meta["dark"],
            "manifest": p_meta["manifest"],
            "embedded": build_embedded(p_meta, "paired-"),
        }
    return result
