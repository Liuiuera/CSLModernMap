using System;
using System.IO;
using ICSharpCode.SharpZipLib.Zip;

namespace CSLModernMap
{
    internal static class CmmArchive
    {
        // Publish only a finished archive. CS1 can replace an export, CS2 owns a new name.
        internal static void Write(string path, bool replace, Action<ZipOutputStream> writeEntries)
        {
            string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                using (var zip = new ZipOutputStream(file))
                {
                    zip.SetLevel(6);
                    writeEntries(zip);
                    zip.Finish();
                }
                if (replace && File.Exists(path)) File.Replace(temporary, path, null);
                else File.Move(temporary, path);
            }
            catch
            {
                // Preserve the original failure even if cleanup fails.
                try { File.Delete(temporary); }
                catch (Exception error) when (error is IOException || error is UnauthorizedAccessException) { }
                throw;
            }
        }

        internal static void WritePng(ZipOutputStream zip, string name, byte[] bytes)
        {
            // Unity Mono may lack CP437. Store the PNG as-is and let the seekable file supply the CRC.
            zip.PutNextEntry(new ZipEntry(name) {
                IsUnicodeText = true, CompressionMethod = CompressionMethod.Stored,
                Size = bytes.Length, CompressedSize = bytes.Length
            });
            zip.Write(bytes, 0, bytes.Length);
            zip.CloseEntry();
        }
    }
}
