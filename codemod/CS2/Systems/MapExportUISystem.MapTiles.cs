using System;
using Game.Areas;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private object CaptureMapTileGrid()
        {
            using var tiles = m_MapTileQuery.ToEntityArray(Allocator.Temp);
            var bounds = new float4[tiles.Length];
            for (int i = 0; i < tiles.Length; i++)
            {
                if (!EntityManager.HasComponent<Node>(tiles[i])) return MapTileGrid.Unavailable;
                var nodes = EntityManager.GetBuffer<Node>(tiles[i], true);
                if (nodes.Length < 4) return MapTileGrid.Unavailable;
                var min = new float2(float.PositiveInfinity);
                var max = new float2(float.NegativeInfinity);
                var anchor = nodes[0].m_Position.xz;
                double twiceArea = 0;
                for (int n = 0; n < nodes.Length; n++)
                {
                    var point = nodes[n].m_Position.xz;
                    if (!math.all(math.isfinite(point))) return MapTileGrid.Unavailable;
                    min = math.min(min, point);
                    max = math.max(max, point);
                    var a = point - anchor;
                    var b = nodes[(n + 1) % nodes.Length].m_Position.xz - anchor;
                    twiceArea += (double)a.x * b.y - (double)a.y * b.x;
                }
                var size = max - min;
                if (Math.Abs(Math.Abs(twiceArea) - 2d * size.x * size.y) > 2d * (size.x + size.y) * MapTileGrid.Tolerance)
                    return MapTileGrid.Unavailable;
                bounds[i] = new float4(min, max);
            }
            return MapTileGrid.Describe(bounds);
        }
    }
}
