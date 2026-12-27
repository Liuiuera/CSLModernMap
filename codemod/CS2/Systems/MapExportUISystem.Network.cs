using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Net = Game.Net;
using Prefabs = Game.Prefabs;

namespace CSLModernMap.Systems
{
    /// <summary>采集道路和网络数据</summary>
    public sealed partial class MapExportUISystem
    {
        private int AppendNodes(StringBuilder json, HashSet<Entity> exportedNodes, TrafficExport traffic)
        {
            using var entities = m_NodeQuery.ToEntityArray(Allocator.Temp);
            for (var i = 0; i < entities.Length; i++)
            {
                var entity = entities[i];
                var position = EntityManager.GetComponentData<Net.Node>(entity).m_Position;
                exportedNodes.Add(entity);
                traffic.AddLight(EntityManager, entity, position);
                if (i > 0) json.AppendLine(",");
                json.Append("    {\"id\": ").Append(entity.Index).Append(", \"pos\": ");
                AppendVec3(json, position);
                CmmJson.AppendProperty(json, "mode_hint", GetNodeModeHint(entity));
                json.Append(", \"station_service\": null, \"source_raw\": \"\"}");
            }
            return entities.Length;
        }

        private int AppendNetworks(
            StringBuilder json, HashSet<Entity> exportedNodes, HashSet<Entity> exportedNetworks,
            TrafficExport traffic, CmmIssueCollector issues,
            out Dictionary<int, int> networkGrowth, out Dictionary<Entity, (string Custom, string Game)> names, out string anRoadNames)
        {
            m_NetCompositionCache.Clear();
            m_RoadSizeClassCache.Clear();

            using var entities = m_EdgeQuery.ToEntityArray(Allocator.Temp);
            var sorted = entities.ToArray();
            networkGrowth = ReadGrowthLayer("Network", issues, () => ReadNetworkGrowth(sorted, issues));
            Array.Sort(sorted, (a, b) => a.Index.CompareTo(b.Index));
            var nameSystem = World.GetOrCreateSystemManaged<Game.UI.NameSystem>();
            names = new Dictionary<Entity, (string Custom, string Game)>();
            var an = AnRoadNames.Find(AppDomain.CurrentDomain.GetAssemblies(), issues);
            Func<Entity, (string, bool)> readAnName = owner =>
            {
                var custom = nameSystem.TryGetCustomName(owner, out var name) && !string.IsNullOrEmpty(name);
                // 手动命名的高速仍要读取 A&N 绘制的编号和方向。
                var label = nameSystem.GetRenderedLabelName(owner);
                return (custom && string.IsNullOrEmpty(label) ? name : label, custom);
            };
            var context = new Cs2Geometry.RoadGeometryContext(EntityManager);
            var written = 0;
            foreach (var entity in sorted)
            {
                if (!EntityManager.HasComponent<Net.Curve>(entity)) continue;
                var edge = EntityManager.GetComponentData<Net.Edge>(entity);
                if (!exportedNodes.Contains(edge.m_Start) || !exportedNodes.Contains(edge.m_End)) continue;

                var section = GetNetCompositionInfo(entity);
                var kind = GetNetworkKind(section);
                if (kind == null) continue;

                bool isRoad = kind == "ROAD";
                var curve = EntityManager.GetComponentData<Net.Curve>(entity).m_Bezier;
                var geometry = context.Build(entity, edge, curve,
                    isRoad || kind == "BEAUTIFICATION" ? section.Width : 0f);
                var points = geometry.Centerline;
                if (points.Count < 2) continue;

                var prefab = GetPrefabEntity(entity);
                var name = GetPrefabName(prefab);
                var level = GetNetworkLevel(kind, section, prefab);
                var displayName = "";
                var gameName = "";
                if (isRoad && section.Road)
                {
                    var owner = EntityManager.HasComponent<Net.Aggregated>(entity)
                        ? EntityManager.GetComponentData<Net.Aggregated>(entity).m_Aggregate : entity;
                    if (owner == Entity.Null) owner = entity;
                    if (!names.TryGetValue(owner, out var pair))
                    {
                        string label = GetRenderedDisplayName(nameSystem, owner, "networks", out var custom);
                        names[owner] = pair = custom ? (label, "") : ("", label);
                    }
                    displayName = pair.Custom;
                    gameName = pair.Game;
                    an?.Add(EntityManager, entity, readAnName);
                }

                exportedNetworks.Add(entity);
                if (written++ > 0) json.AppendLine(",");
                json.Append("    {\"id\": ").Append(entity.Index);
                CmmJson.AppendProperty(json, "kind", kind);
                CmmJson.AppendGrowth(json, networkGrowth, entity.Index);
                json.Append(", \"start_id\": ").Append(edge.m_Start.Index)
                    .Append(", \"end_id\": ").Append(edge.m_End.Index)
                    .Append(", \"geometry\": {\"points\": [");
                AppendPoints(json, points);
                json.Append("]}");
                if (geometry.Footprint != null) AppendFootprint(json, geometry.Footprint);
                CmmJson.AppendProperty(json, "mode", section.Form);
                json.Append(", \"width\": ").Append(CmmJson.FormatFloat(section.Width));
                if (level != null) CmmJson.AppendProperty(json, "level", level);
                if (section.HasLanes)
                {
                    json.Append(", \"lane_summary\": {\"car_lane_count\": ").Append(section.CarLanes)
                        .Append(", \"direction\": ").Append(section.Direction.ToString(CultureInfo.InvariantCulture)).Append('}');
                }
                else json.Append(", \"lane_summary\": null");

                CmmJson.AppendTrackKinds(json, kind, section.Tram, section.Train, section.Subway);
                json.Append(", \"transit_for\": null, \"path_segment_ids\": [], \"platform\": false");
                CmmJson.AppendProperty(json, "name", name);
                CmmJson.AppendProperty(json, "display_name", displayName);
                CmmJson.AppendProperty(json, "game_name", gameName);
                CmmJson.AppendProperty(json, "source_raw", name);
                if (isRoad)
                {
                    var car = traffic.CaptureRoad(EntityManager, entity, curve, section.Road,
                        points, section.Width, displayName, name, level, issues);
                    car.AppendTo(json);
                }
                json.Append('}');
            }
            anRoadNames = an?.Finish(names);
            if (traffic.SegmentCount > 0 && traffic.ValidSegmentCount == 0)
                issues.Warn("TRAFFIC_UNAVAILABLE", "没有可用的道路拥堵数据，地图仍可正常使用。");
            return written;
        }

        private struct NetCompositionInfo
        {
            internal float Width;
            internal int CarLanes, Direction;
            internal bool Tram, Train, Subway, Road, Marker, HasLanes, HasPedestrianLanes;
            internal bool Highway, Taxiway, Runway, AirspaceOnly, Waterway, Pathway;
            internal string Form;
        }

        private NetCompositionInfo GetNetCompositionInfo(Entity segment)
        {
            var composition = EntityManager.HasComponent<Net.Composition>(segment)
                ? EntityManager.GetComponentData<Net.Composition>(segment).m_Edge : Entity.Null;
            // 缓存共用的横断面，实体自身的轨道标记只补在本段的副本上。
            if (!m_NetCompositionCache.TryGetValue(composition, out var info))
            {
                info = new NetCompositionInfo { Form = "GROUND" };
                if (composition != Entity.Null) ReadComposition(composition, ref info);
                m_NetCompositionCache[composition] = info;
            }

            info.Road = EntityManager.HasComponent<Net.Road>(segment);
            info.Marker = EntityManager.HasComponent<Net.Marker>(segment);
            info.Tram = info.Tram || EntityManager.HasComponent<Net.TramTrack>(segment);
            info.Train = info.Train || EntityManager.HasComponent<Net.TrainTrack>(segment);
            info.Subway = info.Subway || EntityManager.HasComponent<Net.SubwayTrack>(segment);
            return info;
        }

        private void ReadComposition(Entity composition, ref NetCompositionInfo info)
        {
            if (EntityManager.HasComponent<Prefabs.NetCompositionData>(composition))
            {
                var data = EntityManager.GetComponentData<Prefabs.NetCompositionData>(composition);
                info.Width = math.max(data.m_Width, 0f);
                var state = data.m_State;
                bool forward = (state & (Prefabs.CompositionState.HasForwardRoadLanes
                    | Prefabs.CompositionState.HasForwardTrackLanes)) != 0;
                bool backward = (state & (Prefabs.CompositionState.HasBackwardRoadLanes
                    | Prefabs.CompositionState.HasBackwardTrackLanes)) != 0;
                info.Direction = forward == backward ? 0 : forward ? 1 : -1;
                info.HasPedestrianLanes = (state & Prefabs.CompositionState.HasPedestrianLanes) != 0;
                var flags = data.m_Flags.m_General;
                if ((flags & Prefabs.CompositionFlags.General.Tunnel) != 0) info.Form = "TUNNEL";
                else if ((flags & Prefabs.CompositionFlags.General.Elevated) != 0) info.Form = "ELEVATED";
            }

            if (EntityManager.HasComponent<Prefabs.RoadComposition>(composition))
            {
                var road = EntityManager.GetComponentData<Prefabs.RoadComposition>(composition);
                info.Highway = ((int)road.m_Flags & (int)Prefabs.RoadFlags.UseHighwayRules) != 0;
            }

            if (EntityManager.HasComponent<Prefabs.TaxiwayComposition>(composition))
            {
                var flags = EntityManager.GetComponentData<Prefabs.TaxiwayComposition>(composition).m_Flags;
                info.AirspaceOnly = flags == Prefabs.TaxiwayFlags.Airspace;
                info.Runway = (flags & Prefabs.TaxiwayFlags.Runway) != 0;
                info.Taxiway = !info.AirspaceOnly && !info.Runway;
            }
            info.Waterway = EntityManager.HasComponent<Prefabs.WaterwayComposition>(composition);
            info.Pathway = EntityManager.HasComponent<Prefabs.PathwayComposition>(composition);

            info.HasLanes = EntityManager.HasBuffer<Prefabs.NetCompositionLane>(composition);
            if (!info.HasLanes) return;
            var lanes = EntityManager.GetBuffer<Prefabs.NetCompositionLane>(composition, true);
            for (int i = 0; i < lanes.Length; i++)
            {
                var lane = lanes[i];
                var prefab = lane.m_Lane;
                if ((lane.m_Flags & Prefabs.LaneFlags.Master) != 0 || prefab == Entity.Null) continue;
                if (EntityManager.HasComponent<Prefabs.NetLaneData>(prefab))
                {
                    var flags = EntityManager.GetComponentData<Prefabs.NetLaneData>(prefab).m_Flags;
                    info.Waterway |= (flags & Prefabs.LaneFlags.OnWater) != 0;
                }
                if (EntityManager.HasComponent<Prefabs.CarLaneData>(prefab))
                {
                    var types = EntityManager.GetComponentData<Prefabs.CarLaneData>(prefab).m_RoadTypes;
                    if ((types & Net.RoadTypes.Car) != 0) info.CarLanes++;
                    if ((types & Net.RoadTypes.Watercraft) != 0) info.Waterway = true;
                }
                if (EntityManager.HasComponent<Prefabs.TrackLaneData>(prefab))
                {
                    var types = EntityManager.GetComponentData<Prefabs.TrackLaneData>(prefab).m_TrackTypes;
                    info.Tram |= (types & Net.TrackTypes.Tram) != 0;
                    info.Train |= (types & Net.TrackTypes.Train) != 0;
                    info.Subway |= (types & Net.TrackTypes.Subway) != 0;
                }
            }
        }

        internal static void AppendPoints(StringBuilder json, List<float3> points)
        {
            for (int i = 0; i < points.Count; i++)
            {
                if (i > 0) json.Append(',');
                AppendVec3(json, points[i]);
            }
        }

        private static void AppendFootprint(StringBuilder json, List<float3> points)
        {
            json.Append(", \"footprint\": {\"points\": [");
            for (int i = 0; i < points.Count; i++)
            {
                if (i > 0) json.Append(',');
                json.Append('[').Append(CmmJson.FormatFloat(points[i].x))
                    .Append(',').Append(CmmJson.FormatFloat(points[i].z)).Append(']');
            }
            json.Append("]}");
        }

        private Entity GetPrefabEntity(Entity entity) =>
            EntityManager.HasComponent<Prefabs.PrefabRef>(entity)
                ? EntityManager.GetComponentData<Prefabs.PrefabRef>(entity).m_Prefab : Entity.Null;

        private string GetRoadSizeClass(Entity prefab)
        {
            if (prefab == Entity.Null) return "";
            if (m_RoadSizeClassCache.TryGetValue(prefab, out var cached)) return cached;
            string size = "";
            if (EntityManager.HasComponent<Prefabs.UIObjectData>(prefab))
            {
                var group = EntityManager.GetComponentData<Prefabs.UIObjectData>(prefab).m_Group;
                size = GetPrefabName(group) switch
                {
                    "RoadsLargeRoads" or "RoadsMediumRoads" => "MAIN",
                    "RoadsSmallRoads" => "BRANCH",
                    _ => ""
                };
            }
            m_RoadSizeClassCache[prefab] = size;
            return size;
        }

        private string GetNetworkLevel(string kind, NetCompositionInfo section, Entity prefab)
        {
            if (kind == "BEAUTIFICATION") return "BEAUTIFICATION";
            if (kind != "ROAD") return null;
            if (section.Runway || section.Taxiway) return "SPECIAL";
            if (section.Highway) return "HIGHWAY";
            if (section.CarLanes == 0 && section.HasPedestrianLanes) return "BEAUTIFICATION";
            var size = GetRoadSizeClass(prefab);
            return size.Length != 0 ? size : section.Width >= 24f ? "MAIN" : "BRANCH";
        }
    }
}
