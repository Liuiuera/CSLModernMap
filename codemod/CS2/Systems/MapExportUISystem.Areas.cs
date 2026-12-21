using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using Newtonsoft.Json;
using Unity.Collections;
using Unity.Entities;

namespace CSLModernMap.Systems
{
    /// <summary>采集区域和行政区数据</summary>
    public sealed partial class MapExportUISystem
    {
        private static int AreaId(Entity area) => area.Index + 1;

        private sealed class AreaExportResult
        {
            internal int AreaCount;
            internal int OwnerCount;
            internal bool Partial;
            internal readonly StringBuilder FacilityGroupsJson = new StringBuilder();
        }

        private sealed class AreaEntry
        {
            internal int Id;
            internal int? Owner;
            internal string Zone;
            internal string Name;
            internal string Source;
            internal float[] Center;
            internal float[][] Points;
        }

        private AreaExportResult AppendAreas(StringBuilder json, SortedDictionary<int, Entity> buildings, Dictionary<int, BuildingPrefab> included,
            Func<int, int> rootBuilding, Dictionary<int, List<int>> children, Game.UI.NameSystem names)
        {
            var result = new AreaExportResult();
            var entries = new List<AreaEntry>();
            var seen = new HashSet<int>();

            void AddArea(Entity area, string zone, Entity owner, string asset)
            {
                if (!seen.Add(area.Index)) return;
                float[][] points = null;
                if (EntityManager.HasComponent<Game.Areas.Node>(area))
                {
                    var nodes = EntityManager.GetBuffer<Game.Areas.Node>(area, true);
                    if (nodes.Length >= 3)
                    {
                        points = new float[nodes.Length][];
                        for (int i = 0; i < nodes.Length; i++)
                        {
                            var pos = nodes[i].m_Position;
                            points[i] = new[] { pos.x, pos.z };
                        }
                    }
                }
                float[] center = null;
                if (EntityManager.HasComponent<Game.Areas.Geometry>(area))
                {
                    var pos = EntityManager.GetComponentData<Game.Areas.Geometry>(area).m_CenterPosition;
                    center = new[] { pos.x, pos.z };
                }
                else if (owner != Entity.Null)
                {
                    var pos = EntityManager.GetComponentData<Game.Objects.Transform>(owner).m_Position;
                    center = new[] { pos.x, pos.z };
                }
                if (points == null) result.Partial = true;
                var name = GetRenderedDisplayName(names, owner == Entity.Null ? area : owner, "areas", out var custom);
                entries.Add(new AreaEntry
                {
                    Id = AreaId(area),
                    Owner = owner == Entity.Null ? (int?)null : owner.Index,
                    Zone = zone,
                    Name = name.Length > 0 ? name : asset,
                    Source = name.Length > 0 ? (custom ? "custom" : "game") : (asset.Length > 0 ? "asset" : "empty"),
                    Center = center,
                    Points = points
                });
            }

            void Districts(EntityQuery query, string zone)
            {
                using var areas = query.ToEntityArray(Allocator.Temp);
                foreach (var area in areas) AddArea(area, zone, Entity.Null, "");
            }

            if (m_LeisureDistrictQuery.HasValue) Districts(m_LeisureDistrictQuery.Value, "park");

            foreach (var building in buildings.Values)
            {
                if (!EntityManager.HasComponent<Game.Areas.SubArea>(building)) continue;
                var root = rootBuilding(building.Index);
                var owner = buildings[root];
                if (!included.TryGetValue(root, out var info)) info = ReadBuildingPrefab(GetPrefabEntity(owner));
                var asset = info.Name;
                var zone = ClassifyAreaKind(owner, info.Entity, ClassifyBuilding(owner, info));
                if (zone.Length == 0) continue;

                var areas = EntityManager.GetBuffer<Game.Areas.SubArea>(building, true);
                for (int i = 0; i < areas.Length; i++)
                    if (areas[i].m_Area != Entity.Null) AddArea(areas[i].m_Area, zone, owner, asset);
            }
            Districts(m_DistrictQuery, null);

            entries.Sort((a, b) => a.Id.CompareTo(b.Id));
            foreach (var entry in entries)
            {
                if (json.Length > 0) json.Append(',');
                json.Append(JsonConvert.SerializeObject(new
                {
                    id = entry.Id,
                    name = new { text = entry.Name, source = entry.Source },
                    kind = entry.Zone == null ? "DISTRICT" : "PARK_ZONE",
                    zone_kind = entry.Zone ?? "OTHER",
                    source_raw = entry.Zone ?? "",
                    grid_points = Array.Empty<int>(), grid_cell = 0,
                    boundary = entry.Points == null ? null : new { points = entry.Points },
                    position = entry.Center,
                    owner_building_id = entry.Owner
                }));
            }
            result.AreaCount = entries.Count;

            // 设施成员只取游戏给出的主楼和附属关系。区域重叠不会改变归属。
            var groups = entries.Where(a => a.Owner.HasValue).GroupBy(a => a.Owner.Value).OrderBy(g => g.Key);
            foreach (var group in groups)
            {
                var owner = group.Key;
                var first = group.First();
                var boundary = group.Where(a => a.Points != null).OrderByDescending(a => PolygonArea(a.Points)).FirstOrDefault();
                bool industry = first.Zone == "industry";
                var roots = included.ContainsKey(owner) ? new[] { owner } : Array.Empty<int>();
                var members = new SortedSet<int>();
                var pending = new Stack<int>(roots);
                while (pending.Count > 0)
                {
                    int id = pending.Pop();
                    if (members.Add(id) && children.TryGetValue(id, out var parts))
                        foreach (var part in parts) pending.Push(part);
                }

                if (result.OwnerCount++ > 0) result.FacilityGroupsJson.Append(',');
                result.FacilityGroupsJson.Append(JsonConvert.SerializeObject(new
                {
                    id = (industry ? "area:building:" : "facility:building:") + owner.ToString(CultureInfo.InvariantCulture),
                    semantic_level = industry ? "AREA" : "FACILITY",
                    kind = first.Zone == "campus" ? "university" : first.Zone,
                    name = new { text = first.Name, source = first.Source },
                    anchor = new[] { first.Center[0], 0f, first.Center[1] },
                    boundary = boundary == null ? null : new { points = boundary.Points },
                    source_zone_id = first.Id,
                    source_zone_ids = group.Select(a => a.Id),
                    member_building_ids = members,
                    root_building_ids = roots,
                    parent_group_id = ""
                }));
            }
            return result;
        }

        private static double PolygonArea(float[][] points)
        {
            double area = 0;
            var last = points[points.Length - 1];
            foreach (var point in points)
            {
                area += (double)last[0] * point[1] - (double)point[0] * last[1];
                last = point;
            }
            return Math.Abs(area) / 2;
        }

        private string ClassifyAreaKind(
            Entity owner,
            Entity prefab,
            (string Role, string Service, string SubService) classification)
        {
            if (EntityManager.HasComponent<Game.Buildings.TransportStation>(owner))
            {
                var station = EntityManager.GetComponentData<Game.Buildings.TransportStation>(owner);
                if (HasAnyValue(station.m_AircraftRefuelTypes))
                {
                    return "airport";
                }
                if (HasAnyValue(station.m_WatercraftRefuelTypes))
                {
                    return EntityManager.HasComponent<Game.Buildings.CargoTransportStation>(owner)
                        ? "cargo_harbor"
                        : "ship";
                }
            }

            if (classification.SubService == "PublicTransportPlane")
            {
                return "airport";
            }
            if (classification.SubService == "PublicTransportShip")
            {
                return EntityManager.HasComponent<Game.Buildings.CargoTransportStation>(owner)
                    ? "cargo_harbor"
                    : "ship";
            }
            if (classification.Role == "EDUCATION")
            {
                if (EntityManager.HasComponent<Game.Prefabs.SchoolData>(prefab)
                    && EntityManager.GetComponentData<Game.Prefabs.SchoolData>(prefab).m_EducationLevel == 4)
                    return "campus";
                return "";
            }
            if (classification.Role == "INDUSTRIAL"
                || classification.Service == "Industrial"
                || classification.Service == "PlayerIndustry")
            {
                return "industry";
            }
            if (classification.Role == "PARK_SERVICE" || classification.Role == "LEISURE")
            {
                return "park";
            }

            return "";
        }

        private static bool HasAnyValue<T>(T value)
        {
            return !EqualityComparer<T>.Default.Equals(value, default(T));
        }
    }
}
