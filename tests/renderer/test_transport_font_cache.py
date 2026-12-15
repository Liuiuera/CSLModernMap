"""Transport labels share the Pillow cache keyed by pixel size, family and weight."""
from pathlib import Path
from unittest.mock import Mock

from csmodernmap import fonts
from csmodernmap.layers import transport_layer


def test_transport_font_cache_uses_final_pixel_size_family_and_weight(monkeypatch):
    # 缓存位于 load_pillow_font 内，在实际创建 Pillow 字体的边界计数。
    loader = Mock(side_effect=lambda *a, **kw: object())
    monkeypatch.setattr(fonts.ImageFont, "truetype", loader)
    monkeypatch.setattr(fonts, "resolve_font_face",
                        lambda name, bold: fonts.FontFace(Path(name + ".ttc"), int(bold)))
    layer = transport_layer.TransportLayer()
    layer._font_family = "SimHei"
    layer._font_cache = {}
    normal = layer._get_font(4)
    assert layer._get_font(6.2) is normal
    assert layer._get_font(4, minimum_size=1) is not normal
    assert layer._get_font(6, bold=True) is not normal
    layer._font_family = "Arial"
    assert layer._get_font(6) is not normal
    assert loader.call_count == 4
    assert [(call.args, call.kwargs["index"]) for call in loader.call_args_list] == [
        (("SimHei.ttc", 6), 0), (("SimHei.ttc", 4), 0),
        (("SimHei.ttc", 6), 1), (("Arial.ttc", 6), 0),
    ]
