"""通过统一标注流程绘制底图文字。

目前接入道路名和行政区名；交通标注及 POI 附属名称使用各自的绘制入口。"""
from __future__ import annotations

from typing import Any
from dataclasses import replace
from copy import deepcopy
import math

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from ..fonts import load_pillow_font, resolve_text_font
from ..cmm.model import RenderJob
from ..labeling import LabelPipeline, visibility_overrides
from ..labeling.road_paths import STRAIGHT_RATIO, StraightRun
from ..style import hex_to_rgba
from .base import Layer, RenderContext


def _straight_transform(strips, th):
    """返回弦中点、对应的文字 u 和弦的单位向量，或回退到逐条带采样。"""
    ratio = STRAIGHT_RATIO
    eps = 1e-8
    if (len(strips) < 3 or not math.isfinite(th) or th <= 0
            or not math.isfinite(ratio) or ratio < 0):
        return None
    x0, y0, _, offset0, span0 = strips[0]
    x1, y1, _, offset1, span1 = strips[-1]
    u0, u1 = offset0 + span0/2, offset1 + span1/2
    arc = u1 - u0
    dx, dy = x1 - x0, y1 - y0
    chord = math.hypot(dx, dy)
    if not (math.isfinite(chord) and math.isfinite(arc) and chord > eps and arc > eps):
        return None
    # 不拉伸文字去补偿弧弦差。即使文字较高，也拒绝明显转弯或折返。
    # 按当前渲染像素限制条带中心到弦的垂距，最多允许接近 1 px。
    limit = min(th * ratio, 1.0)
    if not -eps <= arc - chord <= (eps if ratio == 0 else min(limit, 0.02 * arc)):
        return None
    c, s = dx / chord, dy / chord
    min_cos = math.cos(math.radians(15))
    last_projection = -math.inf
    expected = offset0
    for x, y, angle, offset, span in strips:
        if (not all(map(math.isfinite, (x, y, angle, offset, span)))
                or span <= 0 or abs(offset - expected) > eps):
            return None
        expected = offset + span
        px, py = x - x0, y - y0
        projection = px*c + py*s
        distance = abs(py*c - px*s)
        if not projection > last_projection:
            return None
        last_projection = projection
        a = math.radians(angle)
        ca, sa = math.cos(a), math.sin(a)
        if ca*c + sa*s < min_cos:
            return None
        if ratio == 0:
            if (distance > eps or abs(projection - (offset + span/2 - u0)) > eps
                    or abs(ca*s - sa*c) > eps):
                return None
        elif not distance < limit:
            return None
    # 末条带可能只有一个像素宽，不能假定 u 中点等于整段文字宽度的一半。
    return x0 + dx/2, y0 + dy/2, u0 + arc/2, c, s


def _text_image(font, text, bbox, stroke, fill, stroke_fill, pad, blur):
    image = Image.new("RGBA", (bbox[2]-bbox[0]+2*pad, bbox[3]-bbox[1]+2*pad))
    pos = (pad-bbox[0], pad-bbox[1])
    fill_rgba, stroke_rgba = hex_to_rgba(fill), hex_to_rgba(stroke_fill)
    if blur == 0 and fill_rgba[3] == stroke_rgba[3] == 255:
        ImageDraw.Draw(image).text(pos, text, font=font, fill=fill_rgba,
                                  stroke_width=stroke, stroke_fill=stroke_rgba)
        return image
    glyph = Image.new("L", image.size)
    ImageDraw.Draw(glyph).text(pos, text, font=font, fill=255)
    if stroke or blur:
        halo = Image.new("L", image.size)
        ImageDraw.Draw(halo).text(pos, text, font=font, fill=255,
                                 stroke_width=stroke, stroke_fill=255)
        # 硬描边排除字身；柔光晕保留完整轮廓，模糊后再叠加清晰文字。
        halo = (halo.filter(ImageFilter.GaussianBlur(blur)) if blur
                else ImageChops.subtract(halo, glyph))
        image.paste(stroke_rgba[:3] + (0,), (0, 0, image.width, image.height))
        image.putalpha(halo.point(lambda value: round(value * stroke_rgba[3] / 255)))
    ink = Image.new("RGBA", image.size, fill_rgba[:3] + (0,))
    ink.putalpha(glyph.point(lambda value: round(value * fill_rgba[3] / 255)))
    image.alpha_composite(ink)
    return image


def _resolve_size(val, raster_scale: float) -> float:
    return float(val) * raster_scale


class LabelLayer(Layer):
    """在标注系统完成收集、筛选和放置后绘制底图文字。"""

    name = "label"
    late = True

    def __init__(self, show_road_names: bool | None = None,
                 show_district_names: bool | None = None,
                 *, force_detail: bool = False, rule_overrides=(),
                 name_filters: dict[str, bool] | None = None,
                 render_job: RenderJob | None = None):
        super().__init__()
        # 显式参数转换为同一组标注规则。
        legacy = visibility_overrides(
            road=show_road_names,
            district=show_district_names,
        )
        self.rule_overrides = tuple(dict(item) for item in (rule_overrides or ())) + legacy
        self.name_filters = dict(name_filters or {})
        self.render_job = render_job
        self.force_detail = bool(force_detail)
        self._font_cache = {}
        self.ctx = None

    def _job(self, ctx: RenderContext) -> RenderJob:
        job = self.render_job or getattr(ctx, "render_job", None)
        if job is not None:
            return RenderJob(
                    kind=job.kind,
                    layers=job.layers,
                    canvas=job.canvas,
                    detail_mode=job.detail_mode,
                    derive_params={**job.derive_params,
                                   "use_game_names": bool(ctx.style.get("roads", {}).get("use_game_names", False)),
                                   **self.name_filters},
                    style_override=job.style_override,
                    rule_overrides=tuple(job.rule_overrides) + self.rule_overrides,
                )
        detail_mode = "detailed" if self.force_detail else getattr(
            ctx.detail_mode, "value", ctx.detail_mode)
        return RenderJob(
            kind="normal",
            layers=("label",),
            canvas={"width": ctx.image.width, "height": ctx.image.height,
                    "zoom": ctx.final_zoom},
            detail_mode=detail_mode,
            derive_params={"render_scale": ctx.zoom,
                           "use_game_names": bool(ctx.style.get("roads", {}).get("use_game_names", False)),
                           **self.name_filters},
            rule_overrides=self.rule_overrides,
        )

    def render(self, ctx: RenderContext, document) -> None:
        # 标签管线经 MapDocumentView 从 CMM 惰性取数。
        mapdata = ctx.session._legacy_view()
        self.ctx = ctx
        self.mapdata = mapdata
        self.render_scale = ctx.zoom / ctx.final_zoom
        self._aa_k = ctx.zoom / ctx.final_zoom if ctx.final_zoom else 1.0
        self._font_cache = {}
        if ctx.shared.get('artwork_capture') is not None:
            ctx.shared['base_text_metrics'] = self._artwork_metrics
        job = self._job(ctx)
        capture = ctx.shared.get('artwork_capture')
        if capture is not None and capture.draft:
            layout_style = deepcopy(ctx.style.get('labels', {}))
            for section in ('road', 'district'):
                cfg = layout_style.get(section, {})
                cfg.pop('color', None)
                cfg.pop('stroke', None)
            placement_job = job.to_dict()
            del placement_job['layers']
            key = {'job': placement_job, 'style': layout_style}
            cache = ctx.session.service_cache
            cached = cache.get('city.artwork.label-placement', key)
            if cached is not None:
                from ..labeling.style_resolver import resolve_with_override
                placements, summary = cached
                styles = {ref: resolve_with_override(ref, ctx.style, job.style_override)
                          for ref in {p.label.style_ref for p in placements}}
                self._paint(replace(p, style=styles[p.label.style_ref]) for p in placements)
                capture.diagnostics['baseLabels'] = summary
                return
        from ..labeling.collectors import DEFAULT_COLLECTORS, collect_road_names
        from ..labeling.model import LabelKind
        from ..labeling.road_paths import street_chains

        if growth := ctx.shared.get("city_growth"):
            index, stage = growth
            chains = {c.id: c for c in index.street_chains(ctx.session)
                      if index.segments.get(c.id, 100) <= stage}
            collectors = {}
        else:
            chains = {c.id: c for c in street_chains(mapdata)}
            collectors = DEFAULT_COLLECTORS.copy()
        # 采样与候选收集使用同一批链，成长模式仍只收道路名。
        ctx.shared["street_chains"] = chains
        collectors[LabelKind.ROAD_NAME] = lambda data, params: collect_road_names(
            data, params, chains=chains.values())
        pipeline = LabelPipeline(collectors=collectors)
        result = pipeline.run(
            mapdata,
            job,
            ctx.style,
            detail_policy=ctx.detail_policy,
            context=ctx,
            measure_text=self._text_width_px,
            painter=self._paint,
        )
        if capture is not None:
            capture.diagnostics['baseLabels'] = result.summary
            if capture.draft:
                cache.keep_only('city.artwork.label-placement', key)
                cache.put('city.artwork.label-placement', key, (result.placed, result.summary))

    def _paint(self, placements) -> None:
        # 先绘制低优先级再绘制高优先级，保持道路和行政区叠放顺序。
        ordered = sorted(placements, key=lambda item: item.label.priority)
        for placed in ordered:
            label = placed.label
            self._artwork_label = label
            cfg = dict(placed.style)
            blur = _resolve_size(cfg.get("stroke_blur", 0), self.render_scale)
            if not math.isfinite(blur) or blur < 0:
                raise ValueError("labels stroke_blur must be finite and nonnegative")
            if label.type == "DISTRICT_NAME":
                size = _resolve_size(cfg['size'], self.render_scale)
                stroke = _resolve_size(cfg.get("stroke_width", 2), self.render_scale)
                self._render_text(
                    (placed.x, placed.y), label.text, size,
                    cfg.get("color", "#32415A"), stroke,
                    cfg.get("stroke", "#FFFFFF"),
                    font_family=cfg.get("font"), bold=bool(cfg.get("bold", False)),
                    stroke_blur=blur,
                )
            elif label.type == "ROAD_NAME":
                metadata = placed.metadata
                size = float(metadata.get("size", _resolve_size(cfg.get("size", 16), self.render_scale)))
                stroke = float(metadata.get("stroke_width", _resolve_size(cfg.get("stroke_width", 2), self.render_scale)))
                self._render_text_run(
                    metadata["text_run"], placed.bbox, label.text, size,
                    cfg.get("color", "#505564"), stroke,
                    cfg.get("stroke", "#FFFFFF"),
                    font_family=cfg.get("font"),
                    stroke_blur=blur,
                )

    def _text_width_px(self, text: str, size: float,
                       font_family: str | None = None) -> float:
        if self.ctx.shared.get('artwork_capture') is not None:
            font = self._get_font(size*4, font_family, text=text, minimum_size=1)
            bbox = font.getbbox(text)
            return (bbox[2]-bbox[0])/4
        font = self._get_font(max(int(round(size)), 6), font_family, text=text)
        probe = ImageDraw.Draw(Image.new("RGBA", (4, 4), (0, 0, 0, 0)))
        bbox = probe.textbbox((0, 0), text, font=font)
        return float(bbox[2] - bbox[0])

    def _artwork_metrics(self, text, size, cfg, stroke):
        font = self._get_font(size*4, cfg.get('font'), text=text,
                              bold=bool(cfg.get('bold', False)), minimum_size=1)
        bbox = font.getbbox(text, stroke_width=max(round(stroke*4), 0))
        return (bbox[2]-bbox[0])/4, (bbox[3]-bbox[1])/4

    def _render_text_run(self, strips, bounds, text, size, fill, stroke_w,
                         stroke_fill, font_family=None, stroke_blur=0.0):
        capture = self.ctx.shared.get('artwork_capture')
        logical_strips = strips
        if capture is not None:
            strips = [(x*4, y*4, angle, offset*4, span*4) for x, y, angle, offset, span in strips]
            bounds = tuple(value*4 for value in bounds)
            size, stroke_w, stroke_blur = size*4, stroke_w*4, stroke_blur*4
        font = self._get_font(size, font_family, text=text, minimum_size=1 if capture else 6)
        stroke = max(int(round(stroke_w)), 0)
        bbox = font.getbbox(text, stroke_width=stroke)
        tw, th = bbox[2]-bbox[0], bbox[3]-bbox[1]
        pad = math.ceil(3 * stroke_blur)
        run = _text_image(font, text, bbox, stroke, fill, stroke_fill, pad, stroke_blur)
        bleed = 0 if capture is not None else math.ceil(pad * math.sqrt(2))
        left, top = int(np.floor(bounds[0]))-bleed, int(np.floor(bounds[1]))-bleed
        right, bottom = int(np.ceil(bounds[2]))+bleed, int(np.ceil(bounds[3]))+bleed
        if capture is not None and capture.draft:
            from ..artwork import image_resource
            from ..artwork_sampling import sample_path
            patch = sample_path(run, strips, (left, top, right, bottom), th, pad, 1)
            box = (left/4, top/4, right/4, bottom/4)
            details = capture.font_details(text, font) | {'text': text, 'fontSize': font.size/4,
                'strokeWidth': stroke/4, 'rasterScale': 4,
                'path': [list(strip) for strip in logical_strips]}
            recipe = {'source': image_resource(run, preview=False), 'strips': strips,
                      'bounds': (left, top, right, bottom), 'textHeight': th, 'pad': pad}
            capture.image(f'label:{self._artwork_label.id}', patch, box,
                          text_run=details, path_recipe=recipe)
            capture.diagnostics.setdefault('labelBoxes', []).append(
                {'id': self._artwork_label.id, 'type': self._artwork_label.type, 'box': box})
            run.close()
            patch.close()
            return
        yy, xx = np.mgrid[top:bottom, left:right].astype(float)
        transform = strips if isinstance(strips, StraightRun) else None
        if transform is None and capture is None:
            transform = _straight_transform(strips, th)
        if transform is not None:
            x, y, u_mid, c, s = transform
            dx, dy = xx-x, yy-y
            u = u_mid + dx*c + dy*s
            v = th/2 - dx*s + dy*c
        else:
            best = np.full(xx.shape, np.inf)
            u = np.zeros(xx.shape)
            v = np.zeros(xx.shape)
            # 逆向采样保留已经排版的文字和字距；单张栅格可避免旋转条带之间的接缝。
            for x, y, angle, offset, span in strips:
                dx, dy = xx-x, yy-y
                distance = dx*dx+dy*dy
                chosen = distance < best
                a = np.radians(angle)
                u[chosen] = offset+span/2 + dx[chosen]*np.cos(a)+dy[chosen]*np.sin(a)
                v[chosen] = th/2 - dx[chosen]*np.sin(a)+dy[chosen]*np.cos(a)
                best[chosen] = distance[chosen]
        u += pad
        v += pad
        tw, th = run.size
        valid = (u >= 0) & (v >= 0) & (u < tw-1) & (v < th-1)
        sx, sy = np.clip(u, 0, tw-1), np.clip(v, 0, th-1)
        ix, iy = sx.astype(int), sy.astype(int)
        fx, fy = (sx-ix)[..., None], (sy-iy)[..., None]
        pixels = np.asarray(run, dtype=float)
        # 对预乘透明度插值，使透明边缘保留原色。
        pixels[..., :3] *= pixels[..., 3:4]/255
        jx, jy = np.minimum(ix+1, tw-1), np.minimum(iy+1, th-1)
        out = ((pixels[iy, ix]*(1-fx)+pixels[iy, jx]*fx)*(1-fy)
               +(pixels[jy, ix]*(1-fx)+pixels[jy, jx]*fx)*fy)
        alpha = out[..., 3:4]
        out[..., :3] = np.divide(out[..., :3]*255, alpha,
                                 out=np.zeros_like(out[..., :3]), where=alpha > 0)
        out[~valid] = 0
        patch = Image.fromarray(np.uint8(np.clip(out, 0, 255)))
        if capture is not None:
            box = (left/4, top/4, right/4, bottom/4)
            run = capture.font_details(text, font) | {'text': text, 'fontSize': font.size/4,
                'strokeWidth': stroke/4, 'rasterScale': 4,
                'path': [list(strip) for strip in logical_strips]}
            capture.image(f'label:{self._artwork_label.id}', patch, box, text_run=run)
            capture.diagnostics.setdefault('labelBoxes', []).append(
                {'id': self._artwork_label.id, 'type': self._artwork_label.type, 'box': box})
            return
        if self.ctx.image.mode == "RGB":
            self.ctx.image.paste(patch, (left, top), patch)
        else:
            self.ctx.image.alpha_composite(patch, (left, top))

    def _get_font(self, size: float, font_family: str | None = None,
                  text: str | None = None, bold: bool = False,
                  minimum_size: int = 6) -> ImageFont.FreeTypeFont:
        size_px = max(int(round(size)), minimum_size)
        path = resolve_text_font(font_family, text=text, bold=bold)
        key = (size_px, str(path) if path is not None else "", bold)
        if key not in self._font_cache:
            if path is not None:
                try:
                    self._font_cache[key] = ImageFont.truetype(str(path), size_px)
                except OSError:
                    self._font_cache[key] = load_pillow_font(size_px, bold=bold)
            else:
                self._font_cache[key] = load_pillow_font(size_px, bold=bold)
        return self._font_cache[key]

    def _render_text(self, pos, text: str, size: float, fill: str,
                     stroke_w: float, stroke_fill: str, angle: float = 0.0,
                     font_family: str | None = None, bold: bool = False,
                     stroke_blur: float = 0.0) -> None:
        capture = self.ctx.shared.get('artwork_capture')
        if capture is not None:
            size, stroke_w, stroke_blur = size*4, stroke_w*4, stroke_blur*4
        font = self._get_font(size, font_family, text=text, bold=bold,
                              minimum_size=1 if capture else 6)
        stroke = max(int(round(stroke_w)), 0)
        probe = ImageDraw.Draw(Image.new("RGBA", (4, 4), (0, 0, 0, 0)))
        bbox = probe.textbbox((0, 0), text, font=font, stroke_width=stroke)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if tw <= 0 or th <= 0:
            return
        padding = 4*self.ctx.style.get('labels.padding', 4) if capture else self.ctx.style.get('labels.padding', 4)*self._aa_k
        pad = stroke + math.ceil(padding) + math.ceil(3 * stroke_blur)
        img = _text_image(font, text, bbox, stroke, fill, stroke_fill, pad, stroke_blur)
        if angle:
            # 双三次插值会使半透明文字的透明度过冲；旧版不透明路径保持原样。
            translucent = hex_to_rgba(fill)[3] < 255 or hex_to_rgba(stroke_fill)[3] < 255
            resample = Image.BILINEAR if translucent or stroke_blur else Image.BICUBIC
            img = img.rotate(-angle, expand=True, resample=resample)
        px, py = pos
        x = int(round(px - img.width / 2))
        y = int(round(py - img.height / 2))
        if capture is not None:
            box = (px-img.width/8, py-img.height/8, px+img.width/8, py+img.height/8)
            baseline = ((pad-bbox[0])/4+box[0], (pad-bbox[1]+font.getmetrics()[0])/4+box[1])
            run = capture.font_details(text, font) | {'text': text, 'fontSize': font.size/4,
                'advance': font.getlength(text)/4, 'baseline': list(baseline),
                'strokeWidth': stroke/4, 'rasterScale': 4}
            capture.image(f'label:{self._artwork_label.id}', img, box, text_run=run)
            capture.diagnostics.setdefault('labelBoxes', []).append(
                {'id': self._artwork_label.id, 'type': self._artwork_label.type, 'box': box})
            return
        if self.ctx.image.mode == "RGB":
            self.ctx.image.paste(img, (x, y), img)
        else:
            self.ctx.image.alpha_composite(img, (x, y))
