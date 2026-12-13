using System;
using System.IO;
using System.IO.Compression;

namespace CSLModernMap.Systems
{
    internal static class CmmGrid
    {
        // net48 has raw DeflateStream. Keep the zlib header and Adler-32 trailer
        // while feeding the encoder directly from bounded float-array slices.
        internal static string Encode(float[] values)
        {
            var length = Buffer.ByteLength(values);
            using var output = new MemoryStream(Math.Min(length / 3, 1024 * 1024));
            output.WriteByte(0x78);
            output.WriteByte(0x9C);

            uint a = 1, b = 0;
            using (var deflate = new DeflateStream(output, CompressionMode.Compress, true))
            {
                // 5552 bytes is the largest safe block before reducing both uint sums.
                var buffer = new byte[5552];
                for (var offset = 0; offset < length;)
                {
                    var count = Math.Min(buffer.Length, length - offset);
                    Buffer.BlockCopy(values, offset, buffer, 0, count);
                    deflate.Write(buffer, 0, count);
                    for (var i = 0; i < count; i++)
                    {
                        a += buffer[i];
                        b += a;
                    }
                    a %= 65521;
                    b %= 65521;
                    offset += count;
                }
            }

            output.WriteByte((byte)(b >> 8));
            output.WriteByte((byte)b);
            output.WriteByte((byte)(a >> 8));
            output.WriteByte((byte)a);
            return Convert.ToBase64String(output.GetBuffer(), 0, checked((int)output.Length));
        }
    }
}
