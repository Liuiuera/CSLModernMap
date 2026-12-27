"""Generate WinUI theme gallery images from the shared theme palette."""
import sys
from pathlib import Path

import aggdraw
from PIL import Image

render_dir = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"
sys.path.insert(0, str(render_dir))

from csmodernmap.engine.theme_catalog import THEME_CHOICES
from csmodernmap.theme_palette import theme_palette


def theme_thumb(stem: str) -> Image.Image:
    """Supersample the shared 76 × 38 miniature at four times its final size."""
    colors = theme_palette(stem)
    canvas = Image.new("RGB", (304, 152), colors["ground"])
    draw = aggdraw.Draw(canvas)
    draw.settransform((4, 0, 0, 0, 4, 0))

    def paint(path, fill=None, stroke=None, width=1):
        draw.symbol((0, 0), aggdraw.Symbol(path),
                    aggdraw.Pen(colors[stroke], width) if stroke else None,
                    aggdraw.Brush(colors[fill]) if fill else None)

    paint("M-2,-2 L30,-2 C36,6 28,10 20,12 C12,14 4,16 -2,17 Z", "green")
    paint("M56,-2 L78,-2 L78,6 C70,8 62,7 56,4 Z", "green")
    river = "M-2,33 C16,28 24,38 42,33 C58,28.5 62,22 78,23"
    paint(river, stroke="water_edge", width=7)
    paint(river, stroke="water", width=4.4)
    for x, y, w, h in [(40, 5, 7, 5), (49.5, 4, 6, 4.5), (43, 12.5, 6, 4.5), (52, 11, 6, 4.5)]:
        draw.rectangle((x, y, x+w, y+h), aggdraw.Pen(colors["building_edge"], .7),
                       aggdraw.Brush(colors["building"]))
    main = "M-2,22 C18,18 44,10 78,5"
    branch = "M34,-2 L46,40"
    paint(main, stroke="road_edge", width=4.2)
    paint(main, stroke="road", width=2.6)
    paint(branch, stroke="road2_edge", width=2.4)
    paint(branch, stroke="road2", width=1.3)
    draw.flush()
    return canvas.resize((76, 38), Image.Resampling.LANCZOS)


def main() -> None:
    output = render_dir / "winui" / "Assets" / "Themes"
    output.mkdir(parents=True, exist_ok=True)
    for _, stem in THEME_CHOICES:
        image = theme_thumb(stem)
        image.save(output / f"{stem}.png")
        image.save(render_dir.parent / "CSLModernMapRenderer.macOS" / "Resources" / "Themes" / f"{stem}.png")


if __name__ == "__main__":
    main()
