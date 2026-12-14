using System.Collections.Generic;
using System.Linq;
using Newtonsoft.Json;

namespace CSLModernMap.Systems
{
    /// <summary>收集导出过程中的数据问题</summary>
    internal sealed class CmmIssueCollector
    {
        private sealed class Issue
        {
            internal string Code, Message;
            internal int Occurrences;
            internal readonly List<string> Examples = new List<string>();
            internal string Text => Occurrences == 0 ? Message
                : Message + " (" + Occurrences + " occurrences). Examples: " + string.Join("; ", Examples);
        }

        private readonly List<Issue> m_Issues = new List<Issue>();
        private readonly Dictionary<string, Issue> m_Groups = new Dictionary<string, Issue>();

        internal int Count => m_Issues.Count;

        internal string First => m_Issues.Count == 0 ? string.Empty : m_Issues[0].Text;

        internal void Warn(string code, string message) =>
            m_Issues.Add(new Issue { Code = code, Message = message });

        internal void WarnGrouped(string code, string reason, string example)
        {
            var key = code + "\n" + reason;
            if (!m_Groups.TryGetValue(key, out var issue))
            {
                issue = new Issue { Code = code, Message = reason };
                m_Groups.Add(key, issue);
                m_Issues.Add(issue);
            }
            issue.Occurrences++;
            if (issue.Examples.Count < 3) issue.Examples.Add(example);
        }

        internal string ToJson() => JsonConvert.SerializeObject(m_Issues.Select(issue => new
        {
            severity = "warn", code = issue.Code, message = issue.Text, refs = System.Array.Empty<object>()
        }));
    }
}
