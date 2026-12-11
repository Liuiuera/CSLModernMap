using System;
using System.Collections.Generic;
using Unity.Entities;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private static bool IsGrowthReadError(Exception error)
        {
            return error is ArgumentException || error is IndexOutOfRangeException
                || error is InvalidOperationException && !(error is ObjectDisposedException);
        }

        private static Dictionary<int, int> ReadGrowthLayer(string layer, CmmIssueCollector issues,
            Func<Dictionary<int, int>> collect)
        {
            try
            {
                return collect();
            }
            catch (Exception error) when (IsGrowthReadError(error))
            {
                issues.Warn("GROWTH_LAYER_UNAVAILABLE", layer + " construction order omitted: " + error.Message);
                return new Dictionary<int, int>();
            }
        }

        private Dictionary<int, int> ReadNetworkGrowth(List<Entity> edges, CmmIssueCollector issues)
        {
            var growth = new Dictionary<int, int>();
            var ordered = new List<(uint Order, int Id)>();
            foreach (var edge in edges)
            {
                try
                {
                    if (EntityManager.HasComponent<Game.Common.Native>(edge))
                        growth.Add(edge.Index, 0);
                    else if (EntityManager.HasComponent<Game.Net.BuildOrder>(edge))
                    {
                        var order = EntityManager.GetComponentData<Game.Net.BuildOrder>(edge);
                        ordered.Add((Math.Min(order.m_Start, order.m_End), edge.Index));
                    }
                }
                catch (Exception error) when (IsGrowthReadError(error))
                {
                    issues.WarnGrouped("GROWTH_NETWORK_UNAVAILABLE", "Network construction order omitted",
                        "Network " + edge.Index + ": " + error.Message);
                }
            }

            // 游戏序号允许零。CMM 的正序号保留相等关系，零仅用于地图原有设施。
            ordered.Sort((a, b) => a.Order.CompareTo(b.Order));
            var rank = 0;
            for (var i = 0; i < ordered.Count; i++)
            {
                if (i == 0 || ordered[i].Order != ordered[i - 1].Order)
                    rank++;
                growth.Add(ordered[i].Id, rank);
            }
            return growth;
        }

        private Dictionary<int, int> ReadBuildingGrowth(Entity[] entities, HashSet<int> included,
            Dictionary<int, int> parents, Dictionary<int, List<int>> children,
            Dictionary<int, int> networkGrowth, HashSet<Entity> exportedNetworks, CmmIssueCollector issues)
        {
            var growth = new Dictionary<int, int>();
            var pending = new Stack<int>();
            foreach (var entity in entities)
            {
                if (!included.Contains(entity.Index) || parents.ContainsKey(entity.Index))
                    continue;

                var order = 0;
                try
                {
                    if (!EntityManager.HasComponent<Game.Common.Native>(entity))
                    {
                        if (!EntityManager.HasComponent<Game.Buildings.Building>(entity))
                            continue;
                        var road = EntityManager.GetComponentData<Game.Buildings.Building>(entity).m_RoadEdge;
                        if (!exportedNetworks.Contains(road) || !networkGrowth.TryGetValue(road.Index, out order)
                            || order == 0 || !EntityManager.HasComponent<Game.Net.Road>(road))
                            continue;
                    }
                }
                catch (Exception error) when (IsGrowthReadError(error))
                {
                    issues.WarnGrouped("GROWTH_BUILDING_UNAVAILABLE", "Building construction order omitted",
                        "Building " + entity.Index + ": " + error.Message);
                    continue;
                }
                growth.Add(entity.Index, order);
                pending.Push(entity.Index);
            }

            // 附属建筑随主建筑出现，否则缺少独立道路连接的扩建会把整组推迟到现状。
            while (pending.Count > 0)
            {
                var parent = pending.Pop();
                if (!children.TryGetValue(parent, out var parts))
                    continue;
                foreach (var child in parts)
                {
                    if (!parents.TryGetValue(child, out var owner) || owner != parent || growth.ContainsKey(child))
                    {
                        issues.WarnGrouped("GROWTH_LINK_UNAVAILABLE", "Inconsistent construction order link skipped",
                            "Building " + parent + ", child " + child);
                        continue;
                    }
                    growth.Add(child, growth[parent]);
                    pending.Push(child);
                }
            }
            return growth;
        }
    }
}
