"""用户自定义字体目录（custom_fonts/）自动识别与回退的单元测试。

随包不再分发苹方等专有字体；用户把自行获取的字体放入 exe 旁的
custom_fonts/，程序按族名/文件名自动识别并优先生效于系统字体。
"""
import os
from unittest.mock import patch
import shutil

import pytest

from csmodernmap import fonts


@pytest.fixture
def custom_fonts(tmp_path, monkeypatch):
    """把 fonts.user_fonts_dir 指向临时 custom_fonts/ 目录，并清空缓存。"""
    d = tmp_path / "custom_fonts"
    d.mkdir()
    monkeypatch.setattr(fonts, "user_fonts_dir", lambda: d)
    fonts._custom_fonts.cache_clear()
    yield d
    fonts._custom_fonts.cache_clear()


def _windows_arial() -> str:
    base = os.environ.get("WINDIR", r"C:\Windows")
    return os.path.join(base, "Fonts", "arial.ttf")


def _drop_arial(custom_fonts) -> str:
    src = _windows_arial()
    if not os.path.isfile(src):
        pytest.skip(f"缺少系统字体 {src}")
    target = custom_fonts / "MyArial-Regular.ttf"
    shutil.copy(src, target)
    return str(target)


def test_resolve_custom_font_by_family(custom_fonts):
    """用户放入字体后，按族名解析优先命中 custom_fonts/ 而非系统字体。"""
    target = _drop_arial(custom_fonts)
    assert fonts.resolve_font_face("arial").path == __import__("pathlib").Path(target)


def test_resolve_custom_font_by_filename(custom_fonts):
    """主题直接写文件名时也能识别。"""
    target = _drop_arial(custom_fonts)
    path = fonts.resolve_font_face("MyArial-Regular.ttf").path
    assert path is not None
    assert str(path) == target


def test_custom_font_bold_falls_back_to_regular(custom_fonts):
    """未放入粗体字重时，粗体请求回退到同一族的常规字重。"""
    target = _drop_arial(custom_fonts)
    assert os.path.abspath(str(fonts.resolve_font_face("arial", bold=True).path)) == \
        os.path.abspath(target)


def test_custom_font_appears_in_options(custom_fonts):
    """放入的字体族会出现在主题编辑器下拉中。"""
    _drop_arial(custom_fonts)
    labels = [item["label"] for item in fonts.FontPicker().options]
    assert any("Arial" in lab for lab in labels)


def test_custom_font_skips_system_matching(custom_fonts):
    target = _drop_arial(custom_fonts)
    with patch.object(fonts, "_system_match") as system:
        face = fonts.resolve_font_face("Arial")
        assert str(face.path) == target and not face.substituted
        system.assert_not_called()


def test_no_custom_font_falls_back_to_system(custom_fonts):
    """未放入苹方时不再内附：解析结果绝不来自 custom_fonts/。"""
    face = fonts.resolve_font_face("PingFang SC")
    assert face is None or not str(face.path).startswith(str(custom_fonts))
