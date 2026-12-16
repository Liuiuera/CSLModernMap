"""Deterministic map for theme parity and native editor checks (not a city)."""
import numpy as np

from csmodernmap.cmm import Grid, Label, MapDocument, Terrain, Vec2


def theme_editor_document():
    heights = np.tile(np.linspace(0, 650, 64, dtype=np.float32), (64, 1))
    def grid(values):
        return Grid(rows=64, cols=64, origin=Vec2(0, 0), cell=20, _values=values)

    nodes, networks, buildings = [], [], []
    for i in range(15):
        level, mode = i % 5, i // 5
        key = ("Motorway", "Main Road", "Small Road", "Airport Area Runway", "Pedestrian Path")[level]
        z = 80 + i * 76
        points = [[50, mode * 10, z], [1230, mode * 10, z]]
        hint = ("GROUND", "ELEVATED", "TUNNEL")[mode]
        for j, point in enumerate(points):
            nodes.append(dict(id=i * 2 + j + 1, pos=point, mode_hint=hint))
        networks.append(dict(id=i+1, start_id=i*2+1, end_id=i*2+2, name=key, mode=hint,
            kind="BEAUTIFICATION" if level == 4 else "ROAD",
            level=("HIGHWAY", "MAIN", "BRANCH", "SPECIAL", "BEAUTIFICATION")[level],
            display_name=f"验证道路 {i+1}", width=24 if level == 1 else 16, geometry=points))
    for i in range(20):
        x, z = 260 + (i % 4)*200, 130 + (i//4)*215
        buildings.append(dict(id=i+1, service="Residential", role="RESIDENTIAL",
                              footprint=[[x,z], [x+55,z], [x+55,z+45], [x,z+45]]))
    doc = MapDocument.from_dict(dict(metadata={"origin": {"game": "cs1", "source_name": "主题验证合成地图"}},
                                     nodes=nodes, networks=networks, buildings=buildings))
    doc.terrain = Terrain(height=grid(heights), water_depth=grid(np.zeros_like(heights)),
                          cell=20, rows=64, cols=64)
    # Canonical labels exercise the current shared placement/paint pipeline.
    doc.derived.labels = [Label.from_dict({"id": 9001, "type": "DISTRICT_NAME", "source": "CUSTOM",
        "text": "人民广场", "ref_kind": "district", "ref_id": 1,
        "position": {"kind": "POINT", "x": 640, "z": 640}, "priority": 100,
        "style_ref": "labels.district"})]
    return doc
