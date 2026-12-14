using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using Colossal.Mathematics;
using Newtonsoft.Json;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using TransportType = Game.Prefabs.TransportType;

namespace CSLModernMap.Systems
{
    internal static class TransitExport
    {
        internal sealed class Result
        {
            internal string StopsJson;
            internal string LinesJson;
            internal string RoutesJson;
            internal int StopCount;
            internal int LineCount;
            internal int RouteCount => LineCount;
            internal int CargoRouteCount;
        }

        internal static Result Build(World world, EntityManager em, Func<Entity, string> getPrefabName,
            HashSet<Entity> exportedNetworks, Cs2DerivedNetworkState derived, CmmIssueCollector issues)
        {
            var names = world.GetOrCreateSystemManaged<Game.UI.NameSystem>();
            var servingLines = new Dictionary<Entity, List<int>>();
            var stops = CollectStops(em, getPrefabName, names, exportedNetworks, servingLines, issues);
            var lines = new List<object>();
            var routes = new List<object>();
            int cargoCount = 0;

            // 车辆、配色和路径都不影响客货分类。
            var entities = Query(em, ComponentType.ReadOnly<Game.Routes.TransportLine>());
            foreach (var line in entities)
            {
                var prefab = Prefab(em, line);
                if (!em.HasComponent<Game.Prefabs.TransportLineData>(prefab)) continue;

                var data = em.GetComponentData<Game.Prefabs.TransportLineData>(prefab);
                if (!data.m_PassengerTransport)
                {
                    cargoCount++;
                    continue;
                }

                var type = PassengerType(data.m_TransportType);
                if (type == null) continue;
                var kind = type.ToUpperInvariant();
                var prefabName = getPrefabName(prefab);
                object[] rgba = null;
                if (em.HasComponent<Game.Routes.Color>(line))
                {
                    var color = em.GetComponentData<Game.Routes.Color>(line).m_Color;
                    // JSON.NET 会把 byte[] 写成 Base64。查看器需要四个颜色分量。
                    rgba = new object[] { color.r, color.g, color.b, color.a };
                }
                lines.Add(new
                {
                    id = line.Index,
                    name = LineName(em, names, line, prefabName),
                    kind,
                    user_color = rgba,
                    bidirectional = (bool?)null,
                    branch = "",
                    source_raw = type
                });
                routes.Add(ReadRoute(em, line, kind, prefabName, servingLines, derived, issues));
            }

            return new Result
            {
                StopsJson = JsonConvert.SerializeObject(stops),
                LinesJson = JsonConvert.SerializeObject(lines),
                RoutesJson = JsonConvert.SerializeObject(routes),
                StopCount = stops.Count,
                LineCount = lines.Count,
                CargoRouteCount = cargoCount
            };
        }

        private static Entity[] Query(EntityManager em, params ComponentType[] components)
        {
            using var query = em.CreateEntityQuery(new EntityQueryDesc
            {
                All = components,
                None = new[] { ComponentType.ReadOnly<Game.Common.Deleted>(), ComponentType.ReadOnly<Game.Tools.Temp>() }
            });
            using var entities = query.ToEntityArray(Allocator.Temp);
            var sorted = entities.ToArray();
            Array.Sort(sorted, (a, b) => a.Index.CompareTo(b.Index));
            return sorted;
        }

        private static string PassengerType(TransportType? type) => type switch
        {
            TransportType.Bus => "Bus",
            TransportType.Ferry => "Ferry",
            TransportType.Train => "Train",
            TransportType.Tram => "Tram",
            TransportType.Ship => "Ship",
            TransportType.Subway => "Metro",
            _ => null
        };

        private static Entity Prefab(EntityManager em, Entity entity) =>
            em.HasComponent<Game.Prefabs.PrefabRef>(entity)
                ? em.GetComponentData<Game.Prefabs.PrefabRef>(entity).m_Prefab : Entity.Null;

        private static List<object> CollectStops(EntityManager em, Func<Entity, string> getPrefabName,
            Game.UI.NameSystem names, HashSet<Entity> networks, Dictionary<Entity, List<int>> servingLines,
            CmmIssueCollector issues)
        {
            // 只需站台本身和坐标。预制体、道路锚点缺失都不应打断停靠顺序。
            var entities = Query(em,
                ComponentType.ReadOnly<Game.Routes.TransportStop>(),
                ComponentType.ReadOnly<Game.Objects.Transform>());
            var stops = new List<object>(entities.Length);
            foreach (var stop in entities)
            {
                var prefab = Prefab(em, stop);
                TransportType? type = em.HasComponent<Game.Prefabs.TransportStopData>(prefab)
                    ? em.GetComponentData<Game.Prefabs.TransportStopData>(prefab).m_TransportType : null;
                var kind = type switch
                {
                    TransportType.Airplane => "AIRPLANE",
                    TransportType.Helicopter => "HELICOPTER",
                    _ => PassengerType(type)?.ToUpperInvariant() ?? "OTHER"
                };
                var (station, source, node) = StopReferences(em, stop, networks);
                var name = StopName(names, stop, station, kind, issues);
                var pos = em.GetComponentData<Game.Objects.Transform>(stop).m_Position;
                var lineIds = new List<int>();
                servingLines.Add(stop, lineIds);
                stops.Add(new
                {
                    id = stop.Index,
                    network_node_id = node,
                    kind,
                    name = new { text = name.Text, source = name.Source },
                    position = new { pos.x, pos.y, pos.z },
                    platform_hint = "",
                    source_raw = getPrefabName(prefab),
                    name_kind = name.Kind,
                    name_entity_id = name.Id,
                    station_group = station == Entity.Null ? null : new { entity_id = station.Index, source },
                    serving_line_ids = lineIds,
                    serving_group_ids = Array.Empty<int>()
                });
            }
            return stops;
        }

        private static (Entity Station, string Source, int? Node) StopReferences(
            EntityManager em, Entity stop, HashSet<Entity> networks)
        {
            Entity station = Entity.Null;
            string source = null;
            int? node = null;

            void SetStation(Entity candidate, string relation)
            {
                if (station != Entity.Null || !em.HasComponent<Game.Prefabs.TransportStationData>(Prefab(em, candidate))) return;
                station = candidate;
                source = relation;
            }

            int? Anchor(Entity edge, float position)
            {
                // 路网导出时已经保留了这条边的两个端点。
                if (!networks.Contains(edge)) return null;
                var road = em.GetComponentData<Game.Net.Edge>(edge);
                return (position < .5f ? road.m_Start : road.m_End).Index;
            }

            SetStation(em.GetComponentData<Game.Routes.TransportStop>(stop).m_AccessRestriction, "AccessRestriction");
            var current = stop;
            var owners = new HashSet<Entity>();
            while (owners.Add(current))
            {
                if (!node.HasValue && em.HasComponent<Game.Buildings.Building>(current))
                {
                    var building = em.GetComponentData<Game.Buildings.Building>(current);
                    node = Anchor(building.m_RoadEdge, building.m_CurvePosition);
                }
                if (em.HasComponent<Game.Objects.Attached>(current))
                {
                    var attached = em.GetComponentData<Game.Objects.Attached>(current);
                    SetStation(attached.m_Parent, "Parent");
                    node ??= Anchor(attached.m_Parent, attached.m_CurvePosition);
                }
                if (station != Entity.Null && node.HasValue) break;
                if (!em.HasComponent<Game.Common.Owner>(current)) break;
                current = em.GetComponentData<Game.Common.Owner>(current).m_Owner;
                SetStation(current, "Owner");
            }
            return (station, source, node);
        }

        private static (string Text, string Source, string Kind, int Id) StopName(
            Game.UI.NameSystem names, Entity stop, Entity station, string kind, CmmIssueCollector issues)
        {
            var text = MapExportUISystem.GetRenderedDisplayName(names, stop, "transit", out var custom);
            if (custom) return (text, "custom", "station", stop.Index);
            if (station != Entity.Null)
            {
                var label = MapExportUISystem.GetRenderedDisplayName(names, station, "transit", out custom);
                if (!string.IsNullOrWhiteSpace(label))
                    return (label, custom ? "custom" : "game", "station", station.Index);
            }
            if (kind != "METRO" && !string.IsNullOrWhiteSpace(text))
                return (text, "game", "unknown", stop.Index);

            issues.WarnGrouped("TRANSIT_STOP_NAME_UNRESOLVED", "站台缺少有效显示名，已保留空名", "Stop " + stop.Index);
            return ("", "empty", kind == "METRO" ? "template" : "unknown", stop.Index);
        }

        private static string LineName(EntityManager em, Game.UI.NameSystem names, Entity line, string prefab)
        {
            if (!em.HasComponent<Game.Routes.RouteNumber>(line))
                return MapExportUISystem.GetRenderedDisplayName(names, line, "transit", out _);
            try
            {
                if (names.TryGetCustomName(line, out var name) && !string.IsNullOrEmpty(name)) return name;
                var number = em.GetComponentData<Game.Routes.RouteNumber>(line).m_Number;
                var labels = Game.SceneFlow.GameManager.instance.localizationManager.activeDictionary;
                if (labels.TryGetValue("Assets.ROUTE_NAME[" + prefab + "]", out var template))
                    return template.Replace("{NUMBER}", number.ToString(CultureInfo.InvariantCulture));
            }
            catch (Exception error)
            {
                Mod.log.Warn("[transit] 线路名读取失败: " + error.Message);
            }
            return "";
        }

        // 借用游戏的只读数组。缺少某类路径数据时，自然按空数组遍历。
        private static NativeArray<T> Buffer<T>(EntityManager em, Entity entity)
            where T : unmanaged, IBufferElementData =>
            em.HasBuffer<T>(entity) ? em.GetBuffer<T>(entity, true).AsNativeArray() : default;

        private static object ReadRoute(EntityManager em, Entity line, string kind, string prefabName,
            Dictionary<Entity, List<int>> servingLines, Cs2DerivedNetworkState derived, CmmIssueCollector issues)
        {
            var waypoints = Buffer<Game.Routes.RouteWaypoint>(em, line);
            var visits = new List<(int StopId, int Waypoint)>();
            for (int i = 0; i < waypoints.Length; i++)
            {
                var waypoint = waypoints[i].m_Waypoint;
                if (!em.HasComponent<Game.Routes.Connected>(waypoint)) continue;
                var stop = em.GetComponentData<Game.Routes.Connected>(waypoint).m_Connected;
                if (em.HasComponent<Game.Routes.TaxiStand>(stop)) continue;
                if (!servingLines.TryGetValue(stop, out var lines))
                {
                    if (em.HasComponent<Game.Routes.TransportStop>(stop))
                        issues.WarnGrouped("TRANSIT_ROUTE_STOP_UNRESOLVED", "线路停靠点未导出，已跳过引用",
                            "Line " + line.Index + ", waypoint " + i + ": stop " + stop.Index);
                    continue;
                }

                visits.Add((stop.Index, i));
                // 同一条线路可多次停靠同一站，站台的服务线路只记一次。
                if (lines.Count == 0 || lines[lines.Count - 1] != line.Index) lines.Add(line.Index);
            }

            var segments = new Dictionary<int, Entity>();
            var links = Buffer<Game.Routes.RouteSegment>(em, line);
            // Segment.m_Index 是原始航点序号。倒序填入，重复索引仍取首条。
            for (int i = links.Length - 1; i >= 0; i--)
            {
                var segment = links[i].m_Segment;
                if (em.HasComponent<Game.Routes.Segment>(segment))
                    segments[em.GetComponentData<Game.Routes.Segment>(segment).m_Index] = segment;
            }

            bool AppendPath(int index, List<int> path)
            {
                if (!segments.TryGetValue(index, out var segment))
                {
                    issues.WarnGrouped("TRANSIT_SEGMENT_MISSING", "线路路段缺失，已保留停靠顺序",
                        "Line " + line.Index + ", waypoint " + index);
                    return false;
                }
                try
                {
                    return ReadSegmentPath(em, segment, kind, derived, path, issues);
                }
                catch (Exception e) when (e is ArgumentException || e is InvalidOperationException || e is IndexOutOfRangeException)
                {
                    issues.WarnGrouped("TRANSIT_PATH_UNAVAILABLE", "线路路段路径无法读取，已跳过",
                        "Line " + line.Index + ", segment " + segment.Index + ": " + e.Message);
                    return false;
                }
            }

            var legs = TransitRouteIntervals.Build(visits, waypoints.Length,
                segments.ContainsKey(waypoints.Length - 1), AppendPath, out var closed);
            var mappedLegs = legs.Count(leg => leg.Path.Count > 0);
            return new
            {
                id = line.Index,
                line_id = line.Index,
                direction = closed ? "loop" : "outbound",
                stop_ids = visits.Select(visit => visit.StopId),
                is_closed = closed,
                geometry_kind = mappedLegs > 0 ? "path_chain" : "stop_direct",
                path_segment_ids = mappedLegs == legs.Count ? legs.SelectMany(leg => leg.Path) : Enumerable.Empty<int>(),
                legs = legs.Select(leg => new
                {
                    from_stop_index = leg.From, to_stop_index = leg.To, path_segment_ids = leg.Path
                }),
                source_raw = prefabName,
                group_id = (int?)null
            };
        }

        private static bool ReadSegmentPath(EntityManager em, Entity segment, string kind,
            Cs2DerivedNetworkState derived, List<int> path, CmmIssueCollector issues)
        {
            void Add(Bezier4x3 curve, float2 delta)
            {
                int id = derived.AddRouteSegment(kind, Cs2Geometry.BuildPath(curve, delta));
                if (id != 0) path.Add(id);
            }

            int start = path.Count;
            var curves = Buffer<Game.Routes.CurveElement>(em, segment);
            for (int i = 0; i < curves.Length; i++)
                Add(curves[i].m_Curve, new float2(0f, 1f));
            if (path.Count != start) return true;

            var elements = Buffer<Game.Pathfind.PathElement>(em, segment);
            for (int i = 0; i < elements.Length; i++)
            {
                var element = elements[i];
                if (!em.HasComponent<Game.Net.Curve>(element.m_Target)) continue;
                Add(em.GetComponentData<Game.Net.Curve>(element.m_Target).m_Bezier,
                    element.m_TargetDelta);
            }
            if (path.Count != start) return true;
            issues.WarnGrouped("TRANSIT_PATH_MISSING", "线路缺少可用曲线，已保留站序", "Segment " + segment.Index);
            return false;
        }
    }
}
