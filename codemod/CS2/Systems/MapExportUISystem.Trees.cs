using System;
using System.IO;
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

        private TreeCapture.Prefab ReadTreePrefab(Entity entity)
        {
            var asset = GetPrefabName(entity);
            if (string.IsNullOrWhiteSpace(asset)) return null;
            var prefab = new TreeCapture.Prefab { Asset = asset };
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
                var capture = new TreeCapture(m_TreeQuery.CalculateEntityCount(), ReadTreePrefab);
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
                        capture.Add(references[i].m_Prefab, positions[i].m_Position,
                            states.Length == 0 ? (Tree?)null : states[i]);
                }
                return capture.Finish(issues);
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
