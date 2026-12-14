using System;
using System.IO;
using System.Reflection;
using Vector3 = UnityEngine.Vector3;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using CSLModernMap.Export;
using CSLModernMap.Exporter;
using Newtonsoft.Json.Linq;

internal static class Program
{
    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static XMLVector3 P(float x, float y, float z) { return new XMLVector3(x, y, z); }

    private sealed class ZoneProbe
    {
        internal float Min, Max;

        public byte Sample(Vector3 p) { return p.x >= Min && p.x < Max && p.z >= Min && p.z < Max ? (byte)1 : (byte)0; }
    }

    private static void CaptureZone(MapSnapshot snapshot, string kind, int size, int first, int width)
    {
        // Exercise the production sampler without starting a city or accessing Unity singletons.
        var probe = new ZoneProbe { Min = -8640 + first * 19.2f, Max = -8640 + (first + width) * 19.2f };
        var capture = typeof(CSLModernMapExporter).GetMethod(kind, BindingFlags.Instance | BindingFlags.NonPublic);
        capture.Invoke(new CSLModernMapExporter(), new object[] { snapshot, new byte[size * size],
            Delegate.CreateDelegate(capture.GetParameters()[2].ParameterType, probe, "Sample") });
    }

    private static void Main(string[] args)
    {
        if (args.Length != 1) throw new ArgumentException("Expected a fixture output directory.");
        Directory.CreateDirectory(args[0]);
        VerifyHundredTiles(args[0]);
    }

    private static void VerifyHundredTiles(string output)
    {
        Require(!XMLMapTileGrid.ForCity(false, 100).IsHundredTiles, "disabled mod uses ordinary layout");
        Require(!XMLMapTileGrid.ForCity(true, 81).IsHundredTiles, "enabled mod in normal layout");
        var fallback = MapSnapshot.ForCity(true, 99);
        fallback.DistrictList.Add(new XMLDistrict { Id = 1, Type = "Residential" });
        fallback.ParkList.Add(new XMLDistrictPark { Id = 1, Type = "Park" });
        CaptureZone(fallback, "CaptureDistrictGrid", 900, 899, 1);
        CaptureZone(fallback, "CaptureParkGrid", 900, 899, 1);
        Require(fallback.DistrictCell == 19.2 && JToken.DeepEquals(fallback.DistrictPoints[1],
            new JArray { new JArray(8630.4, 8630.4) }), "standard district edge");
        Require(fallback.ParkCell == 19.2 && JToken.DeepEquals(fallback.ParkPoints[1],
            fallback.DistrictPoints[1]), "standard park edge");
        var tiles = XMLMapTileGrid.ForCity(true, 100);
        Require(tiles.IsHundredTiles && tiles.TerrainResolution == 1201, "enabled mod in expanded city");

        var snapshot = new MapSnapshot(tiles) { City = "HundredTiles", Generated = "2026-11-29T00:00:00Z" };
        const int count = 1201 * 1201;
        var heights = new ushort[count];
        var blocks = new ushort[count];
        var water = new WaterSimulation.Cell[count];
        int corner = count - 1;
        heights[1201] = 128;
        heights[corner] = 192;
        blocks[corner] = 256;
        water[corner].m_height = 128;
        snapshot.CaptureTerrain(heights, blocks, water);
        Require(BitConverter.ToSingle(snapshot.TerrainHeight, 1201 * 4) == 2, "second row stride");
        Require(BitConverter.ToSingle(snapshot.TerrainHeight, corner * 4) == 3, "last height sample");
        Require(BitConverter.ToSingle(snapshot.TerrainWater, corner * 4) == 3, "last water sample");
        var incompleteSnapshot = new MapSnapshot(tiles);
        for (int layer = 0; layer < 3; layer++)
        {
            try
            {
                incompleteSnapshot.CaptureTerrain(layer == 0 ? new ushort[10] : heights,
                    layer == 1 ? new ushort[10] : blocks, layer == 2 ? new WaterSimulation.Cell[10] : water);
                throw new Exception("Truncated grid was accepted");
            }
            catch (InvalidDataException error)
            {
                Require(error.Message.Contains("=10") && incompleteSnapshot.TerrainHeight == null && incompleteSnapshot.TerrainWater == null,
                    "inconsistent samples reported before either band is published");
            }
        }
        snapshot.BuildingList.Add(new XMLBuilding { Id = 7, Name = "Outer School", Service = "Education",
            Points = new List<XMLVector3> { P(9560, 0, 9560), P(9660, 0, 9560), P(9660, 0, 9660), P(9560, 0, 9660) } });
        snapshot.DistrictList.Add(new XMLDistrict { Id = 1, Name = "Outer District", Type = "Residential", Position = P(9600, 0, 9600) });
        snapshot.ParkList.Add(new XMLDistrictPark { Id = 1, Name = "Outer Park", Type = "Park", Position = P(9750, 0, 9750) });
        CaptureZone(snapshot, "CaptureDistrictGrid", 1000, 999, 1);
        Require(snapshot.DistrictCell == 19.2 && snapshot.DistrictPoints[1].Count == 1
            && (double)snapshot.DistrictPoints[1][0][0] == 10550.4, "last district cell");
        try
        {
            CaptureZone(incompleteSnapshot, "CaptureParkGrid", 900, 999, 1);
            throw new Exception("Invalid park grid size accepted");
        }
        catch (TargetInvocationException ex)
        {
            Require(ex.InnerException is InvalidDataException && ex.InnerException.Message.Contains("900x900")
                && incompleteSnapshot.ParkPoints == null, "invalid park grid size");
        }
        CaptureZone(snapshot, "CaptureDistrictGrid", 1000, 946, 8);
        CaptureZone(snapshot, "CaptureParkGrid", 1000, 954, 8);
        var road = new XMLSegment { Id = 28154, StartNodeId = 201, EndNodeId = 202, Width = 16, Name = "Outer Road" };
        snapshot.NodeList.Add(new XMLNode { Id = 201, OnGround = true, Position = P(8600, 0, 9400) });
        snapshot.NodeList.Add(new XMLNode { Id = 202, OnGround = true, Position = P(9700, 0, 9400) });
        road.Points.AddRange(new[] { P(8600, 0, 9400), P(9700, 0, 9400) });
        snapshot.SegmentList.Add(road);
        snapshot.Networks.Add(road.Id, new NetworkFacts { Kind = "ROAD", Mode = "GROUND", CarLaneCount = 2 });
        var document = CmmMapper.Map(snapshot);
        foreach (string name in new[] { "height", "water_depth" })
        {
            JToken grid = document["terrain"][name];
            Require((int)grid["rows"] == 1201 && (int)grid["cols"] == 1201 &&
                (double)grid["cell"] == 16 && (double)grid["origin"][0] == -8648 &&
                (double)grid["origin"][1] == -8648, name + " grid geometry");
        }
        var layers = new Dictionary<string, byte[]>();
        foreach (string layer in new[] { "land", "water" })
        {
            PixelFormat format = layer == "land" ? PixelFormat.Format24bppRgb : PixelFormat.Format32bppArgb;
            using (var bitmap = new Bitmap(4096, 4096, format))
            using (var bytes = new MemoryStream())
            {
                if (layer == "land")
                {
                    using (var g = Graphics.FromImage(bitmap))
                        g.FillRectangle(Brushes.White, 3880, 185, 32, 32);
                }
                bitmap.Save(bytes, ImageFormat.Png);
                layers.Add(layer, bytes.ToArray());
            }
        }
        CmmWriter.Write(document, Path.Combine(output, "hundred-tiles.cmm"), null, layers, 4096);
        var bounds = (JArray)document["satellite"]["world_bounds_xz"];
        Require((double)bounds[0] == -8640 && (double)bounds[1] == -8640 &&
            (double)bounds[2] == 10560 && (double)bounds[3] == 10560, "satellite world bounds");
        Console.WriteLine("HundredTiles detection, capture, mapping and archive checks passed.");
    }
}
