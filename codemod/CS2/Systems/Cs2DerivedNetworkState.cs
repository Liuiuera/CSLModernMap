using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    /// <summary>仅为独立的站间路径追加节点和负编号路段。</summary>
    internal sealed class Cs2DerivedNetworkState
    {
        private readonly Dictionary<string, int> m_NodeIds = new Dictionary<string, int>();
        private readonly StringBuilder m_Nodes, m_Paths;
        private readonly StringBuilder m_Points = new StringBuilder();

        internal Cs2DerivedNetworkState(StringBuilder nodes, StringBuilder networks)
        {
            m_Nodes = nodes;
            m_Paths = networks;
        }

        internal int NodeCount => m_NodeIds.Count;
        internal int NetworkCount { get; private set; }

        private int GetNodeId(float3 point)
        {
            // 以实际写入的坐标合并相邻路径的端点。
            var position = "{\"x\":" + CmmJson.FormatFloat(point.x)
                + ",\"y\":" + CmmJson.FormatFloat(point.y) + ",\"z\":" + CmmJson.FormatFloat(point.z) + "}";
            if (m_NodeIds.TryGetValue(position, out var id)) return id;
            id = -NodeCount - 1;
            if (m_Nodes.Length > 0) m_Nodes.AppendLine(",");
            m_NodeIds.Add(position, id);
            m_Nodes.Append("{\"id\":").Append(id.ToString(CultureInfo.InvariantCulture))
                .Append(",\"pos\":").Append(position)
                .Append(",\"mode_hint\":\"GROUND\",\"station_service\":null,\"source_raw\":\"derived\"}");
            return id;
        }

        internal int AddRouteSegment(string transitKind, List<float3> points)
        {
            if (points.Count < 2) return 0;
            // 先完整写出本段坐标，避免跳过坏曲线时留下半条 JSON 记录。
            MapExportUISystem.AppendPoints(m_Points.Clear(), points);
            int start = GetNodeId(points[0]);
            int end = GetNodeId(points[points.Count - 1]);
            if (m_Paths.Length > 0) m_Paths.AppendLine(",");

            int id = -(++NetworkCount);
            var key = id.ToString(CultureInfo.InvariantCulture);
            m_Paths.Append("{\"id\":").Append(key).Append(",\"kind\":\"STOP_LINE\",\"start_id\":")
                .Append(start.ToString(CultureInfo.InvariantCulture)).Append(",\"end_id\":")
                .Append(end.ToString(CultureInfo.InvariantCulture)).Append(",\"geometry\":{\"points\":[");
            m_Paths.Append(m_Points).Append("]},\"mode\":\"GROUND\",\"width\":0,\"lane_summary\":null,\"transit_for\":");
            CmmJson.AppendString(m_Paths, transitKind);
            m_Paths.Append(",\"path_segment_ids\":[],\"platform\":false,\"name\":\"\",\"display_name\":\"\",\"source_raw\":\"route_path\"}");
            return id;
        }
    }
}
