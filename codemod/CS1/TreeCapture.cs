using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using ColossalFramework;
using ColossalFramework.Math;
using UnityEngine;

namespace CSLModernMap.Exporter
{
    internal static class TreeCapture
    {
        private sealed class Prefab
        {
            internal string Asset;
            internal float Height, MinScale, MaxScale;
            internal ushort TypeId;

            internal float? HeightAt(uint index)
            {
                // Match TreeInstance.RenderInstance's per-slot scale.
                var random = new Randomizer(index);
                float scale = MinScale + random.Int32(10000u) * (MaxScale - MinScale) * 0.0001f;
                float meters = Height * scale;
                return meters > 0 && !float.IsInfinity(meters) ? meters : (float?)null;
            }
        }

        private static Prefab ReadPrefab(TreeInstance tree)
        {
            TreeInfo info = tree.Info;
            if (info == null) return null;
            string asset = info.name;
            if (string.IsNullOrEmpty(asset) || asset.Trim().Length == 0) return null;
            return new Prefab {
                Asset = asset,
                Height = info.m_generatedInfo == null ? 0 : info.m_generatedInfo.m_size.y,
                MinScale = info.m_minScale, MaxScale = info.m_maxScale
            };
        }

        internal static IEnumerator Capture(MapSnapshot snapshot, ExportProgress progress)
        {
            var buffer = Singleton<TreeManager>.instance.m_trees.m_buffer;
            var slice = Stopwatch.StartNew();
            var trees = new CmmTrees(buffer.Length);
            var prefabs = new Dictionary<ushort, Prefab>();
            int missing = 0;
            for (int i = 1; i < buffer.Length; ++i)
            {
                if ((i & 511) == 0 && slice.ElapsedMilliseconds >= 8)
                {
                    ExportStages.Report(progress, 34 + 4 * i / buffer.Length, "EXPORT_PROGRESS_TREES");
                    yield return null;
                    slice.Reset();
                    slice.Start();
                }
                TreeInstance tree = buffer[i];
                const TreeInstance.Flags mask = TreeInstance.Flags.Created | TreeInstance.Flags.Deleted | TreeInstance.Flags.Hidden;
                if (((TreeInstance.Flags)tree.m_flags & mask) != TreeInstance.Flags.Created || tree.GrowState == 0)
                    continue;

                Prefab prefab;
                if (!prefabs.TryGetValue(tree.m_infoIndex, out prefab))
                {
                    prefab = ReadPrefab(tree);
                    if (prefab != null)
                        prefab.TypeId = trees.AddPlantType(prefab.Asset);
                    prefabs.Add(tree.m_infoIndex, prefab);
                }
                if (prefab == null) { ++missing; continue; }
                Vector3 point = tree.Position;
                trees.Add(point.x, point.z, point.y, prefab.TypeId, prefab.HeightAt((uint)i), false);
            }
            if (missing > 0)
                snapshot.Problems.Add("Trees omitted: " + missing + " instances missing a named tree prefab.");
            snapshot.Trees = trees;
        }
    }
}
