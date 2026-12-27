using System;
using System.Collections.Generic;
using Game.Objects;
using Game.Prefabs;
using Game.Rendering;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    internal sealed class TreeCapture
    {
        internal sealed class Prefab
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

        private readonly CmmTrees trees;
        private readonly Func<Entity, Prefab> readPrefab;
        private readonly Dictionary<Entity, Prefab> prefabs = new();
        private int missing;

        internal TreeCapture(int capacity, Func<Entity, Prefab> readPrefab)
        {
            trees = new CmmTrees(capacity);
            this.readPrefab = readPrefab;
        }

        internal void Add(Entity entity, float3 position, Tree? tree)
        {
            // State zero is a live sapling. Collected is independent of the visible stage.
            var state = tree.GetValueOrDefault().m_State;
            if ((state & TreeState.Stump) != 0) return;
            if (!prefabs.TryGetValue(entity, out var prefab))
            {
                prefab = readPrefab(entity);
                if (prefab != null)
                    prefab.TypeId = trees.AddPlantType(prefab.Asset,
                        tree.HasValue ? VegetationKind.Tree : VegetationKind.Unknown);
                prefabs.Add(entity, prefab);
            }
            if (prefab == null) { ++missing; return; }
            trees.Add(position.x, position.z, position.y, prefab.TypeId, prefab.HeightAt(tree),
                TreeOwner.Independent, (state & TreeState.Dead) != 0);
        }

        internal CmmTrees Finish(CmmIssueCollector issues)
        {
            if (missing != 0)
                issues.Warn("CS2_TREE_PREFAB_MISSING", $"Vegetation omitted: {missing} instances missing a named prefab.");
            return trees;
        }
    }
}
