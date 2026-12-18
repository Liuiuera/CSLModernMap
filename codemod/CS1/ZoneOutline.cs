using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;

namespace CSLModernMap.Exporter
{
    // Directed unit edges in grid coordinates. The occupied cell is on the
    // right (increasing row points down). Store only changes of direction.
    internal sealed class ZoneOutline
    {
        private readonly int stride;
        private readonly Dictionary<int, int> outgoing = new Dictionary<int, int>();

        internal ZoneOutline(int side) { stride = side + 1; }

        internal void Add(int col, int row, int direction)
        {
            int vertex = row * stride + col;
            int mask;
            outgoing.TryGetValue(vertex, out mask);
            outgoing[vertex] = mask | (1 << direction);
        }

        internal JArray Trace()
        {
            var rings = new JArray();
            var offsets = new[] { 1, stride, -1, -stride };
            var starts = new List<int>(outgoing.Keys);
            starts.Sort();
            var path = new List<int>();
            var seen = new Dictionary<int, int>();
            foreach (int start in starts)
            {
                while (outgoing.ContainsKey(start))
                {
                    int pos = start, direction = 0;
                    path.Clear();
                    seen.Clear();
                    for (;;)
                    {
                        int first;
                        if (seen.TryGetValue(pos, out first))
                        {
                            // A self-touch at a diagonal joins two simple cycles.
                            var ring = new JArray();
                            for (int i = first; i < path.Count; ++i)
                            {
                                int before = path[i == first ? path.Count - 1 : i - 1];
                                int after = path[i + 1 == path.Count ? first : i + 1];
                                if (path[i] - before != after - path[i])
                                    ring.Add(new JArray(path[i] % stride, path[i] / stride));
                                seen.Remove(path[i]);
                            }
                            rings.Add(ring);
                            if (first == 0) break;
                            path.RemoveRange(first, path.Count - first);
                        }
                        seen.Add(pos, path.Count);
                        path.Add(pos);
                        int mask;
                        if (!outgoing.TryGetValue(pos, out mask))
                            throw new InvalidDataException("Open zone boundary");
                        // At a diagonal contact, turn right before continuing straight.
                        int right = (direction + 1) & 3;
                        if ((mask & (1 << right)) != 0) direction = right;
                        else while ((mask & (1 << direction)) == 0) direction = (direction + 3) & 3;
                        mask &= ~(1 << direction);
                        if (mask == 0) outgoing.Remove(pos);
                        else outgoing[pos] = mask;
                        pos += offsets[direction];
                    }
                }
            }
            return rings;
        }
    }
}
