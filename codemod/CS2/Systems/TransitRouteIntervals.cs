using System;
using System.Collections.Generic;

namespace CSLModernMap.Systems
{
    /// <summary>站序按停靠次数编号，路段按原始航点编号。途经点只贡献路径。</summary>
    internal static class TransitRouteIntervals
    {
        internal static List<(int From, int To, List<int> Path)> Build(
            IReadOnlyList<(int StopId, int Waypoint)> visits, int waypointCount, bool hasClosingSegment,
            Func<int, List<int>, bool> appendPath, out bool closed)
        {
            var legs = new List<(int, int, List<int>)>();
            int count = visits.Count;
            bool repeatedFirst = count > 1 && visits[0].StopId == visits[count - 1].StopId;
            closed = repeatedFirst || (count > 1 && hasClosingSegment);

            // 若末次停靠已经是首站，最后一个相邻区间就是返程，不再加一段。
            int legCount = closed && !repeatedFirst ? count : count - 1;
            for (int from = 0; from < legCount; from++)
            {
                int to = (from + 1) % count;
                int end = visits[to].Waypoint + (to == 0 ? waypointCount : 0);
                var path = new List<int>();
                for (int w = visits[from].Waypoint; w < end; w++)
                {
                    if (appendPath(w % waypointCount, path)) continue;
                    // 缺段时保留停靠顺序，不把断点两边拼接成一条直线。
                    path.Clear();
                    break;
                }
                legs.Add((from, to, path));
            }
            return legs;
        }
    }
}
