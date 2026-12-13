using System.Globalization;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace CSLModernMap.Traffic
{
    internal static class JsonHelper
    {
        // Keep zero, false and null fields in the traffic snapshot contract.
        private static readonly JsonSerializerSettings Settings = new JsonSerializerSettings
        {
            Formatting = Formatting.None,
            NullValueHandling = NullValueHandling.Include,
            DefaultValueHandling = DefaultValueHandling.Include,
            Culture = CultureInfo.InvariantCulture
        };

        public static JObject ToObject(TrafficSnapshotExport snapshot)
        {
            return JObject.FromObject(snapshot, JsonSerializer.Create(Settings));
        }
    }
}
