using System;
using System.IO;
using Game.Simulation;
using ICSharpCode.SharpZipLib.Zip.Compression.Streams;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Jobs;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    internal static class TerrainExport
    {
        private const int CitySamples = 512;

        internal static (string Json, float SeaLevel, float2 CityOrigin) Build(World world, bool includeOutside, CmmIssueCollector issues)
        {
            try
            {
                var terrain = world.GetExistingSystemManaged<TerrainSystem>()
                    ?? throw new InvalidDataException("TerrainSystem 不可用");
                var data = terrain.GetHeightData(true);
                if (!data.isCreated || !data.heights.IsCreated || data.heights.Length == 0)
                    throw new InvalidDataException("地形高度不可用");

                var city = terrain.playableArea;
                var cell = math.cmax(city) / CitySamples;
                if (!(cell > 0)) throw new InvalidDataException("地形范围为空");

                (string Json, float SeaLevel, float2 CityOrigin) Sample(bool outside)
                {
                    float2 origin = outside ? terrain.worldOffset : terrain.playableOffset;
                    float2 size = outside ? terrain.worldSize : city;
                    int cols = checked((int)Math.Ceiling(size.x / cell));
                    int rows = checked((int)Math.Ceiling(size.y / cell));
                    if (cols <= 0 || rows <= 0) throw new InvalidDataException("地形范围为空");
                    var heights = new float[checked(rows * cols)];
                    for (int row = 0; row < rows; row++)
                    {
                        float z = origin.y + (row + .5f) * cell;
                        for (int col = 0; col < cols; col++)
                        {
                            float x = origin.x + (col + .5f) * cell;
                            heights[row * cols + col] = TerrainUtils.SampleHeight(ref data, new float3(x, 0f, z));
                        }
                    }

                    JObject Grid(float[] values) => new JObject
                    {
                        ["rows"] = rows, ["cols"] = cols,
                        ["origin"] = new JArray(origin.x, origin.y), ["cell"] = cell,
                        ["axis"] = "rows=north;columns=east",
                        ["encoding"] = "base64+zlib+float32-row-major",
                        ["data"] = Encode(values)
                    };

                    var json = new JObject
                    {
                        ["rows"] = rows, ["cols"] = cols,
                        ["origin"] = new JArray(origin.x, origin.y), ["cell"] = cell,
                        ["source_subsampled"] = Math.Max(1, data.resolution.x / CitySamples),
                        ["height"] = Grid(heights)
                    };
                    float seaLevel = 0;
                    try
                    {
                        var water = world.GetExistingSystemManaged<WaterSystem>()
                            ?? throw new InvalidDataException("WaterSystem 不可用");
                        float level = water.SeaLevel;
                        if (!math.isfinite(level)) throw new InvalidDataException("海平面不可用");
                        seaLevel = level;
                        var surface = water.GetSurfaceData(out var deps);
                        deps.Complete();
                        json["water_depth"] = Grid(WaterDepth(ref surface, heights, cols, origin, cell,
                            terrain.playableOffset, terrain.playableArea, outside, seaLevel));
                    }
                    catch (Exception e) when (Unavailable(e))
                    {
                        issues.Warn("WATER_UNAVAILABLE", "已保留地形，省略水深: " + e.Message);
                    }
                    return (json.ToString(Formatting.None), seaLevel, terrain.playableOffset);
                }

                if (includeOutside)
                {
                    if (data.hasBackdrop && data.downscaledHeights.IsCreated)
                    {
                        try { return Sample(true); }
                        catch (Exception e) when (Unavailable(e))
                        {
                            issues.Warn("TERRAIN_OUTSIDE_UNAVAILABLE", "已改用主体地形: " + e.Message);
                        }
                    }
                    else issues.Warn("TERRAIN_OUTSIDE_UNAVAILABLE", "外围地形不可用，已使用主体地形");
                }
                return Sample(false);
            }
            catch (Exception e) when (Unavailable(e))
            {
                issues.Warn("TERRAIN_UNAVAILABLE", "已省略地形: " + e.Message);
                return ("{}", 0f, new float2(-7168f));
            }
        }

        private static bool Unavailable(Exception e) => e is InvalidDataException || e is ArgumentException ||
            e is InvalidOperationException || e is IndexOutOfRangeException || e is OverflowException;

        private static float[] WaterDepth(ref WaterSurfaceData<SurfaceWater> surface, float[] heights,
            int cols, float2 origin, float cell, float2 cityMin, float2 citySize, bool outside, float seaLevel)
        {
            var depths = surface.depths;
            int width = surface.resolution.x, height = surface.resolution.z;
            if (!depths.IsCreated || depths.Length < (long)width * height)
                throw new InvalidDataException("水深数据不可用");

            var cityMax = cityMin + citySize;
            var output = new float[heights.Length];
            int rows = heights.Length / cols;
            for (int row = 0; row < rows; row++)
            {
                float z = origin.y + row * cell;
                int top = Math.Max(0, (int)Math.Floor((z + surface.offset.z) * surface.scale.z));
                int bottom = Math.Min(height, (int)Math.Ceiling((z + cell + surface.offset.z) * surface.scale.z));
                for (int col = 0; col < cols; col++)
                {
                    float x = origin.x + col * cell;
                    int index = row * cols + col;
                    if (outside && (x + .5f * cell < cityMin.x || x + .5f * cell >= cityMax.x ||
                        z + .5f * cell < cityMin.y || z + .5f * cell >= cityMax.y))
                    {
                        output[index] = Math.Max(0f, seaLevel - heights[index]);
                        continue;
                    }

                    // 取覆盖范围内最大水深，保留窄河道。
                    int left = Math.Max(0, (int)Math.Floor((x + surface.offset.x) * surface.scale.x));
                    int right = Math.Min(width, (int)Math.Ceiling((x + cell + surface.offset.x) * surface.scale.x));
                    float best = 0;
                    for (int i = top; i < bottom; i++)
                        for (int j = left; j < right; j++)
                        {
                            var depth = depths[i * width + j].m_Depth;
                            if (depth > best && math.isfinite(depth)) best = depth;
                        }
                    output[index] = best;
                }
            }
            return output;
        }

        private static string Encode(float[] values)
        {
            var raw = new byte[values.Length * sizeof(float)];
            Buffer.BlockCopy(values, 0, raw, 0, raw.Length);
            using var output = new MemoryStream();
            using (var stream = new DeflaterOutputStream(output) { IsStreamOwner = false })
                stream.Write(raw, 0, raw.Length);
            return Convert.ToBase64String(output.GetBuffer(), 0, (int)output.Length);
        }
    }
}
