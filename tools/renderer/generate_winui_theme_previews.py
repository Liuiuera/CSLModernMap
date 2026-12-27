"""Generate the built-in vector theme icons shared by WinUI and macOS."""

import argparse
from pathlib import Path
import sys


RENDERER = Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer"
sys.path.insert(0, str(RENDERER))

from csmodernmap.engine.theme_catalog import THEME_CHOICES
from csmodernmap.theme_palette import theme_palette
from csmodernmap.thumbnail_pdf import ThumbnailPage


def theme_thumb(stem: str) -> bytes:
    colors = theme_palette(stem)
    page = ThumbnailPage(76, 38, color=colors["ground"])

    west = "-2 -2 m 30 -2 l 36 6 28 10 20 12 c 12 14 4 16 -2 17 c h"
    east = "56 -2 m 78 -2 l 78 6 l 70 8 62 7 56 4 c h"
    page.fill_path(west, colors["green"])
    page.fill_path(east, colors["green"])

    river = "-2 33 m 16 28 24 38 42 33 c 58 28.5 62 22 78 23 c"
    page.stroke_path(river, colors["water_edge"], 7)
    page.stroke_path(river, colors["water"], 4.4)

    blocks = "40 5 7 5 re 49.5 4 6 4.5 re 43 12.5 6 4.5 re 52 11 6 4.5 re"
    page.fill_path(blocks, colors["building"], border=colors["building_edge"], width=0.7)

    main = "-2 22 m 18 18 44 10 78 5 c"
    page.stroke_path(main, colors["road_edge"], 4.2)
    page.stroke_path(main, colors["road"], 2.6)

    branch = "34 -2 m 46 40 l"
    page.stroke_path(branch, colors["road2_edge"], 2.4)
    page.stroke_path(branch, colors["road2"], 1.3)
    return page.encode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    for _, stem in THEME_CHOICES:
        if stem != "satellite":
            (output / f"{stem}.pdf").write_bytes(theme_thumb(stem))


if __name__ == "__main__":
    main()
