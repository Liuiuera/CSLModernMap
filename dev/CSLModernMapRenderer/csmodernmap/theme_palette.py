"""提供原生界面共享的主题图库配色。"""

_COLOR_PATHS = {
    "ground": "canvas.background",
    "green": "forest.color",
    "water": "water.color",
    "water_edge": "water.border",
    "road": "roads.highway.fill",
    "road_edge": "roads.highway.border",
    "road2": "roads.main.fill",
    "road2_edge": "roads.main.border",
    "building": "buildings.default",
    "building_edge": "buildings.border",
}

def theme_palette(stem: str) -> dict:
    """读取构建内置主题缩略图所需的配色。"""
    from ._paths import resource_dir
    from .style import load_style

    source = resource_dir("styles") / f"{stem}.yaml"
    style = load_style(str(source))
    # 明亮地图省略默认建筑填色。旧主题省略次干道时沿用高速配色。
    defaults = {
        "building": "#E6E8EE",
        "road2": style.get("roads.highway.fill"),
        "road2_edge": style.get("roads.highway.border"),
    }
    colors = {}
    for name, path in _COLOR_PATHS.items():
        value = style.get(path, defaults.get(name))
        if value is None:
            raise ValueError(f"{source}: missing color {path}")
        colors[name] = value
    return colors
