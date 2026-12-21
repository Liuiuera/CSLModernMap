using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json;
using Unity.Entities;

namespace CSLModernMap.Systems
{
    // A&N 可将同一条原版道路拆为多个命名组，也可跨原版道路合组。
    internal sealed class AnRoadNames
    {
        private delegate bool Lookup(EntityManager manager, Entity edge, out Entity owner);
        private readonly Lookup m_Lookup;
        private readonly CmmIssueCollector m_Issues;
        private readonly Dictionary<Entity, Group> m_Groups = new();

        private sealed class Group
        {
            public string name;
            public string source;
            public readonly List<int> segments = new();
        }

        private AnRoadNames(Lookup lookup, CmmIssueCollector issues)
        {
            m_Lookup = lookup;
            m_Issues = issues;
        }

        // 每次导出只绑定一次，未安装 A&N 时不加载任何额外程序集。
        internal static AnRoadNames Find(IEnumerable<Assembly> assemblies, CmmIssueCollector issues)
        {
            foreach (var assembly in assemblies)
            {
                if (assembly.IsDynamic) continue;
                var type = assembly.GetType("BelzontAdr.AdrRoadAddressNumbering");
                if (type == null) continue;
                var lookup = (Lookup)Delegate.CreateDelegate(typeof(Lookup), type,
                    "TryGetAdrAggregate", ignoreCase: false, throwOnBindFailure: false);
                if (lookup != null) return new AnRoadNames(lookup, issues);
                issues.Warn("AN_API_UNAVAILABLE", "Addresses & Names 道路分组接口不兼容，未导出路名附件。");
            }
            return null;
        }

        internal void Add(EntityManager manager, Entity edge, Func<Entity, (string Name, bool Custom)> read)
        {
            try
            {
                if (!m_Lookup(manager, edge, out var owner)) return;
                if (!m_Groups.TryGetValue(owner, out var group))
                {
                    var (label, custom) = read(owner);
                    if (string.IsNullOrWhiteSpace(label))
                    {
                        m_Issues.WarnGrouped("AN_NAME_MISSING", "Addresses & Names 道路缺少名称", owner.Index.ToString());
                        m_Groups.Add(owner, null);
                        return;
                    }
                    group = new Group { name = PlainLabel(label), source = custom ? "custom" : "game" };
                    m_Groups.Add(owner, group);
                }
                group?.segments.Add(edge.Index);
            }
            catch (Exception error)
            {
                m_Issues.WarnGrouped("AN_NAME_FAILED", "Addresses & Names 道路名称读取失败",
                    edge.Index + ": " + error.Message);
            }
        }

        // A&N 高速标签的第一行是带颜色的编号及方向，第二行是道路名称。
        private static string PlainLabel(string label)
        {
            const string start = "<color=\"yellow\">";
            const string end = "</color>\n";
            if (!label.StartsWith(start, StringComparison.Ordinal)) return label;
            var split = label.IndexOf(end, start.Length, StringComparison.Ordinal);
            return split < 0 ? label : (label.Substring(start.Length, split - start.Length)
                + " " + label.Substring(split + end.Length)).Trim();
        }

        internal string Finish(Dictionary<Entity, (string Custom, string Game)> roadNames)
        {
            var roads = new List<Group>();
            foreach (var entry in m_Groups)
            {
                var group = entry.Value;
                if (group == null) continue;
                roads.Add(group);
                // BuildingUtils.GetAddress 在 A&N 道路上返回其命名组。
                roadNames[entry.Key] = group.source == "custom" ? (group.name, "") : ("", group.name);
            }
            return roads.Count == 0 ? null : JsonConvert.SerializeObject(new { version = 1, roads });
        }
    }
}
