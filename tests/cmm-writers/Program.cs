// Run with dotnet run --project tests/cmm-writers. No Unity binaries required.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using CS1 = CSLModernMap.Exporter.CmmWriter;
using CS2 = CSLModernMap.Systems.CmmWriter;
using CSLModernMap.Systems;
using CSLModernMap.Traffic;

static void Require(bool valid, string message)
{
    if (!valid) throw new InvalidOperationException(message);
}

static void CheckProgress(List<int> values)
{
    Require(values[^1] == 100 && values.Count(v => v == 100) == 1, "Missing or premature completion");
    Require(values.SequenceEqual(values.OrderBy(v => v)), "Progress moved backwards");
}

static void CheckEntry(ZipArchive zip, string name, byte[] bytes, bool stored = false)
{
    var entry = zip.GetEntry(name) ?? throw new InvalidDataException(name);
    if (stored) Require(entry.CompressedLength == entry.Length, name + " was recompressed");
    using var actual = new MemoryStream();
    using var input = entry.Open();
    input.CopyTo(actual);
    Require(actual.ToArray().SequenceEqual(bytes), name + " differs");
}

static void CheckFailure(string path, Action<Action<int>> write)
{
    File.WriteAllText(path, "existing");
    var progress = new List<int>();
    try
    {
        write(percent =>
        {
            progress.Add(percent);
            if (percent > 0) throw new OperationCanceledException();
        });
        throw new InvalidOperationException("Writer swallowed failure");
    }
    catch (OperationCanceledException) { }
    Require(!progress.Contains(100) && File.ReadAllText(path) == "existing", "Failed write replaced target");
    Require(!Directory.EnumerateFiles(Path.GetDirectoryName(path), "*.tmp").Any(), "Temporary file leaked");
}

var folder = Directory.CreateTempSubdirectory();
try
{
    var data = new string('木', 100000) + "🏙️";
    var snapshot = new TrafficSnapshotExport();
    snapshot.lights.Add(new NodeLightExport { nodeId = 7, position = new Vec3(5, 4, 3), active = true });
    snapshot.stats.lightNodes = snapshot.lights.Count;
    var traffic = JsonHelper.ToObject(snapshot);
    var light = traffic["lights"][0];
    Require((string)traffic["schemaVersion"] == "2.0" && (int)traffic["stats"]["lightNodes"] == 1 &&
        (int)light["nodeId"] == 7 && (float)light["position"]["z"] == 3 && (bool)light["active"] &&
        !(bool)light["custom"], "CS1 traffic light node changed");
    Require(light["states"] == null && traffic["stats"]["lightStates"] == null,
        "CS1 traffic snapshot still includes directional light states");
    var document = new JObject {
        ["name"] = data, ["line"] = 1.25,
        ["traffic"] = traffic,
        ["extensions"] = new JObject { ["map_tile_grid"] = new JObject {
            ["origin"] = new JArray(-2, -2), ["columns"] = 2, ["rows"] = 2, ["tile_size_m"] = 2
        } }
    };
    var layers = new Dictionary<string, byte[]> { ["land"] = new byte[1024], ["water"] = new byte[2048] };
    var path = Path.Combine(folder.FullName, "cs1.cmm");
    CheckFailure(path, report => CS1.Write(document, path, true, (n, _) => report(n)));
    var progress = new List<int>();
    CS1.Write(document, path, true, (n, _) => progress.Add(n), layers, 2048);
    CheckProgress(progress);
    using (var zip = ZipFile.OpenRead(path))
    {
        CheckEntry(zip, "city.json", Encoding.UTF8.GetBytes(document.ToString(Formatting.None)));
        foreach (var pair in layers) CheckEntry(zip, "satellite/" + pair.Key + ".png", pair.Value, true);
    }

    foreach (var gzip in new[] { false, true })
    {
        var jsonPath = Path.Combine(folder.FullName, gzip ? "plain.json.gz" : "plain.json");
        progress.Clear();
        CS1.Write(document, jsonPath, gzip, (n, _) => progress.Add(n));
        CheckProgress(progress);
        using var file = File.OpenRead(jsonPath);
        using Stream decoded = gzip ? new GZipStream(file, CompressionMode.Decompress) : file;
        using var reader = new StreamReader(decoded);
        Require(reader.ReadToEnd() == document.ToString(Formatting.None), "Legacy CS1 JSON changed");
    }

    // Surrogate pairs cross both a writer buffer boundary and a section boundary.
    string[] parts = { "{\"city\":\"", new string('a', 65535) + "😀", "", data, "\uD83C", "\uDFD9\"}" };
    path = Path.Combine(folder.FullName, "cs2.cmm");
    CheckFailure(path, report => CS2.Write(path, parts, report));
    File.Delete(path);
    progress.Clear();
    CS2.Write(path, parts, progress.Add, layers["land"]);
    CheckProgress(progress);
    using (var zip = ZipFile.OpenRead(path))
    {
        CheckEntry(zip, "city.json", Encoding.UTF8.GetBytes(string.Concat(parts)));
        CheckEntry(zip, "satellite.png", layers["land"], true);
    }
    var before = File.ReadAllBytes(path);
    try
    {
        CS2.Write(path, parts, null);
        throw new InvalidOperationException("CS2 unexpectedly replaced an existing file");
    }
    catch (IOException) { }
    Require(before.SequenceEqual(File.ReadAllBytes(path)), "Collision changed the CS2 archive");
    Require(!Directory.EnumerateFiles(folder.FullName, "*.tmp").Any(), "Temporary file leaked");

    foreach (int count in new[] { 1, 1388, 1389, 1024 * 1024 })
    {
        var grid = new float[count];
        var raw = new byte[count * sizeof(float)];
        new Random(count).NextBytes(raw);
        Buffer.BlockCopy(raw, 0, grid, 0, raw.Length);
        using var compressed = new MemoryStream(Convert.FromBase64String(CmmGrid.Encode(grid)));
        using var zlib = new ZLibStream(compressed, CompressionMode.Decompress);
        using var decoded = new MemoryStream();
        zlib.CopyTo(decoded);
        Require(decoded.ToArray().SequenceEqual(raw), "Grid failed zlib round trip");
    }
    Console.WriteLine("Both archive writers, failure cleanup and CS2 grid encoding passed.");
}
finally { folder.Delete(true); }
