using System;
using System.Collections.Generic;
using System.IO;
using Game.Rendering;
using Unity.Mathematics;
using Game.Objects;
using Game.Prefabs;
using Unity.Collections;
using Unity.Entities;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private EntityQuery CreateTreeQuery() => GetEntityQuery(new EntityQueryDesc
        {
            All = new[] { ComponentType.ReadOnly<Transform>(), ComponentType.ReadOnly<PrefabRef>() },
            // A tree normally also has Plant. One query visits each entity once.
            Any = new[] { ComponentType.ReadOnly<Tree>(), ComponentType.ReadOnly<Plant>() },
            None = new[]
            {
                ComponentType.ReadOnly<Game.Tools.Temp>(),
                ComponentType.ReadOnly<Game.Tools.Hidden>(),
                ComponentType.ReadOnly<Game.Common.Deleted>(),
                ComponentType.ReadOnly<Game.Common.Destroyed>(),
                ComponentType.ReadOnly<Game.Common.Overridden>(),
                ComponentType.ReadOnly<Game.Common.Owner>(),
                ComponentType.ReadOnly<Attached>()
            }
        });

        private sealed class TreePrefab
        {
            internal string Asset;
            internal float Height;
            internal GrowthScaleData? Growth;
            internal ushort TypeId;

            internal float? HeightAt(Tree? tree)
            {
                float meters = Height;
                if (tree.HasValue && Growth.HasValue)
                {
                    var sizes = Growth.Value;
                    var stage = BatchDataHelpers.CalculateTreeSubMeshData(tree.Value, sizes, out var scale);
                    float height = stage switch
                    {
                        SubMeshFlags.RequireChild => sizes.m_ChildSize.y,
                        SubMeshFlags.RequireTeen => sizes.m_TeenSize.y,
                        SubMeshFlags.RequireAdult => sizes.m_AdultSize.y,
                        SubMeshFlags.RequireElderly => sizes.m_ElderlySize.y,
                        SubMeshFlags.RequireDead => sizes.m_DeadSize.y,
                        _ => 0
                    };
                    meters = height * scale.y;
                }
                return meters > 0 && math.isfinite(meters) ? meters : (float?)null;
            }
        }

        private TreePrefab ReadTreePrefab(Entity entity)
        {
            var asset = GetPrefabName(entity);
            if (string.IsNullOrWhiteSpace(asset)) return null;
            var prefab = new TreePrefab { Asset = asset };
            if (EntityManager.HasComponent<GrowthScaleData>(entity))
                prefab.Growth = EntityManager.GetComponentData<GrowthScaleData>(entity);
            if (EntityManager.HasComponent<ObjectGeometryData>(entity))
                prefab.Height = EntityManager.GetComponentData<ObjectGeometryData>(entity).m_Size.y;
            return prefab;
        }

        private CmmTrees CaptureTrees(CmmIssueCollector issues)
        {
            try
            {
                var result = new CmmTrees(m_TreeQuery.CalculateEntityCount());
                var cache = new Dictionary<Entity, TreePrefab>();
                int missing = 0;
                var transforms = EntityManager.GetComponentTypeHandle<Transform>(true);
                var prefabs = EntityManager.GetComponentTypeHandle<PrefabRef>(true);
                var trees = EntityManager.GetComponentTypeHandle<Tree>(true);
                using var chunks = m_TreeQuery.ToArchetypeChunkArray(Allocator.Temp);
                foreach (var chunk in chunks)
                {
                    var positions = chunk.GetNativeArray(ref transforms);
                    var references = chunk.GetNativeArray(ref prefabs);
                    var states = chunk.GetNativeArray(ref trees);
                    for (int i = 0; i < chunk.Count; ++i)
                    {
                        var tree = states.Length == 0 ? (Tree?)null : states[i];
                        // 生长阶段为零的幼树仍然可见。
                        var state = tree.GetValueOrDefault().m_State;
                        if ((state & TreeState.Stump) != 0) continue;
                        var entity = references[i].m_Prefab;
                        if (!cache.TryGetValue(entity, out var prefab))
                        {
                            prefab = ReadTreePrefab(entity);
                            if (prefab != null)
                                prefab.TypeId = result.AddPlantType(prefab.Asset,
                                    tree.HasValue ? VegetationKind.Tree : VegetationKind.Unknown);
                            cache.Add(entity, prefab);
                        }
                        if (prefab == null) { ++missing; continue; }
                        var point = positions[i].m_Position;
                        result.Add(point.x, point.z, point.y, prefab.TypeId, prefab.HeightAt(tree),
                            (state & TreeState.Dead) != 0);
                    }
                }
                if (missing != 0)
                    issues.Warn("CS2_TREE_PREFAB_MISSING", $"Vegetation omitted: {missing} instances missing a named prefab.");
                return result;
            }
            catch (Exception error) when (error is ArgumentException || error is InvalidOperationException ||
                                          error is IndexOutOfRangeException || error is InvalidDataException || error is OverflowException)
            {
                issues.Warn("CS2_TREES_UNAVAILABLE", "Independent vegetation omitted: " + error.Message);
                return null;
            }
        }
    }
}
