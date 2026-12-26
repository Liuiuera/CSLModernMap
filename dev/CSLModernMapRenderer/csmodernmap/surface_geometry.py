"""Shared polygon conversion for roads and facility zones."""
import shapely as sh


def polygon_parts(geometry):
    """Drop zero-area line/point contacts, including those left by repairs."""
    if geometry.geom_type == "Polygon":
        if not geometry.is_empty:
            yield geometry
    elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in geometry.geoms:
            yield from polygon_parts(part)


def surface(points):
    if len(points) < 3:
        return sh.Polygon()
    polygon = sh.Polygon(points)
    if polygon.is_valid:
        return polygon
    return sh.union_all(list(polygon_parts(sh.make_valid(polygon))))


def polygon_rings(geometry):
    """Explicit closed shell and holes for GeoJSON and compound raster paths."""
    return tuple((tuple(poly.exterior.coords), *(tuple(h.coords) for h in poly.interiors))
                 for poly in polygon_parts(geometry))
