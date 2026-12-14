using System;
using System.IO;
using System.Linq;
using System.Text;
using ICSharpCode.SharpZipLib.Zip;

namespace CSLModernMap.Systems
{
    internal static class CmmWriter
    {
        private static void WriteArchive(Stream file, string[] text, byte[] satellitePng, Action<int> progress)
        {
            using var zip = new ZipOutputStream(file) { IsStreamOwner = false };
            zip.SetLevel(6);
            // Unity Mono may lack the default Windows code page.
            zip.PutNextEntry(new ZipEntry("city.json") { IsUnicodeText = true });
            WriteText(zip, text, progress);
            zip.CloseEntry();
            if (satellitePng != null)
            {
                zip.PutNextEntry(new ZipEntry("satellite.png")
                {
                    IsUnicodeText = true,
                    CompressionMethod = CompressionMethod.Stored,
                    Size = satellitePng.Length,
                    CompressedSize = satellitePng.Length,
                });
                zip.Write(satellitePng, 0, satellitePng.Length);
                zip.CloseEntry();
            }
            zip.Finish();
        }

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

        internal static void Write(string path, string[] text, Action<int> progress, byte[] satellitePng = null)
        {
            var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    progress?.Invoke(0);
                    WriteArchive(file, text, satellitePng, progress);
                }
                File.Move(temporary, path);
            }
            catch
            {
                // 清理失败时仍向玩家报告最初的写入错误。
                try { File.Delete(temporary); }
                catch (Exception error) when (error is IOException || error is UnauthorizedAccessException) { }
                throw;
            }
            progress?.Invoke(100);
        }
    }
}
