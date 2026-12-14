using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using CSLModernMap.Export;
using CSLModernMap.Exporter;
using Newtonsoft.Json.Linq;

internal static class Program
{
    private static void Require(bool value, string message)
    {
        if (!value) throw new InvalidOperationException(message);
    }

    private static XMLVector3 P(float x, float z) { return new XMLVector3(x, 0, z); }

    private static void VerifyPathMapping()
    {
        var snapshot = new MapSnapshot();
        var points = new List<XMLVector3> { P(0, 0), P(10, 0) };
        snapshot.NodeList.Add(new XMLNode { Id = 1, Position = points[0] });
        snapshot.NodeList.Add(new XMLNode { Id = 2, Position = points[1] });
        snapshot.SegmentList.Add(new XMLSegment { Id = 1, StartNodeId = 1, EndNodeId = 2, Points = points,
            PathUnit = new XMLPathUnit { SegmentIdList = { 7, 7 } } });
        snapshot.Networks.Add(1, new NetworkFacts { Kind = "STOP_LINE", TransitFor = "TRAM" });
        snapshot.SegmentList.Add(new XMLSegment { Id = 7, StartNodeId = 1, EndNodeId = 2, Points = points });
        snapshot.Networks.Add(7, new NetworkFacts { Kind = "ROAD", Footprint = points, Tracks = { "TRAM" },
            TrackWidth = { { "TRAM", 3 } }, TrackGeometry = { { "TRAM", points } } });
        var document = CmmMapper.Map(snapshot);
        Require((int)document["metadata"]["counters"]["footprints"] == 1, "Only the road has a footprint");
        var path = (JArray)document["networks"][0]["path_segment_ids"];
        Require(path.Count == 1 && (int)path[0] == -(7 * 8 + 1), "Resolve forward reference and deduplicate track");
    }

    private static void Main(string[] args)
    {
        VerifyPathMapping();
        if (args.Length != 1) throw new ArgumentException("Expected fixture output directory");
        Directory.CreateDirectory(args[0]);
        Require(XMLMapTileGrid.ForCity(false, 100).Columns == 9, "Disabled mod retains ordinary layout");
        foreach (int patches in new[] { 81, 100 })
        {
            var snapshot = MapSnapshot.ForCity(true, patches);
            int side = patches == 81 ? 1081 : 1201;
            int count = side * side;
            Require(snapshot.MapTileGrid.TerrainResolution == side, "Known resolution");
            var heights = new ushort[count];
            var blocks = new ushort[count];
            var water = new WaterSimulation.Cell[count];
            heights[side] = 128;
            heights[8191] = 64;
            heights[8192] = 192;
            water[8192].m_height = 32;
            heights[count - 1] = 192;
            blocks[count - 1] = 256;
            water[count - 1].m_height = 128;
            snapshot.CaptureTerrain(heights, blocks, water);
            Require(BitConverter.ToSingle(snapshot.TerrainHeight, side * 4) == 2, "Row stride preserved");
            Require(BitConverter.ToSingle(snapshot.TerrainHeight, (count - 1) * 4) == 3, "Last height retained");
            Require(BitConverter.ToSingle(snapshot.TerrainWater, (count - 1) * 4) == 3, "Last water retained");
            JObject mapped = CmmMapper.Map(snapshot);
            Require((int)mapped["terrain"]["height"]["rows"] == side, "Mapped grid retained");
            Require(BitConverter.ToSingle(snapshot.TerrainHeight, 8191 * 4) == 1 &&
                BitConverter.ToSingle(snapshot.TerrainHeight, 8192 * 4) == 3 &&
                BitConverter.ToSingle(snapshot.TerrainWater, 8192 * 4) == 0.5f, "Terrain block boundary");
            using (var input = new MemoryStream(Convert.FromBase64String((string)mapped["terrain"]["height"]["data"])))
            using (var zlib = new ZLibStream(input, CompressionMode.Decompress))
            using (var restored = new MemoryStream())
            {
                zlib.CopyTo(restored);
                Require(restored.ToArray().AsSpan().SequenceEqual(snapshot.TerrainHeight), "Terrain bytes preserved");
            }
            Require((int)mapped["extensions"]["map_tile_grid"]["columns"] == (patches == 81 ? 9 : 10), "Known extent retained");
            Require(snapshot.Problems.Count == 0, "Valid grid has no recovery warning");
        }
        foreach (int patches in new[] { 0, 99, 144 })
        {
            var snapshot = MapSnapshot.ForCity(true, patches);
            snapshot.City = "Unknown grid";
            snapshot.Generated = "2026-12-09T00:00:00Z";
            Require(snapshot.MapTileGrid.Columns == 9 && snapshot.MapTileGrid.Rows == 9, "Fallback uses 81 tiles");
            const int side = 1081;
            const int count = side * side;
            var heights = new ushort[count];
            var blocks = new ushort[count];
            var water = new WaterSimulation.Cell[count];
            heights[count - 1] = 192;
            water[count - 1].m_height = 32;
            snapshot.CaptureTerrain(heights, blocks, water);
            Require(BitConverter.ToSingle(snapshot.TerrainHeight, (count - 1) * 4) == 3, "Fallback height retained");
            Require(BitConverter.ToSingle(snapshot.TerrainWater, (count - 1) * 4) == 0.5f, "Fallback water retained");
            snapshot.NodeList.Add(new XMLNode { Id = 1, OnGround = true, Position = P(9500, 9300) });
            snapshot.NodeList.Add(new XMLNode { Id = 2, OnGround = true, Position = P(11000, 9500) });
            snapshot.SegmentList.Add(new XMLSegment { Id = 7, StartNodeId = 1, EndNodeId = 2,
                Name = "Outer Road", Width = 16, GrowthInitial = true, BuildIndex = 0,
                Points = new List<XMLVector3> { P(9500, 9300), P(11000, 9500) } });
            snapshot.Networks.Add(7, new NetworkFacts { Kind = "ROAD", Mode = "GROUND", CarLaneCount = 2,
                CarForward = true, CarBackward = true, Tracks = { "TRAM" }, TrackWidth = { { "TRAM", 3 } },
                TrackGeometry = { { "TRAM", snapshot.SegmentList[0].Points } } });
            snapshot.BuildingList.Add(new XMLBuilding { Id = 8, Name = "Outer School", Service = "Education",
                Points = new List<XMLVector3> { P(10900, 9700), P(11100, 9700), P(11100, 9900), P(10900, 9900) } });
            JObject document = CmmMapper.Map(snapshot);
            Require(((JArray)document["networks"]).Count == 2 && ((JArray)document["buildings"]).Count == 1, "City objects survive");
            snapshot.Networks[7].Footprint = new List<XMLVector3> { P(9500, 9300), P(9500, 9303), P(9510, 9303) };
            snapshot.Networks[7].TrackGeometry["TRAM"] = new List<XMLVector3> { P(9501, 9300), P(11001, 9500) };
            JObject withSurface = CmmMapper.Map(snapshot);
            Require((int)withSurface["metadata"]["counters"]["footprints"] == 1, "Only the road has a footprint");
            Require(withSurface["networks"][1]["footprint"] == null && (int)withSurface["networks"][1]["geometry"][0][0] == 9501,
                "Derived track uses its own geometry");
            Require((string)document["buildings"][0]["role"] == "EDUCATION", "Building role preserved");
            Require((int)document["terrain"]["height"]["rows"] == side &&
                (int)document["terrain"]["water_depth"]["cols"] == side, "Both standard grids exported");
            Require((int)document["extensions"]["map_tile_grid"]["columns"] == 9, "Archive declares 81 tiles");
            string path = Path.Combine(args[0], "standard-grid-" + patches + ".cmm");
            int lastProgress = 0;
            CmmWriter.Write(document, path, true, (percent, _) =>
            {
                Require(percent >= lastProgress, "Progress must not go backwards");
                lastProgress = percent;
            });
            Require(lastProgress == 100, "Archive completed");
            var summary = ExportSummary.FromDocument(document, path, DateTime.UtcNow);
            Require(summary.Issues == 0, "Using the standard layout is not an export issue");
            using (var archive = ZipFile.OpenRead(path))
            using (var reader = new StreamReader(archive.GetEntry("city.json").Open()))
            {
                var restored = JObject.Parse(reader.ReadToEnd());
                Require((int)restored["networks"][0]["id"] == 7 && (int)restored["buildings"][0]["id"] == 8,
                    "Written archive preserves road and building");
                Require((string)restored["networks"][1]["kind"] == "TRAM", "Derived tram track is present");
                foreach (var network in restored["networks"])
                    Require((bool)network["growth_initial"] && (uint)network["build_index"] == 0,
                        "Road and derived track retain their initial construction order");
            }
        }
        Console.WriteLine("Known 81/100 grids and standard fallback for 0/99/144 patches passed production capture, mapping and archive checks.");
    }
}
