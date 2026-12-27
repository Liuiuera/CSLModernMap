"""独立乔木连片形成的林区底色。"""
from ..services.forest import EDGE, coverage, forest_surface
from ..services.surface_renderer import composite_distance_fill
from ..style import hex_to_rgba
from .base import Layer, RenderContext


class ForestLayer(Layer):
    name = "forest"
    full_canvas = True

    def render(self, ctx: RenderContext, document) -> None:
        if not document.trees or not document.trees.count:
            return
        from ..cmm import DocumentSession
        cfg = ctx.style.get("forest", {})
        field, world = forest_surface(ctx.session or DocumentSession(document), coverage(cfg))
        color = hex_to_rgba(cfg.get("color", "#B8DCA0"))
        composite_distance_fill(ctx.image, field, world, ctx.transform,
                                color[:3], buffer_meters=0, edge_meters=EDGE, opacity=color[3] / 255)
