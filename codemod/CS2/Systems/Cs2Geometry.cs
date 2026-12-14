using System;
using System.Collections.Generic;
using Colossal.Mathematics;
using Unity.Entities;
using Unity.Mathematics;
using Net = Game.Net;
using Prefabs = Game.Prefabs;

namespace CSLModernMap.Systems
{
    internal static class Cs2Geometry
    {
        /// <summary>同一路口的相邻道路共用连接关系和环岛半径。</summary>
        internal sealed class RoadGeometryContext
        {
            private readonly EntityManager m_Entities;
            private readonly Dictionary<Entity, float> m_Radii = new Dictionary<Entity, float>();
            private readonly Dictionary<Entity, (bool Roundabout, bool Terminus, float Radius)> m_Junctions = new();

            internal RoadGeometryContext(EntityManager em)
            {
                m_Entities = em;
                using var query = em.CreateEntityQuery(
                    ComponentType.ReadOnly<Game.Objects.Attached>(), ComponentType.ReadOnly<Prefabs.PrefabRef>());
                using var attachments = query.ToEntityArray(Unity.Collections.Allocator.Temp);
                foreach (var attachment in attachments)
                {
                    var prefab = em.GetComponentData<Prefabs.PrefabRef>(attachment).m_Prefab;
                    if (!em.HasComponent<Prefabs.NetObjectData>(prefab)
                        || !em.HasComponent<Prefabs.ObjectGeometryData>(prefab)) continue;
                    var flags = em.GetComponentData<Prefabs.NetObjectData>(prefab).m_CompositionFlags;
                    if ((flags.m_General & Prefabs.CompositionFlags.General.Roundabout) == 0) continue;
                    var geometry = em.GetComponentData<Prefabs.ObjectGeometryData>(prefab);
                    bool circular = (geometry.m_Flags & Game.Objects.GeometryFlags.Circular) != 0;
                    float radius = circular ? math.cmax(geometry.m_Size.xz) / 2f : 0f;
                    if ((geometry.m_Flags & Game.Objects.GeometryFlags.CircularLeg) != 0)
                    {
                        float leg = math.cmax(geometry.m_LegSize.xz) / 2f;
                        radius = circular ? math.min(radius, leg) : leg;
                    }
                    if (radius > 0) m_Radii[em.GetComponentData<Game.Objects.Attached>(attachment).m_Parent] = radius;
                }
            }

            internal (List<float3> Centerline, List<float3> Footprint) Build(
                Entity entity, Net.Edge edge, Bezier4x3 curve, float footprintWidth)
            {
                var em = m_Entities;
                var line = new List<float3>();
                if (!em.HasComponent<Net.StartNodeGeometry>(entity) || !em.HasComponent<Net.EndNodeGeometry>(entity))
                {
                    Interpolate(curve, line, 1f, 1f, true);
                    return (line, null);
                }

                var start = em.GetComponentData<Net.StartNodeGeometry>(entity).m_Geometry;
                var end = em.GetComponentData<Net.EndNodeGeometry>(entity).m_Geometry;
                var a = em.GetComponentData<Net.Node>(edge.m_Start).m_Position;
                var b = em.GetComponentData<Net.Node>(edge.m_End).m_Position;
                bool joinA = MathUtils.Length(start.m_Middle) > 0f;
                bool joinB = MathUtils.Length(end.m_Middle) > 0f;
                var main = Trim(curve,
                    joinA ? Nearest(curve, start.m_Middle.a, start.m_Middle.d) : 0f,
                    joinB ? Nearest(curve, end.m_Middle.d, end.m_Middle.a) : 1f);
                if (joinA) Interpolate(BuildStartConnection(a, main.a, main.b), line, 1f, 0.5f, false);
                Interpolate(main, line, 1f, 1f, !joinB);
                if (joinB) Interpolate(BuildEndConnection(main.d, main.c, b), line, 1f, 0.5f, true);

                if (footprintWidth <= 0f || !em.HasComponent<Net.EdgeGeometry>(entity))
                    return (line, null);

                var road = em.GetComponentData<Net.EdgeGeometry>(entity);
                var ring = new List<float3>();
                float scale = math.min(1f, footprintWidth / 8f);
                // 沿左侧到终点，沿右侧回起点。以行进方向为准，两端的路口拼法相同。
                AppendCap(ring, scale, Junction(edge.m_End), b,
                    road.m_End.m_Left, MathUtils.Invert(road.m_End.m_Right), end);
                AppendCap(ring, scale, Junction(edge.m_Start), a,
                    MathUtils.Invert(road.m_Start.m_Right), road.m_Start.m_Left, start);
                AddDistinct(ring, ring[0]);
                return (line, ring.Count >= 4 ? ring : null);
            }

            private (bool Roundabout, bool Terminus, float Radius) Junction(Entity node)
            {
                if (m_Junctions.TryGetValue(node, out var junction)) return junction;
                var em = m_Entities;
                bool round = em.HasComponent<Net.Roundabout>(node);
                // 无相邻边时直接使用该路段已有的端部轮廓。
                if (!em.HasBuffer<Net.ConnectedEdge>(node)) return m_Junctions[node] = (round, true, 0f);
                bool inferRadius = !m_Radii.TryGetValue(node, out var radius) && round;
                var edges = em.GetBuffer<Net.ConnectedEdge>(node, true);
                int roads = 0, paths = 0;
                bool separateTrack = false;
                float width = 0;
                for (int i = 0; i < edges.Length; i++)
                {
                    var edge = edges[i].m_Edge;
                    bool road = em.HasComponent<Net.Road>(edge);
                    if (road) roads++;
                    if (road && !inferRadius) continue;

                    bool track = !road && (em.HasComponent<Net.TramTrack>(edge)
                        || em.HasComponent<Net.TrainTrack>(edge) || em.HasComponent<Net.SubwayTrack>(edge));
                    if (!em.HasComponent<Net.Composition>(edge))
                    {
                        separateTrack |= track;
                        continue;
                    }
                    var composition = em.GetComponentData<Net.Composition>(edge).m_Edge;
                    if (!road)
                    {
                        if (em.HasComponent<Prefabs.RoadComposition>(composition)
                            || em.HasComponent<Prefabs.TaxiwayComposition>(composition)
                            || em.HasComponent<Prefabs.PathwayComposition>(composition)) paths++;
                        else separateTrack |= track;
                    }
                    if (inferRadius && (road || track) && em.HasComponent<Prefabs.NetCompositionData>(composition))
                        width = math.max(width, em.GetComponentData<Prefabs.NetCompositionData>(composition).m_Width);
                }
                if (inferRadius) radius = em.GetComponentData<Net.Roundabout>(node).m_Radius - width / 2f;
                bool terminus = roads + paths <= 2 && !separateTrack && !(round && roads > 1);
                return m_Junctions[node] = (round, terminus, radius);
            }
        }

        private static void AppendCap(List<float3> points, float scale,
            (bool Roundabout, bool Terminus, float Radius) junction, float3 center,
            Bezier4x3 incoming, Bezier4x3 outgoing, in Net.EdgeNodeGeometry cap)
        {
            Interpolate(incoming, points, scale, scale, true);
            var entry = cap.m_Left.m_Left;
            var exit = MathUtils.Invert(cap.m_Right.m_Right);
            if (junction.Roundabout)
            {
                float gap = 0.2f * scale, threshold = 0.5f * scale;
                Interpolate(entry, points, threshold, gap, false);
                Interpolate(cap.m_Right.m_Left, points, threshold, gap, !junction.Terminus);
                if (!junction.Terminus && junction.Radius > 0)
                    AppendArc(points, center, junction.Radius, cap.m_Right.m_Left.d, exit.a, gap);
                Interpolate(exit, points, threshold, gap, false);
                Interpolate(MathUtils.Invert(cap.m_Left.m_Right), points, threshold, gap, true);
            }
            else
            {
                Interpolate(entry, points, scale, 0.5f * scale, true);
                if (!junction.Terminus) AddDistinct(points, center);
                Interpolate(exit, points, scale, 0.5f * scale, true);
            }
            Interpolate(outgoing, points, scale, scale, false);
        }

        private static void AppendArc(List<float3> points, float3 center, float radius, float3 a, float3 b, float gap)
        {
            double from = Math.Atan2(a.x - center.x, a.z - center.z);
            double to = Math.Atan2(b.x - center.x, b.z - center.z);
            double arc = (from - to + 2 * Math.PI) % (2 * Math.PI);
            double step = 4 * Math.Asin(Math.Sqrt(Math.Min(1, gap / (2d * radius))));
            int sections = Math.Max(1, (int)Math.Ceiling(arc / step));
            for (int i = 0; i <= sections; i++)
            {
                double angle = from - arc * i / sections;
                AddDistinct(points, center + new float3((float)Math.Sin(angle), 0, (float)Math.Cos(angle)) * radius);
            }
        }

        // 从主线的端点沿反向切线延伸，避免连接曲线在交界处折返。
        private static float3 Handle(float3 node, float3 boundary, float3 tangent) =>
            boundary - math.normalizesafe(tangent - boundary) * (math.distance(node, boundary) * 0.33f);

        private static Bezier4x3 BuildStartConnection(float3 node, float3 boundary, float3 tangent) =>
            new Bezier4x3(node, node, Handle(node, boundary, tangent), boundary);

        private static Bezier4x3 BuildEndConnection(float3 boundary, float3 tangent, float3 node) =>
            new Bezier4x3(boundary, Handle(node, boundary, tangent), node, node);

        internal static List<float3> BuildPath(Bezier4x3 curve, float2 targetDelta)
        {
            var points = new List<float3>();
            Interpolate(Trim(curve, targetDelta.x, targetDelta.y), points, 2f, 4f, true);
            return points;
        }

        private static float Nearest(Bezier4x3 curve, float3 a, float3 b)
        {
            var da = MathUtils.Distance(curve, a, out var ta);
            var db = MathUtils.Distance(curve, b, out var tb);
            return da <= db ? ta : tb;
        }

        // 用两端的位置和切线恢复裁切后的三次曲线，负跨度自然保留反向路径。
        private static Bezier4x3 Trim(Bezier4x3 curve, float t0, float t1)
        {
            float3 HandleOffset(float t)
            {
                float u = 1f - t;
                return (t1 - t0) * (u * u * (curve.b - curve.a)
                    + 2f * t * u * (curve.c - curve.b) + t * t * (curve.d - curve.c));
            }
            var a = MathUtils.Position(curve, t0);
            var b = MathUtils.Position(curve, t1);
            return new Bezier4x3(a, a + HandleOffset(t0), b - HandleOffset(t1), b);
        }

        private static void Interpolate(Bezier4x3 curve, List<float3> points, float threshold, float gap, bool includeLast)
        {
            AddDistinct(points, curve.a);
            var line = MathUtils.Line(curve).xz;
            if (MathUtils.Distance(line, curve.b.xz, out _) > threshold
                || MathUtils.Distance(line, curve.c.xz, out _) > threshold)
            {
                int sections = (int)Math.Ceiling(MathUtils.Length(curve) / gap) + 1;
                for (int i = 1; i < sections; i++)
                    AddDistinct(points, MathUtils.Position(curve, (float)i / sections));
            }
            if (includeLast) AddDistinct(points, curve.d);
        }

        private static void AddDistinct(List<float3> points, float3 point)
        {
            if (points.Count == 0 || !points[points.Count - 1].Equals(point)) points.Add(point);
        }
    }
}
