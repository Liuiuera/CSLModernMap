"""Transport label fonts reuse one render's cache with the shared loader's signature."""
from unittest.mock import Mock

from csmodernmap import fonts
from csmodernmap.layers import transport_layer


def test_transport_font_cache_uses_final_pixel_size_family_and_weight(monkeypatch):
    loader = Mock(side_effect=lambda *a, **kw: object())
    monkeypatch.setattr(fonts, "resolve_font_face", lambda *a: None)
    monkeypatch.setattr(fonts.ImageFont, "load_default", loader)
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
