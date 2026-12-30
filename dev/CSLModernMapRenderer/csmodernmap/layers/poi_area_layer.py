"""功能片区按全城密度生成，拼接瓦片共用边界。"""
import aggdraw

from ..building_categories import category_palette
from ..poi_color import get_poi_color_resolver, mix_color, poi_tint_base
from ..theme_contract import area_coverage, area_lighten
from ..spatial import intersects
from ..style import hex_to_rgb
from .base import Layer


class POIAreaLayer(Layer):
    name = "poi_area"

    def prepare(self, session, job):
        coverage = area_coverage(session._prepare_style.get("buildings", {}))
        self.areas = [(category, rings, building, (*rings[0].min(axis=0), *rings[0].max(axis=0)))
                      for category, rings, building in session.functional_areas(coverage)]

    def render(self, ctx, document):
        cfg = ctx.style.get("buildings", {})
        colors = category_palette(cfg)
        resolver = get_poi_color_resolver(ctx)
        game = document.metadata.origin.game.lower()
        amount = area_lighten(cfg)
        base = hex_to_rgb(poi_tint_base(ctx.style.data))
        canvas = aggdraw.Draw(ctx.image)
        for category, rings, building, bounds in self.areas:
            if not intersects(bounds, ctx.world_x0, ctx.world_z0, ctx.world_x1, ctx.world_z1):
                continue
            path = aggdraw.Path()
            for ring in rings:
                path.moveto(*ctx.transform(*ring[0]))
                for point in ring[1:]:
                    path.lineto(*ctx.transform(*point))
                path.close()
            if category in colors:
                rgb = hex_to_rgb(colors[category])
            elif resolved := resolver.building_color(building, game):
                rgb = resolved[1]
            else:
                rgb = hex_to_rgb(cfg["default"])
            canvas.path(path, None, aggdraw.Brush(mix_color(rgb, amount, base)))
        canvas.flush()
