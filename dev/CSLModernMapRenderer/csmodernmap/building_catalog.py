"""建筑列表只按现有父子关系归并，不依赖预览可见性。"""
from pathlib import Path

from . import i18n
from .building_categories import building_categories
from .building_names import BuildingNames
from .natural_landscape import is_natural_landscape
from .preview_scene import _polygon_geometry, _building_properties
from .services.poi.facility import building_components


class BuildingCatalog:
    def __init__(self, document, use_game_names=False):
        self.document = document
        self.use_game_names = use_game_names
        self.names = BuildingNames(document.buildings, use_game_names)
        self.groups, _, _ = building_components(self.names.buildings)
        game = document.metadata.origin.game.lower()
        self.groups = {root: items for root, items in self.groups.items()
                       if not is_natural_landscape(self.names.buildings[root], game)}
        self.roots = {item.id: root for root, items in self.groups.items() for item in items}
        self.categories = building_categories(document)

    def rows(self, style=None):
        from .poi_color import POIColorResolver
        from .services.poi.direct_mapping import entry_key
        style = style or {}
        resolver = POIColorResolver({**style.get("poi_icons", {}),
                                    "_poi_mapping_override": style.get("_poi_mapping_override")})
        game = self.document.metadata.origin.game.lower()
        icons = {}
        rows = []
        for root, members in self.groups.items():
            building = self.names.buildings[root]
            key = entry_key(game, building.category_id)
            if key not in icons:
                filename = resolver.icon_map.icon_path(key)
                icons[key] = Path(filename).as_uri() if filename else ""
            name = self.names.building(building)
            category = self.categories[root]
            rows.append({
                "id": root, "name": name.text, "nameSource": name.source,
                "category": category, "categoryName": i18n.tr("building.category." + category),
                "iconPath": icons[key],
                "memberNames": {str(item.id): name.text if item.id == root else self.names.building(item).text
                                for item in members},
                "memberIds": [item.id for item in members],
            })
        return rows

    def geometry(self, root):
        polygons = []
        for item in self.groups[root]:
            geometry = _polygon_geometry(item.footprint.points)
            if geometry is not None:
                polygons.append(geometry["coordinates"])
        return {"type": "MultiPolygon", "coordinates": polygons}

    def selection(self, building_id, style):
        if type(building_id) is not int or building_id not in self.roots:
            raise ValueError("Unknown building ID")
        root = self.roots[building_id]
        item = self.names.buildings[root]
        from .poi_color import POIColorResolver
        resolver = POIColorResolver({**style.get("poi_icons", {}),
                                     "_poi_mapping_override": style.get("_poi_mapping_override")})
        props = {"featureId": f"building:{root}", "groupMemberCount": len(self.groups[root]),
                 **_building_properties(item, self.names.building(item).text, self.categories[root],
                                        resolver, self.document.metadata.origin.game.lower())}
        feature = {"type": "Feature", "id": props["featureId"],
                   "properties": props, "geometry": self.geometry(root)}
        return {"objectType": "building", "styleLayer": "building", "source": "building-catalog",
                "layerId": "buildings", "featureId": props["featureId"],
                "geometryType": "MultiPolygon", "properties": props, "feature": feature,
                "members": [{"id": child.id, "name": self.names.building(child).text,
                             "categoryName": i18n.tr("building.category." + self.categories[child.id])}
                            for child in self.groups[root] if child.id != root]}

    def highlight(self, category):
        if not isinstance(category, str) or category not in set(self.categories.values()):
            raise ValueError("Unknown building category")
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": {"buildingId": root}, "geometry": self.geometry(root)}
            for root in self.groups if self.categories[root] == category]}
