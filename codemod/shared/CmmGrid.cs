using System;
using System.IO;
using Newtonsoft.Json.Linq;
using ICSharpCode.SharpZipLib.Zip.Compression.Streams;

namespace CSLModernMap
{
    internal static class CmmGrid
    {
        internal static JObject Encode(float[] values, int rows, int cols, JArray origin, JToken cell)
        {
            string encoded = null;
            if (values != null)
            {
                var raw = new byte[values.Length * sizeof(float)];
                Buffer.BlockCopy(values, 0, raw, 0, raw.Length);
                using (var output = new MemoryStream())
                {
                    using (var stream = new DeflaterOutputStream(output) { IsStreamOwner = false })
                        stream.Write(raw, 0, raw.Length);
                    encoded = Convert.ToBase64String(output.GetBuffer(), 0, (int)output.Length);
                }
            }
            return new JObject {
                { "rows", rows }, { "cols", cols }, { "origin", origin }, { "cell", cell },
                { "axis", "rows=north;columns=east" },
                { "encoding", encoded == null ? null : "base64+zlib+float32-row-major" }, { "data", encoded }
            };
        }
    }
}
