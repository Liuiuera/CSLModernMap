using System;
using System.IO;
using Game.Simulation;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    internal static class TerrainExport
    {
        internal const int CitySamples = 512;
        private const int MaxOutsideSamples = 2048;
        private const float StandardPlayableSize = 14_336f;

        internal static bool IsExpandedPlayableArea(float2 size) => math.any(size > StandardPlayableSize);

        internal static (string Json, float SeaLevel, float4? PlayableBounds, float4? TerrainBounds)
            Build(World world, bool includeOutside, CmmIssueCollector issues)
        {
            float4? playableBounds = null;
            try
            {
                var terrain = world.GetExistingSystemManaged<TerrainSystem>()
                    ?? throw new InvalidDataException("TerrainSystem 不可用");
                var cityOrigin = terrain.playableOffset;
                var citySize = terrain.playableArea;
                playableBounds = Bounds(cityOrigin, citySize);
                var data = terrain.GetHeightData(true);
                if (!data.isCreated || !data.heights.IsCreated || data.heights.Length == 0)
                    throw new InvalidDataException("地形高度不可用");

                (string Json, float SeaLevel, float4? PlayableBounds, float4? TerrainBounds)
                    Sample(float2 origin, float2 size, bool outside)
                {
                    var bounds = Bounds(origin, size);
                    float cell = SampleCell(citySize, size);
                    int cols = checked((int)Math.Ceiling(size.x / cell));
                    int rows = checked((int)Math.Ceiling(size.y / cell));
                    var heights = new float[checked(rows * cols)];
                    for (int row = 0; row < rows; row++)
                    {
                        float z = SampleCenter(origin.y, size.y, row, cell);
                        for (int col = 0; col < cols; col++)
                        {
                            float x = SampleCenter(origin.x, size.x, col, cell);
                            heights[row * cols + col] = TerrainUtils.SampleHeight(ref data, new float3(x, 0f, z));
                        }
                    }

                    JObject Grid(float[] values) =>
                        CmmGrid.Encode(values, rows, cols, new JArray(origin.x, origin.y), cell);

                    var json = new JObject
                    {
                        ["rows"] = rows, ["cols"] = cols,
                        ["origin"] = new JArray(origin.x, origin.y), ["cell"] = cell,
                        ["source_subsampled"] = Math.Max(1, (int)Math.Round(cell * math.cmax(data.scale.xz))),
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
                        var resolution = surface.resolution.xz;
                        var depths = surface.depths;
                        if (!surface.hasDepths || !depths.IsCreated || depths.Length < (long)resolution.x * resolution.y)
                            throw new InvalidDataException("水深数据不可用");
                        json["water_depth"] = Grid(WaterDepth(heights, cols, origin, size, cell,
                            playableBounds.Value, resolution, surface.offset.xz, surface.scale.xz,
                            i => depths[i].m_Depth, outside, seaLevel));
                    }
                    catch (Exception e) when (Unavailable(e))
                    {
                        issues.Warn("WATER_UNAVAILABLE", "已保留地形，省略水深: " + e.Message);
                    }
                    return (json.ToString(Formatting.None), seaLevel, playableBounds, bounds);
                }

                if (includeOutside)
                {
                    if (data.hasBackdrop && data.downscaledHeights.IsCreated)
                    {
                        try
                        {
                            var origin = terrain.worldOffset;
                            var size = terrain.worldSize;
                            var bounds = Bounds(origin, size);
                            if (!math.all(bounds.xy <= cityOrigin) || !math.all(bounds.zw >= cityOrigin + citySize)
                                || !math.any(size > citySize))
                                throw new InvalidDataException("外围地形范围无效");
                            return Sample(origin, size, true);
                        }
                        catch (Exception e) when (Unavailable(e))
                        {
                            issues.Warn("TERRAIN_OUTSIDE_UNAVAILABLE", "已改用主体地形: " + e.Message);
                        }
                    }
                    else issues.Warn("TERRAIN_OUTSIDE_UNAVAILABLE", "外围地形不可用，已使用主体地形");
                }
                return Sample(cityOrigin, citySize, false);
            }
            catch (Exception e) when (Unavailable(e))
            {
                issues.Warn("TERRAIN_UNAVAILABLE", "已省略地形: " + e.Message);
                return ("{}", 0f, playableBounds, null);
            }
        }

        private static bool Unavailable(Exception e) => e is InvalidDataException || e is ArgumentException ||
            e is InvalidOperationException || e is IndexOutOfRangeException || e is OverflowException;

        private static float4 Bounds(float2 origin, float2 size)
        {
            var end = origin + size;
            if (!math.all(math.isfinite(origin)) || !math.all(math.isfinite(end)) || !math.all(end > origin))
                throw new InvalidDataException("地形范围无效");
            return new float4(origin, end);
        }

        internal static float SampleCell(float2 citySize, float2 size) =>
            math.max(math.cmax(citySize) / CitySamples, math.cmax(size) / MaxOutsideSamples);

        private static float SampleCenter(float origin, float size, int index, float cell) =>
            origin + (index * cell + math.min((index + 1) * cell, size)) * .5f;

        internal static float[] WaterDepth(float[] heights, int cols, float2 origin, float2 size, float cell,
            float4 city, int2 resolution, float2 offset, float2 scale, Func<int, float> readDepth,
            bool outside, float seaLevel)
        {
            // WaterUtils.ToSurfaceSpace: (world + offset) * scale. The readback dimensions are in X/Z.
            if (!math.all(resolution > 1) || !math.all(scale > 0) || !math.all(math.isfinite(scale))
                || !math.all(math.isfinite(offset)) || !math.all((city.xy + offset) * scale >= -1f)
                || !math.all((city.zw + offset) * scale <= new float2(resolution.x, resolution.y) + 1f))
                throw new InvalidDataException("水深数据未覆盖主体地形");

            var output = new float[heights.Length];
            int rows = heights.Length / cols;
            int width = resolution.x, height = resolution.y;
            for (int row = 0; row < rows; row++)
            {
                float z = origin.y + row * cell;
                float zEnd = origin.y + math.min((row + 1) * cell, size.y);
                int top = Math.Max(0, (int)Math.Floor((math.max(z, city.y) + offset.y) * scale.y));
                int bottom = Math.Min(height, (int)Math.Ceiling((math.min(zEnd, city.w) + offset.y) * scale.y));
                for (int col = 0; col < cols; col++)
                {
                    float x = origin.x + col * cell;
                    float xEnd = origin.x + math.min((col + 1) * cell, size.x);
                    int index = row * cols + col;
                    float centerX = (x + xEnd) * .5f, centerZ = (z + zEnd) * .5f;
                    if (outside && (centerX < city.x || centerX >= city.z ||
                        centerZ < city.y || centerZ >= city.w))
                    {
                        output[index] = Math.Max(0f, seaLevel - heights[index]);
                        continue;
                    }

                    // 取覆盖范围内最大水深，保留窄河道。
                    int left = Math.Max(0, (int)Math.Floor((math.max(x, city.x) + offset.x) * scale.x));
                    int right = Math.Min(width, (int)Math.Ceiling((math.min(xEnd, city.z) + offset.x) * scale.x));
                    float best = 0;
                    for (int i = top; i < bottom; i++)
                        for (int j = left; j < right; j++)
                        {
                            var depth = readDepth(i * width + j);
                            if (depth > best && math.isfinite(depth)) best = depth;
                        }
                    output[index] = best;
                }
            }
            return output;
        }
    }
}
