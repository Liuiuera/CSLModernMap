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
using CSLModernMap;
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
    var traffic = JObject.Parse(JsonHelper.Serialize(snapshot));
    var light = traffic["lights"][0];
    Require((string)traffic["schemaVersion"] == "1.3" && (int)traffic["stats"]["lightNodes"] == 1 &&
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
    CheckFailure(path, report => CS1.Write(document, path, (n, _) => report(n)));
    var trees = new CmmTrees(2);
    var pine = trees.AddPlantType("Pine01Winter");
    trees.Add(-1.5f, 10, 100, pine, 3.25f, false);
    byte[] treeBytes = { 0, 0, 192, 191, 0, 0, 32, 65, 0, 0, 200, 66, 0, 0, 7, 0 };
    var progress = new List<int>();
    CS1.Write(document, path, (n, _) => progress.Add(n), layers, 2048, trees);
    CheckProgress(progress);
    using (var zip = ZipFile.OpenRead(path))
    {
        CheckEntry(zip, "city.json", Encoding.UTF8.GetBytes(document.ToString(Formatting.None)));
        CheckEntry(zip, "trees.bin", treeBytes);
        Require((string)document["trees"]["types"][0]["form"] == "conifer", "Missing tree manifest");
        foreach (var pair in layers) CheckEntry(zip, "satellite/" + pair.Key + ".png", pair.Value, true);
    }

    // Surrogate pairs cross both a writer buffer boundary and a section boundary.
    string[] parts = { "{\"city\":\"", new string('a', 65535) + "😀", "", data, "\uD83C", "\uDFD9\"",
                       ",\"trees\":", trees.Manifest().ToString(Formatting.None), "}" };
    path = Path.Combine(folder.FullName, "cs2.cmm");
    CheckFailure(path, report => CS2.Write(path, parts, report, trees: trees));
    File.Delete(path);
    progress.Clear();
    CS2.Write(path, parts, progress.Add, layers["land"], trees);
    CheckProgress(progress);
    using (var zip = ZipFile.OpenRead(path))
    {
        CheckEntry(zip, "city.json", Encoding.UTF8.GetBytes(string.Concat(parts)));
        CheckEntry(zip, "satellite.png", layers["land"], true);
        CheckEntry(zip, "trees.bin", treeBytes);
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
        var encoded = CmmGrid.Encode(grid, 1, count, new JArray(-2, 3), 1.25f);
        Require((int)encoded["cols"] == count && (int)encoded["rows"] == 1 &&
            (string)encoded["encoding"] == "base64+zlib+float32-row-major" &&
            (string)encoded["axis"] == "rows=north;columns=east" &&
            (float)encoded["cell"] == 1.25f && (int)encoded["origin"][0] == -2, "Grid metadata changed");
        using var compressed = new MemoryStream(Convert.FromBase64String((string)encoded["data"]));
        using var zlib = new ZLibStream(compressed, CompressionMode.Decompress);
        using var decoded = new MemoryStream();
        zlib.CopyTo(decoded);
        Require(decoded.ToArray().SequenceEqual(raw), "Grid failed zlib round trip");
    }
    Console.WriteLine("Both archive writers, failure cleanup and CS2 grid encoding passed.");
}
finally { folder.Delete(true); }
