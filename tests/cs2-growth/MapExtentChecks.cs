using System;
using System.IO;
using Newtonsoft.Json.Linq;
using Unity.Mathematics;

namespace CSLModernMap.Systems;

internal static class MapExtentChecks
{
    internal static void Run()
    {
        foreach (int size in new[] { 14336, 28672, 43008, 57344, 114688 })
        {
            var span = new float2(size);
            Require(TerrainExport.IsExpandedPlayableArea(span) == (size > 14336), "satellite capture size limit");
            float cell = TerrainExport.SampleCell(span, span);
            Require(size / cell == 512, "city sampling count");
            Require(size * 4 / TerrainExport.SampleCell(span, span * 4) == 2048, "backdrop sampling count");
            Require(size * 8 / TerrainExport.SampleCell(span, span * 8) == 2048, "oversized backdrop cap");
            CheckTiles(size);
            CheckWater(size);
        }
        Console.WriteLine("CS2 terrain, water and tile grid checks passed.");
    }

    private static void CheckTiles(float span)
    {
        const int side = 23;
        var tiles = new float4[side * side];
        float Edge(int index) => (float)(index * (double)span / side - span / 2);
        for (int row = 0; row < side; row++)
            for (int col = 0; col < side; col++)
                tiles[row * side + col] = new float4(Edge(col), Edge(row), Edge(col + 1), Edge(row + 1));

        Array.Reverse(tiles);
        var grid = JObject.FromObject(MapTileGrid.Describe(tiles));
        Require((string)grid["source"] == "runtime" && (int)grid["columns"] == side
            && (int)grid["rows"] == side && Math.Abs((double)grid["tile_size_m"] * side - span) < .01
            && (float)grid["origin"][0] == -span / 2, "observed tile geometry");
        tiles[1] = tiles[0];
        Require(MapTileGrid.Describe(tiles) == MapTileGrid.Unavailable, "duplicate tile must not report a grid");
    }

    private static void CheckWater(float span)
    {
        // Shift both axes by different amounts so X/Z swaps and offset signs are observable.
        var origin = new float2(-span * .75f, span * .25f);
        var size = new float2(span);
        var bounds = new float4(origin, origin + size);
        var resolution = new int2(2048, 1024);
        var scale = new float2(resolution.x, resolution.y) / size;
        float Depth(int i) => i % resolution.x >= resolution.x / 2 && i / resolution.x < resolution.y / 2 ? 7 : 0;
        float cell = span / 4;
        // Every terrain sample lies below sea level. Dry readback must remain dry.
        var depths = TerrainExport.WaterDepth(new float[16], 4, origin, size, cell,
            bounds, resolution, -origin, scale, Depth, false, 10);
        for (int row = 0; row < 4; row++)
            for (int col = 0; col < 4; col++)
                Require(depths[row * 4 + col] == (col >= 2 && row < 2 ? 7 : 0), "dry/wet world alignment");

        depths = TerrainExport.WaterDepth(new float[36], 6, origin - cell, size + 2 * cell, cell,
            bounds, resolution, -origin, scale, Depth, true, 10);
        Require(depths[0] == 10 && depths[35] == 10 && depths[7] == 0 && depths[9] == 7 &&
            depths[27] == 0, "sea-level calculation is limited to the backdrop");

        try
        {
            TerrainExport.WaterDepth(new float[16], 4, origin, size, cell,
                bounds, resolution, -origin, scale * 2, Depth, false, 10);
            throw new Exception("Incorrect water scaling must be rejected.");
        }
        catch (InvalidDataException) { }
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new Exception("Map extent: " + message);
    }
}
