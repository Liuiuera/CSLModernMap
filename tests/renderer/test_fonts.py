"""主题字体选择与 YAML 值转换测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = (Path(__file__).resolve().parents[2] / "dev/CSLModernMapRenderer")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import csmodernmap.fonts as fonts  # noqa: E402
from csmodernmap.fonts import (  # noqa: E402
    available_font_options,
    font_family_label,
    font_value_from_label,
    load_pillow_font,
    resolve_font_face,
)


class FontOptionsTest(unittest.TestCase):
    def test_common_font_is_selectable_and_round_trips_to_yaml_value(self):
        options = available_font_options()
        values = {value for value, _label in options}
        self.assertIn("SimHei", values)
        self.assertIn("Microsoft YaHei", values)

        label = font_family_label("SimHei", options)
        self.assertNotEqual(label, "SimHei")
        self.assertEqual(font_value_from_label(label, options), "SimHei")

    def test_unknown_existing_font_is_preserved_as_a_choice(self):
        options = available_font_options("ProjectFont")
        self.assertEqual(options[0], ("ProjectFont", "当前字体 (ProjectFont)"))
        label = font_family_label("ProjectFont", options)
        self.assertEqual(font_value_from_label(label, options), "ProjectFont")

    @unittest.skipUnless(sys.platform in ("darwin", "win32"), "requires native system fonts")
    def test_platform_default_is_a_selectable_system_family(self):
        self.assertIn(fonts._norm(fonts._DEFAULT), fonts._system_families())
        face = resolve_font_face()
        self.assertTrue(face.path.is_file())
        font = load_pillow_font(18)
        self.assertEqual(font.index, face.index)
        self.assertGreater(font.getlength("中文预览"), 0)

    def test_one_platform_substitution_for_unavailable_family(self):
        with patch.object(fonts, "custom_font_path", return_value=None), \
             patch.object(fonts, "_DEFAULT", "System"), \
             patch.object(fonts, "_system_match", side_effect=[None, (Path("system.ttc"), 2)]) as match:
            face = resolve_font_face("Absent", bold=True)
            self.assertTrue(face.substituted)
            self.assertEqual([c.args for c in match.call_args_list], [("Absent", True), ("System", True)])

    def test_collection_indices_distinguish_weights_in_layer_cache(self):
        cache = {}
        with patch.object(fonts, "custom_font_path", return_value=None), \
             patch.object(fonts, "_system_match", side_effect=lambda name, bold: (Path("shared.ttc"), 8 if bold else 2)), \
             patch.object(fonts.ImageFont, "truetype", side_effect=lambda *a, index: index) as load:
            for bold, expected in ((False, 2), (True, 8), (False, 2)):
                self.assertEqual(load_pillow_font(20, "Example", bold, cache=cache), expected)
            self.assertEqual(load.call_count, 2)


if __name__ == "__main__":
    unittest.main()
