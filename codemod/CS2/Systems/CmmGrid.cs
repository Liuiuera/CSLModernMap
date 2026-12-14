using System;
using System.IO;
using ICSharpCode.SharpZipLib.Zip.Compression.Streams;

namespace CSLModernMap.Systems
{
    internal static class CmmGrid
    {
        internal static string Encode(float[] values)
        {
            var raw = new byte[values.Length * sizeof(float)];
            Buffer.BlockCopy(values, 0, raw, 0, raw.Length);
            using var output = new MemoryStream();
            using (var stream = new DeflaterOutputStream(output) { IsStreamOwner = false })
                stream.Write(raw, 0, raw.Length);
            return Convert.ToBase64String(output.GetBuffer(), 0, (int)output.Length);
        }
    }
}
