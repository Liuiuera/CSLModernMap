"""Transport label fonts reuse one render's cache with the shared loader's signature."""
from unittest.mock import create_autospec

from csmodernmap.layers import transport_layer


def test_transport_font_cache_uses_final_pixel_size_family_and_weight(monkeypatch):
    loader = create_autospec(transport_layer.load_pillow_font, side_effect=lambda *a, **kw: object())
    monkeypatch.setattr(transport_layer, "load_pillow_font", loader)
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
