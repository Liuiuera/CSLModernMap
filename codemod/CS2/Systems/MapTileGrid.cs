using System;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    internal static class MapTileGrid
    {
        internal const float Tolerance = .05f;
        internal static readonly object Unavailable = new { source = "unavailable" };

        internal static object Describe(float4[] tiles)
        {
            if (tiles.Length == 0) return Unavailable;
            var origin = tiles[0].xy;
            var end = tiles[0].zw;
            foreach (var tile in tiles)
            {
                origin = math.min(origin, tile.xy);
                end = math.max(end, tile.zw);
            }

            // Use the overall span divided by the observed count to avoid accumulating float error.
            double width = tiles[0].z - tiles[0].x;
            if (width <= Tolerance) return Unavailable;
            int cols = (int)Math.Round((end.x - origin.x) / width);
            int rows = (int)Math.Round((end.y - origin.y) / width);
            if (cols <= 0 || rows <= 0 || (long)cols * rows != tiles.Length) return Unavailable;
            double size = ((double)end.x - origin.x) / cols;
            var occupied = new bool[tiles.Length];
            foreach (var tile in tiles)
            {
                int col = (int)Math.Round(((double)tile.x - origin.x) / size);
                int row = (int)Math.Round(((double)tile.y - origin.y) / size);
                if (col < 0 || col >= cols || row < 0 || row >= rows
                    || Math.Abs(tile.x - (origin.x + col * size)) > Tolerance
                    || Math.Abs(tile.y - (origin.y + row * size)) > Tolerance
                    || Math.Abs(tile.z - (origin.x + (col + 1) * size)) > Tolerance
                    || Math.Abs(tile.w - (origin.y + (row + 1) * size)) > Tolerance)
                    return Unavailable;
                int index = row * cols + col;
                if (occupied[index]) return Unavailable;
                occupied[index] = true;
            }
            return new { columns = cols, rows, tile_size_m = size, origin = new[] { origin.x, origin.y }, source = "runtime" };
        }
    }
}
