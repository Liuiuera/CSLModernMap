using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Newtonsoft.Json;

namespace CSLModernMap.Systems
{
    /// <summary>生成地图数据的序列化内容</summary>
    internal static class CmmJson
    {
        internal static string FormatFloat(float value)
        {
            if (float.IsNaN(value) || float.IsInfinity(value))
            {
                throw new ArgumentOutOfRangeException(nameof(value), value,
                    "Exported numeric values must be finite.");
            }
            return value.ToString("0.###", CultureInfo.InvariantCulture);
        }

        internal static void AppendString(StringBuilder json, string value)
        {
            value ??= string.Empty;
            json.Append('"');
            int start = 0;
            for (int i = 0; i < value.Length; i++)
            {
                char c = value[i];
                if (c >= ' ' && c != '"' && c != '\\') continue;
                json.Append(value, start, i - start);
                json.Append(c switch
                {
                    '"' => "\\\"",
                    '\\' => "\\\\",
                    '\b' => "\\b",
                    '\f' => "\\f",
                    '\n' => "\\n",
                    '\r' => "\\r",
                    '\t' => "\\t",
                    _ => "\\u" + ((int)c).ToString("x4", CultureInfo.InvariantCulture)
                });
                start = i + 1;
            }
            json.Append(value, start, value.Length - start).Append('"');
        }

        internal static void AppendProperty(
            StringBuilder json,
            string name,
            string value)
        {
            json.Append(", ");
            AppendString(json, name);
            json.Append(": ");
            AppendString(json, value);
        }
        internal static void AppendGrowth(StringBuilder json, Dictionary<int, int> growth, int id)
        {
            var known = growth.TryGetValue(id, out var order);
            json.Append(", \"build_index\": ");
            AppendOptionalInt(json, known && order > 0, order);
            if (known && order == 0)
                json.Append(", \"growth_initial\": true");
        }

        internal static void AppendOptionalInt(
            StringBuilder json,
            bool hasValue,
            int value)
        {
            json.Append(
                hasValue
                    ? value.ToString(CultureInfo.InvariantCulture)
                    : "null");
        }

        internal static string BuildCounters(
            Dictionary<string, int> counts)
        {
            if (counts.Count == 0)
            {
                return "{}";
            }
            var sorted = new SortedDictionary<string, int>(
                counts,
                StringComparer.Ordinal);

            return JsonConvert.SerializeObject(sorted, Formatting.None);
        }
    }
}
