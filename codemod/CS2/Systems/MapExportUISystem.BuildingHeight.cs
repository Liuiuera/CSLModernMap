using System.Collections.Generic;
using System.Text;
using Game.Prefabs;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private sealed class BuildingPrefab
        {
            internal Entity Entity;
            internal string Name;
            internal float2 Lot;
            internal (float3 Min, float3 Max)? Bounds;
            internal (string Id, string Name, string Locale) Category;
            internal (string Role, string Service, string SubService) Zone;
            internal List<string> NameTokens;
            internal bool HasParts;
        }

        private BuildingPrefab ReadBuildingPrefab(Entity prefab)
        {
            var info = new BuildingPrefab { Entity = prefab, Name = GetPrefabName(prefab) };
            bool building = EntityManager.HasComponent<BuildingData>(prefab);
            bool extension = EntityManager.HasComponent<BuildingExtensionData>(prefab);
            if (building)
            {
                var lot = EntityManager.GetComponentData<BuildingData>(prefab).m_LotSize;
                info.Lot = new float2(lot.x, lot.y) * CellSizeMeters;
            }
            if (extension && math.any(info.Lot <= 0f))
            {
                var lot = EntityManager.GetComponentData<BuildingExtensionData>(prefab).m_LotSize;
                info.Lot = new float2(lot.x, lot.y) * CellSizeMeters;
            }

            if (EntityManager.HasComponent<ObjectGeometryData>(prefab))
            {
                var geometry = EntityManager.GetComponentData<ObjectGeometryData>(prefab);
                if (math.any(info.Lot <= 0f)) info.Lot = geometry.m_Size.xz;
                if ((geometry.m_Flags & Game.Objects.GeometryFlags.Marker) == 0)
                    info.Bounds = (geometry.m_Bounds.min, geometry.m_Bounds.max);
            }

            bool zoned = EntityManager.HasComponent<SpawnableBuildingData>(prefab);
            var category = zoned ? EntityManager.GetComponentData<SpawnableBuildingData>(prefab).m_ZonePrefab : prefab;
            info.Category = ReadBuildingCategory(category);
            if (zoned && EntityManager.HasComponent<ZoneData>(category))
                info.Zone = ClassifyByZone(EntityManager.GetComponentData<ZoneData>(category));
            if (info.Zone.Role == null) info.NameTokens = Tokens(info.Name);
            info.HasParts = !zoned && (building || extension) && EntityManager.HasComponent<SubMesh>(prefab);
            return info;
        }

        private static void AppendObjectHeight(StringBuilder json, BuildingPrefab info, Game.Objects.Transform transform)
        {
            if (info.Bounds is { } bounds && BuildingHeight.TryMeasure(bounds.Min, bounds.Max,
                float3.zero, quaternion.identity, new float3(1f), transform.m_Position, transform.m_Rotation,
                out var height, out var elevation))
                AppendHeight(json, height, elevation, "cs2:render-bounds");
        }
    }
}
