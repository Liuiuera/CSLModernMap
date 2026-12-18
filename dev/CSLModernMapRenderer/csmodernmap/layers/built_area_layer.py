"""建成区底色图层。默认与预览共用距离场，显式指定 legacy 的主题保留矢量轮廓。"""
from __future__ import annotations

from ..style import hex_to_rgb

import numpy as np
import aggdraw

from ..path_model import chaikin
from ..built_area import CONTOUR_UPSCALE, _poly_centroid, built_surface_options, compute_built_area_rings
from ..terrain import elevation_rgb, elevation_table
from ..services.surface_renderer import composite_distance_fill
from .base import Layer, RenderContext
from ..i18n import tr

class BuiltAreaLayer(Layer):
    """分别支持距离场和显式选择的矢量样式。"""

    name = "built_area"
    # 水面尚未迁入 Surface 前保持连续底图顺序：terrain -> built -> water。
    # Surface Renderer 自身按条带采样，不会创建整幅 float32 中间数组。
    full_canvas = True

    def render(self, ctx: RenderContext, document) -> None:
        """根据建成区模型绘制连续的城市底色。"""
        cfg = ctx.style.get("built_area", {})
        if not cfg or not cfg.get("enabled", True):
            return
        if not document.buildings and not cfg.get("include_parks", False):
            return

        options = built_surface_options(cfg)
        if options is not None:
            from ..cmm import DocumentSession

            model = (ctx.session or DocumentSession(document)).surface_model(options)
            fill = cfg.get("color") or ctx.style.get("canvas.background", "#F6F7F9")
            edge_meters = (float(cfg.get("edge_meters", 0.0) or 0.0)
                           if ctx.style.get("terrain.elevation_mode") == "continuous" else 0.0)
            composite_distance_fill(
                ctx.image, model.built_area_distance, model.world_transform, ctx.transform,
                hex_to_rgb(str(fill)),
                buffer_meters=0.0 if options["include_parks"] else float(cfg.get("buffer_meters", 60.0)),
                edge_meters=edge_meters, opacity=float(cfg.get("opacity", 1.0)),
            )
            ctx.report(1.0, tr("gui.progress.built_area.surface"))
            return

        # 网格单元按输出密度自适应：小图用大 cell（整图计算快），大图用小 cell 保轮廓精度。
        # ctx.final_zoom = 输出边长/4096（1024→0.25、4096→1、16K→4）；
        # 基准 cell 8m → cell = 8/zoom，clamp [4, 32]（1024→32m、4096→8m、16K→4m）。
        base_cell = float(cfg.get("cell_meters", 8.0) or 8.0)
        zoom = float(getattr(ctx, "final_zoom", 1.0) or 1.0) or 1.0
        cell_m = min(max(base_cell / zoom, 4.0), 32.0)
        regions, rings = compute_built_area_rings(
            document,
            cell_meters=cell_m,
            buffer_meters=float(cfg.get("buffer_meters", 60.0)),
            exclude_services=cfg.get("exclude_services") or None,
            include_parks=bool(cfg.get("include_parks", False)),
            contour_upscale=int(cfg.get("contour_upscale", CONTOUR_UPSCALE) or 1),
            smooth_blur=float(cfg.get("smooth_blur", 1.0) or 0.0),
            world_x0=ctx.world_x0,
            world_z0=ctx.world_z0,
            world_x1=ctx.world_x1,
            world_z1=ctx.world_z1,
        )
        if not rings:
            return
        ctx.report(0.25, tr("gui.progress.built_area.outline"))
        smooth_iters = int(cfg.get("smooth_iters", 3) or 0)

        fill_cfg = cfg.get("color") or ctx.style.get("canvas.background", "#F6F7F9")
        fill = hex_to_rgb(str(fill_cfg))

        hole_idx = set()
        for reg in regions:
            hole_idx.update(reg["holes"])

        terrain = document.terrain
        heights = terrain.height.values
        table = elevation_table(ctx) if hole_idx and heights is not None else None
        if table is not None:
            gh, gw = heights.shape

        agg = aggdraw.Draw(ctx.image)
        _n_ring = max(len(rings), 1)
        for i, ring in enumerate(rings):
            if i % 4 == 0 or i == _n_ring - 1:
                ctx.report(0.3 + 0.65 * (i + 1) / _n_ring,
                           tr("gui.progress.built_area.fill", i=i + 1, n=_n_ring))
            color = fill
            if table is not None and len(table[0]) and i in hole_idx:
                cx, cz = _poly_centroid(ring)
                col = min(max(int((cx - terrain.origin.x) / terrain.cell), 0), gw - 1)
                row = min(max(int((cz - terrain.origin.z) / terrain.cell), 0), gh - 1)
                h = np.float32(float(heights[row, col]) - document.sea_level)
                color = tuple(map(int, elevation_rgb(np.asarray(h), *table)))
            pts = [ctx.transform(float(p[0]), float(p[1])) for p in ring]
            pts = chaikin(pts, iterations=smooth_iters)
            if len(pts) < 3:
                continue
            coords = tuple(v for xy in pts for v in xy)
            agg.polygon(coords, None, aggdraw.Brush(color))
        agg.flush()
        ctx.report(1.0, tr("gui.progress.built_area.done"))
