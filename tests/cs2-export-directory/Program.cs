using CSLModernMap.Systems;
using CSLModernMapWinUI;

namespace CSLModernMap;

internal static class Program
{
    private static void Main()
    {
        var documents = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments,
            Environment.SpecialFolderOption.DoNotVerify);
        var expected = string.IsNullOrEmpty(documents) ? string.Empty : Path.Combine(documents, "CSLModernMap", "CS2");
        Check(ExportPaths.DefaultDirectory == expected, "Unexpected default export folder");

        var root = Directory.CreateTempSubdirectory("cmm-export-folder-");
        try
        {
            CheckRecentExports(root.FullName);
            var first = Path.Combine(root.FullName, "自选 地图");
            Mod.Settings.ExportDirectory = first;
            Check(ExportPaths.EnsureExportDirectory() == first, "Selected folder was not used directly");
            var previousMap = Path.Combine(first, "城市.cmm.gz");
            File.WriteAllText(previousMap, string.Empty);
            Check(ExportPaths.FindNewestExport()?.FileName == "城市.cmm.gz", "Previous map was not found");

            Mod.Settings.ExportDirectory = Path.Combine(root.FullName, "next");
            Check(ExportPaths.FindNewestExport() == null, "New folder still lists the previous map");
            File.WriteAllText(Path.Combine(ExportPaths.EnsureExportDirectory(), "next.cmm"), string.Empty);
            Check(ExportPaths.FindNewestExport()?.FileName == "next.cmm" && File.Exists(previousMap),
                "Switching folders did not preserve maps in both locations");

            Mod.Settings.ExportDirectory = previousMap;
            try
            {
                ExportPaths.EnsureExportDirectory();
                throw new InvalidOperationException("Accepted a file as the export folder");
            }
            catch (IOException) { }

            Mod.Settings.ExportDirectory = "relative";
            try
            {
                ExportPaths.EnsureExportDirectory();
                throw new InvalidOperationException("Accepted a relative export folder");
            }
            catch (ArgumentException) { }
        }
        finally { root.Delete(true); }
    }

    private static void CheckRecentExports(string root)
    {
        var maps = Directory.CreateDirectory(Path.Combine(root, "maps")).FullName;
        GameExportDirectories.Register(root, ExportGame.CS2, maps);
        var valid = Path.Combine(maps, "city.cmm");
        var invalid = Path.Combine(maps, "invalid.cmm");
        File.WriteAllText(invalid, """{"schema_version":"cmm1.2","metadata":{"origin":null}}""");
        var padding = new string('x', 20_000);
        var origin = new { game = "cs2" };
        foreach (var metadata in new object[] { new { origin, padding }, new { padding, origin } })
        {
            var map = new { schema_version = "cmm1.2", metadata };
            File.WriteAllText(valid, System.Text.Json.JsonSerializer.Serialize(map));
            File.SetLastWriteTimeUtc(valid, DateTime.UtcNow.AddMinutes(-1));
            var logs = new List<string>();
            var recent = RecentCmmExport.FindLatest(root, logs.Add);
            Check(logs.Count == 1 && recent?.MapFile.FullName == valid && recent.Version == "CMM 1.2",
                "Invalid export hid a valid map with large metadata");
        }
        File.Delete(valid);
        using (var archive = System.IO.Compression.ZipFile.Open(valid, System.IO.Compression.ZipArchiveMode.Create))
        using (var city = archive.CreateEntry("city.json").Open())
            System.Text.Json.JsonSerializer.Serialize(city,
                new { schema_version = "cmm1.2", metadata = new { origin = new { game = "cs1" } } });
        Check(RecentCmmExport.FindLatest(root, _ => { })?.Version == "CMM 1.2",
            "Missing CS1 CMM 1.2 archive in recent exports");
        File.Delete(valid);
        Check(RecentCmmExport.FindLatest(root, _ => { }) == null, "Selected an invalid export");
    }

    private static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }
}

internal static class Mod
{
    internal static class Settings
    {
        internal static string ExportDirectory { get; set; }
    }

    internal static readonly TestLog log = new();

    internal sealed class TestLog
    {
        internal void Warn(string message) => throw new InvalidOperationException(message);
    }
}
