using System;
using System.Collections.Generic;
using System.Text;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    /// <summary>整理建筑结构及其归属关系</summary>
    public sealed partial class MapExportUISystem
    {
        private SortedDictionary<int, Entity> CollectBuildingEntities(out Dictionary<int, int> parents)
        {
            parents = new Dictionary<int, int>();
            var buildings = new SortedDictionary<int, Entity>();
            using var roots = m_BuildingQuery.ToEntityArray(Allocator.Temp);
            var pending = new Stack<(Entity Entity, int Parent)>();
            foreach (var root in roots)
            {
                buildings.Add(root.Index, root);
                pending.Push((root, root.Index));
            }

            // 同一对象也可能直接出现在根查询中。只读一次子对象缓冲区。
            var visited = new HashSet<int>();
            while (pending.Count > 0)
            {
                var (entity, parent) = pending.Pop();
                if (!visited.Add(entity.Index) || !EntityManager.HasComponent<Game.Objects.SubObject>(entity)) continue;
                var objects = EntityManager.GetBuffer<Game.Objects.SubObject>(entity, true);
                for (int i = 0; i < objects.Length; i++)
                {
                    var child = objects[i].m_SubObject;
                    if (!EntityManager.Exists(child) || EntityManager.HasComponent<Game.Common.Deleted>(child)
                        || EntityManager.HasComponent<Game.Tools.Temp>(child)) continue;
                    var prefab = GetPrefabEntity(child);
                    bool building = buildings.ContainsKey(child.Index) ||
                        (EntityManager.HasComponent<Game.Objects.Transform>(child)
                         && (EntityManager.HasComponent<Game.Prefabs.BuildingData>(prefab)
                             || EntityManager.HasComponent<Game.Prefabs.BuildingExtensionData>(prefab)));
                    if (building)
                    {
                        buildings[child.Index] = child;
                        parents[child.Index] = parent;
                    }
                    pending.Push((child, building ? child.Index : parent));
                }
            }
            return buildings;
        }

        private sealed class BuildingStructure
        {
            internal int Id;
            internal int MeshIndex;
            internal float2[] Points;
            internal float? Height;
            internal float Elevation;
        }

        private Dictionary<int, List<BuildingStructure>> CollectBuildingStructures(
            List<Entity> entities, Dictionary<int, BuildingPrefab> included,
            Dictionary<int, List<int>> children, Dictionary<int, int> parents, CmmIssueCollector issues)
        {
            var result = new Dictionary<int, List<BuildingStructure>>();
            var nextId = int.MaxValue;
            foreach (var entity in entities)
            {
                var info = included[entity.Index];
                if (!info.HasParts) continue;
                var transform = EntityManager.GetComponentData<Game.Objects.Transform>(entity);
                var meshes = EntityManager.GetBuffer<Game.Prefabs.SubMesh>(info.Entity, true);
                var parts = new List<BuildingStructure>();
                for (var i = 0; i < meshes.Length; i++)
                {
                    var part = ReadBuildingStructure(meshes[i], i, transform, entity.Index, issues);
                    if (part == null) continue;
                    while (included.ContainsKey(nextId)) nextId--;
                    var id = nextId--;
                    part.Id = id;
                    parts.Add(part);
                    AddChildLink(children, parents, entity.Index, id);
                }
                if (parts.Count > 0) result[entity.Index] = parts;
            }
            return result;
        }

        private BuildingStructure ReadBuildingStructure(Game.Prefabs.SubMesh mesh, int index,
            Game.Objects.Transform transform, int buildingId, CmmIssueCollector issues)
        {
            var normalStates = Game.Prefabs.SubMeshFlags.HasTransform
                | Game.Prefabs.SubMeshFlags.RequireClear | Game.Prefabs.SubMeshFlags.RequireSafe;
            if ((mesh.m_Flags & ~normalStates) != 0)
            {
                return null;
            }
            if (!EntityManager.HasComponent<Game.Prefabs.MeshData>(mesh.m_SubMesh))
            {
                issues.WarnGrouped("BUILDING_STRUCTURE_UNAVAILABLE", "Active building mesh bounds are missing", "Building " + buildingId
                    + ", mesh " + index + " omitted: missing mesh bounds");
                return null;
            }
            var data = EntityManager.GetComponentData<Game.Prefabs.MeshData>(mesh.m_SubMesh);
            // 游戏的 ObjectInitializeSystem 将零值解释为默认层。
            var layers = data.m_DefaultLayers == 0 ? Game.Prefabs.MeshLayer.Default : data.m_DefaultLayers;
            if ((data.m_AvailableTypes & Game.Prefabs.MeshType.Object) == 0
                || (layers & (Game.Prefabs.MeshLayer.Default | Game.Prefabs.MeshLayer.Moving)) == 0
                || (data.m_State & Game.Prefabs.MeshFlags.Decal) != 0)
            {
                return null;
            }
            var min = data.m_Bounds.min;
            var max = data.m_Bounds.max;
            if (!math.all(math.isfinite(min)) || !math.all(math.isfinite(max)) || math.any(max < min))
            {
                issues.WarnGrouped("BUILDING_STRUCTURE_UNAVAILABLE", "Building mesh bounds are invalid", "Building " + buildingId
                    + ", mesh " + index + " omitted: invalid mesh bounds");
                return null;
            }
            if (max.x <= min.x || max.z <= min.z)
            {
                return null;
            }
            bool hasTransform = (mesh.m_Flags & Game.Prefabs.SubMeshFlags.HasTransform) != 0;
            float3 offset = hasTransform ? mesh.m_Position : float3.zero;
            var rotation = hasTransform ? mesh.m_Rotation : quaternion.identity;
            var center = transform.m_Position + math.rotate(transform.m_Rotation, offset);
            var orientation = math.mul(transform.m_Rotation, rotation);
            float2 Corner(float x, float z) => (center + math.rotate(orientation, new float3(x, min.y, z))).xz;
            var part = new BuildingStructure
            {
                MeshIndex = index,
                Points = new[] { Corner(min.x, min.z), Corner(max.x, min.z), Corner(max.x, max.z), Corner(min.x, max.z) }
            };
            if (BuildingHeight.TryMeasure(min, max, offset, rotation, new float3(1f),
                transform.m_Position, transform.m_Rotation, out var height, out var elevation))
            {
                part.Height = height;
                part.Elevation = elevation;
            }
            return part;
        }

        private static void AppendHeight(StringBuilder json, float height, float elevation, string source)
        {
            var heightText = CmmJson.FormatFloat(height);
            var elevationText = CmmJson.FormatFloat(elevation);
            json.Append(", \"height_m\": ").Append(heightText);
            json.Append(", \"base_elevation_m\": ").Append(elevationText);
            CmmJson.AppendProperty(json, "height_source", source);
        }

        private static void AppendBuildingStructure(StringBuilder json, BuildingStructure part,
            int parentId, string prefabName, (string Role, string Service, string SubService) classification,
            (string Id, string Name, string Locale) category, Dictionary<int, int> buildingGrowth)
        {
            json.Append("    {\"id\": ").Append(part.Id);
            CmmJson.AppendGrowth(json, buildingGrowth, part.Id);
            CmmJson.AppendProperty(json, "name", prefabName + " mesh " + part.MeshIndex);
            AppendBuildingCategory(json, category);
            CmmJson.AppendProperty(json, "role", classification.Role);
            CmmJson.AppendProperty(json, "service", classification.Service);
            CmmJson.AppendProperty(json, "sub_service", classification.SubService);
            CmmJson.AppendProperty(json, "icls", prefabName);
            CmmJson.AppendProperty(json, "source_raw", prefabName);
            CmmJson.AppendProperty(json, "geometry_source", "cs2:mesh-bounds");
            if (part.Height.HasValue)
                AppendHeight(json, part.Height.Value, part.Elevation, "cs2:mesh-bounds");
            json.Append(", \"parent_id\": ").Append(parentId)
                .Append(", \"parent_building_id\": ").Append(parentId)
                .Append(", \"child_ids\": [], \"footprint\": {\"points\": [");
            for (var i = 0; i < part.Points.Length; i++)
            {
                if (i > 0) json.Append(", ");
                json.Append('[').Append(CmmJson.FormatFloat(part.Points[i].x)).Append(", ")
                    .Append(CmmJson.FormatFloat(part.Points[i].y)).Append(']');
            }
            json.Append("]}}");
        }
    }
}
