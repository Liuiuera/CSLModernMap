using System;
using System.Globalization;
using System.IO;

namespace CSLModernMap.Systems
{
    /// <summary>管理导出文件路径</summary>
    internal static class ExportPaths
    {
        internal static string DefaultDirectory
        {
            get
            {
                var documents = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments,
                    Environment.SpecialFolderOption.DoNotVerify);
                return string.IsNullOrEmpty(documents) ? string.Empty : Path.Combine(documents, "CSLModernMap", "CS2");
            }
        }

        internal static string ExportDirectory => Mod.Settings.ExportDirectory;

        private static string SelectedDirectory()
        {
            var directory = ExportDirectory;
            var root = Path.GetPathRoot(directory);
            if (string.IsNullOrEmpty(root) || (Path.DirectorySeparatorChar == '\\'
                && (root.Length == 1 || root.EndsWith(":", StringComparison.Ordinal))))
                throw new ArgumentException("Expected an absolute export directory: " + directory);
            return directory;
        }

        internal static void RegisterExportDirectory()
        {
            try
            {
                GameExportDirectories.Register(GameExportDirectories.RegistryDirectory, ExportGame.CS2, SelectedDirectory());
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException ||
                error is ArgumentException || error is NotSupportedException)
            {
                Mod.log.Warn("[export] Could not register the export directory: " + error.Message);
            }
        }

        internal static string EnsureExportDirectory() => Directory.CreateDirectory(SelectedDirectory()).FullName;

        internal static string BuildFileName(string cityName, DateTime localTime)
        {
            var chars = cityName.Trim().ToCharArray();
            for (var i = 0; i < chars.Length; i++)
            {
                if (char.IsControl(chars[i]) || "<>:\"/\\|?*".IndexOf(chars[i]) >= 0)
                {
                    chars[i] = '_';
                }
            }

            var safeName = new string(chars).TrimEnd('.');
            if (safeName.Length == 0) safeName = "City";
            return safeName + "-" + localTime.ToString("yyyyMMdd-HHmmss-fff", CultureInfo.InvariantCulture) + ".cmm";
        }

        internal static (string FileName, DateTime LocalTime)? FindNewestExport()
        {
            try
            {
                FileInfo newest = null;
                foreach (var file in GameExportDirectories.EnumerateMaps(SelectedDirectory()))
                    if (newest == null || file.LastWriteTimeUtc > newest.LastWriteTimeUtc)
                        newest = file;

                return newest == null ? null : (newest.Name, newest.LastWriteTime);
            }
            catch (DirectoryNotFoundException) { return null; }
            catch (Exception error)
            {
                Mod.log.Warn("[export] 无法读取导出目录: " + error.Message);
                return null;
            }
        }
    }
}
