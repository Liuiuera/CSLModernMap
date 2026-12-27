using System;
using System.IO;
using System.Linq;
using System.Text;
using ICSharpCode.SharpZipLib.Zip;

namespace CSLModernMap.Systems
{
    internal static class CmmWriter
    {
        private const string AnMember = "an-road-names.json";

        private static void WriteText(Stream stream, string[] text, Action<int> progress, CmmTrees trees, bool hasAnNames)
        {
            using var writer = new StreamWriter(stream, new UTF8Encoding(false), 1024, leaveOpen: true);
            var total = text.Sum(part => (long)part.Length);
            long written = 0;
            for (int i = 0; i < text.Length; i++)
            {
                var part = text[i];
                // CaptureCmmExport ends with a short closing fragment. Keep the
                // header first and stream the large city sections unchanged.
                if ((trees != null || hasAnNames) && i == text.Length - 1)
                {
                    if (!part.EndsWith("}", StringComparison.Ordinal))
                        throw new InvalidDataException("Missing city.json closing brace.");
                    writer.Write(part.Substring(0, part.Length - 1));
                    if (trees != null)
                    {
                        writer.Write(",\"trees\":");
                        writer.Write(trees.Manifest().ToString(Newtonsoft.Json.Formatting.None));
                    }
                    if (hasAnNames) writer.Write(",\"an_road_names\":\"" + AnMember + "\"");
                    writer.Write('}');
                }
                else writer.Write(part);
                written += part.Length;
                progress?.Invoke((int)(99 * written / total));
            }
        }

        internal static void Write(string path, string[] text, Action<int> progress, byte[] satellitePng = null,
            CmmTrees trees = null, string anRoadNames = null)
        {
            if (anRoadNames != null && Encoding.UTF8.GetByteCount(anRoadNames) > (32 << 20))
                throw new InvalidDataException(AnMember + " exceeds 32 MiB.");
            CmmArchive.Write(path, replace: false, zip =>
            {
                progress?.Invoke(0);
                zip.PutNextEntry(new ZipEntry("city.json") { IsUnicodeText = true });
                WriteText(zip, text, progress, trees, anRoadNames != null);
                zip.CloseEntry();
                trees?.Write(zip);
                if (anRoadNames != null)
                {
                    zip.PutNextEntry(new ZipEntry(AnMember) { IsUnicodeText = true });
                    using (var writer = new StreamWriter(zip, new UTF8Encoding(false), 1024, leaveOpen: true))
                        writer.Write(anRoadNames);
                    zip.CloseEntry();
                }
                if (satellitePng != null)
                    CmmArchive.WritePng(zip, "satellite.png", satellitePng);
            });
            progress?.Invoke(100);
        }
    }
}
