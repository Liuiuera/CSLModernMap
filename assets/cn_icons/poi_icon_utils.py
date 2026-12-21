"""查询内置 POI 图标和游戏映射，按主题读取独立 PNG。"""
import json
import os

from PIL import Image


class POIIconMap:
    def __init__(self, json_path, mapping_path=None, appearance="light"):
        if appearance not in ("light", "dark", "line"):
            raise ValueError("Unknown icon appearance: " + str(appearance))
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data["meta"].get("storage") != "files":
            raise ValueError("POI icon library must use standalone files")

        self.appearance = appearance
        self.base_dir = os.path.dirname(os.path.abspath(json_path))
        self.library = os.path.basename(self.base_dir)
        self.mapping_path = mapping_path
        self.direct_mapping = None
        self.icons = data["icons"]
        self._by_id = {icon["id"]: icon for icon in self.icons}
        self._by_file = {icon["file"]: icon for icon in self.icons}

    def get_icon(self, icon_id):
        if "::" in icon_id:
            if self.direct_mapping is None:
                from csmodernmap.services.poi.direct_mapping import load_mapping
                self.direct_mapping = load_mapping(self.mapping_path)
            entry = self.direct_mapping.get(icon_id)
            filename = (entry["icons"].get(self.library, "")
                        if entry and entry["display"] else "")
            return self._by_file.get(filename) if filename else None
        return self._by_file.get(icon_id) or self._by_id.get(icon_id)

    def is_hidden(self, icon_id):
        """Return whether this icon key explicitly suppresses POI rendering."""
        info = self.get_icon(icon_id)
        return info is None or bool(info.get("hidden", False))

    def icon_status(self, icon_id):
        """Distinguish intentional text-only entries from missing artwork."""
        info = self.get_icon(icon_id)
        if "::" in icon_id:
            entry = self.direct_mapping.get(icon_id)
            if entry is not None:
                if not entry["display"]:
                    return "hidden"
                if not entry["icons"][self.library]:
                    return "empty"
        if info is None:
            return "missing"
        return "hidden" if info.get("hidden", False) else "visible"

    def icon_path(self, icon_id):
        info = self.get_icon(icon_id)
        if not info or info.get("hidden", False):
            return None

        directory = self.base_dir if self.appearance == "light" else os.path.join(self.base_dir, self.appearance)
        filename = os.path.abspath(os.path.join(directory, info["file"]))
        if os.path.commonpath([self.base_dir, filename]) != self.base_dir:
            raise ValueError("Icon file escapes library directory")
        return filename

    def render_icon(self, icon_id):
        filename = self.icon_path(icon_id)
        if filename is None:
            return None
        with Image.open(filename) as source:
            return source.convert("RGBA")
