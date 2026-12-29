"""Small authoritative road scenes shared by geometry and browser checks."""
import shapely as sh
from csmodernmap.cmm import MapDocument, Polygon, Vec2
from csmodernmap.preview_road_order import _rings
from csmodernmap.road_geometry import build_road_scene

def scene_from_lines(lines, *, surfaces=True, width=6):
    nodes, networks = [], []
    for i, points in enumerate(lines, 1):
        start, end = 2*i-1, 2*i
        nodes.extend([dict(id=start, pos=points[0]), dict(id=end, pos=points[-1])])
        networks.append(dict(id=i, kind="ROAD", start_id=start, end_id=end,
                             geometry=points, mode="GROUND", width=width, level="LOCAL"))
    document = MapDocument.from_dict(dict(nodes=nodes, networks=networks))
    if surfaces:
        for network in document.networks:
            line = sh.LineString([(p.x, p.z) for p in network.geometry.points])
            path = line.buffer(width / 2, cap_style="square", join_style="bevel")
            network.footprint = Polygon(tuple(Vec2(*p) for p in _rings(path)[0]))
    return build_road_scene(document)
