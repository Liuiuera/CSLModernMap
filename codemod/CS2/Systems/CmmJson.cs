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

        internal static void AppendString(StringBuilder json, string value) =>
            json.Append(JsonConvert.ToString(value ?? ""));

        internal static void AppendProperty(StringBuilder json, string name, string value)
        {
            json.Append(", \"").Append(name).Append("\": ");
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
    }
}
