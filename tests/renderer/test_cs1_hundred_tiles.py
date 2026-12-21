"""Check CS1 maps with missing or unexpected tile counts."""
from pathlib import Path
import subprocess

from csmodernmap.cmm import load_document


def test_unknown_grid_fits_available_objects_without_claiming_81_tiles():
    from csmodernmap.cmm import MapDocument
    from csmodernmap.export_region import document_bounds
    from csmodernmap.map_extent import document_tile_grid, layer_grid_bounds
    doc = MapDocument.from_dict({
        "schema_version": "cmm-v1", "metadata": {"origin": {"game": "cs1"}},
        "extensions": {"map_tile_grid": {"source": "unavailable"}},
        "nodes": [{"id": 1, "pos": [9500, 0, 9300]}],
        "buildings": [{"id": 8, "footprint": [[10900, 9700], [11100, 9700], [11100, 9900], [10900, 9900]]}],
    })
    assert document_tile_grid(doc) is None
    bounds = document_bounds(doc)
    assert bounds[0] < 9500 and bounds[1] < 9300
    assert bounds[2] > 11100 and bounds[3] > 9900
    assert layer_grid_bounds(doc) == bounds


def test_standard_grid_fallback_retains_outer_road_track_and_building(modern_style, tmp_path):
    import json
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.export_region import document_bounds
    from csmodernmap.layers.building_layer import BuildingLayer
    from csmodernmap.layers.road_layer import RoadLayer
    from csmodernmap.preview_scene import PreviewSceneCompiler
    from csmodernmap.renderer import Renderer
    project = Path(__file__).parents[1] / "cs1-map-grid-recovery"
    subprocess.run(["dotnet", "run", "--project", project, "--artifacts-path", tmp_path / "build",
                    "--", tmp_path], check=True)
    path = tmp_path / "standard-grid-99.cmm"
    doc = load_document(path, validate=True)
    assert [(segment.id, segment.kind.value, segment.track_kinds) for segment in doc.networks] == [
        (7, "ROAD", ["TRAM"])]
    assert [building.id for building in doc.buildings] == [8]
    assert document_bounds(doc) == (-8640, -8640, 8640, 8640)
    assert doc.terrain.height.values.shape == doc.terrain.water_depth.values.shape == (1081, 1081)
    assert doc.terrain.height.values[-1, -1] == 3
    assert doc.terrain.water_depth.values[-1, -1] == 0.5
    # The C# fixture puts both objects outside the standard 81 tiles.
    bounds = (8000, 8000, 11500, 10500)
    session = DocumentSession(doc)
    bundle = PreviewSceneCompiler.compile_full(session, modern_style, 1, options={"bounds": bounds})
    try:
        assert tuple(bundle.manifest["world"]["bounds"]) == bounds
        roads = json.loads((bundle.root / "roads.geojson").read_text())["features"]
        buildings = json.loads((bundle.root / "buildings.geojson").read_text())["features"]
        tracks = json.loads((bundle.root / "railway.geojson").read_text())["features"]
        assert roads and buildings
        place = buildings[0]["properties"]
        assert (place["placeName"], place["districtName"], place["address"]) == (
            "East School", "East End", "East Road")
        assert any(track["properties"]["railType"] == "tram" for track in tracks)
    finally:
        bundle.close()
    renderer = Renderer(modern_style, 512, 512)
    renderer.add_layer(RoadLayer())
    renderer.add_layer(BuildingLayer())
    image = renderer.render(doc, region=bounds, session=session)
    image.save(tmp_path / "unknown-grid.png")
    assert len(image.getcolors(512 * 512)) > 1
