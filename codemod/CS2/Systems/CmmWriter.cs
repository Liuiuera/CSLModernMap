using System;
using System.IO;
using System.Linq;
using System.Text;
using ICSharpCode.SharpZipLib.Zip;

namespace CSLModernMap.Systems
{
    internal static class CmmWriter
    {
        private static void WriteText(Stream stream, string[] text, Action<int> progress, CmmTrees trees)
        {
            using var writer = new StreamWriter(stream, new UTF8Encoding(false), 1024, leaveOpen: true);
            var total = text.Sum(part => (long)part.Length);
            long written = 0;
            for (int i = 0; i < text.Length; i++)
            {
                var part = text[i];
                // CaptureCmmExport ends with a short closing fragment. Keep the
                // header first and stream the large city sections unchanged.
                if (trees != null && i == text.Length - 1)
                {
                    if (!part.EndsWith("}", StringComparison.Ordinal))
                        throw new InvalidDataException("Missing city.json closing brace.");
                    writer.Write(part.Substring(0, part.Length - 1));
                    writer.Write(",\"trees\":");
                    writer.Write(trees.Manifest().ToString(Newtonsoft.Json.Formatting.None));
                    writer.Write('}');
                }
                else writer.Write(part);
                written += part.Length;
                progress?.Invoke((int)(99 * written / total));
            }
        }

        internal static void Write(string path, string[] text, Action<int> progress, byte[] satellitePng = null,
            CmmTrees trees = null)
        {
            CmmArchive.Write(path, replace: false, zip =>
            {
                progress?.Invoke(0);
                zip.PutNextEntry(new ZipEntry("city.json") { IsUnicodeText = true });
                WriteText(zip, text, progress, trees);
                zip.CloseEntry();
                trees?.Write(zip);
                if (satellitePng != null)
                    CmmArchive.WritePng(zip, "satellite.png", satellitePng);
            });
            progress?.Invoke(100);
        }
    }
}
