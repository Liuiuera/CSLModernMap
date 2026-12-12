"""为 WinUI 提供不依赖 Qt 的工作流适配。"""
from __future__ import annotations


def theme_palettes(params):
    from .engine.theme_catalog import THEME_CHOICES
    from .theme_palette import theme_palette
    return {stem: theme_palette(stem) for _, stem in THEME_CHOICES}
