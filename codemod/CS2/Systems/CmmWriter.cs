using System;
using System.IO;
using System.Linq;
using System.Text;
using ICSharpCode.SharpZipLib.Zip;

namespace CSLModernMap.Systems
{
    internal static class CmmWriter
    {
        private static void WriteText(Stream stream, string[] text, Action<int> progress)
        {
            using var writer = new StreamWriter(stream, new UTF8Encoding(false), 1024, leaveOpen: true);
            var total = text.Sum(part => (long)part.Length);
            long written = 0;
            foreach (var part in text)
            {
                writer.Write(part);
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
                WriteText(zip, text, progress);
                zip.CloseEntry();
                trees?.Write(zip);
                if (satellitePng != null)
                    CmmArchive.WritePng(zip, "satellite.png", satellitePng);
            });
            progress?.Invoke(100);
        }
    }
}
