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

static void CheckTrees(string dir)
{
    var trees = new CmmTrees(5);
    var pine = trees.AddType("松", VegetationKind.Tree, TreeForm.Conifer, "#517a40");
    var bush = trees.AddType("Bush", VegetationKind.Shrub, TreeForm.Unknown);
    trees.Add(-1.5f, 10, 100, pine, 3.25f, TreeOwner.Road, false);
    trees.Add(2, -20, 200, bush, null, TreeOwner.Building, true);
    trees.Add(3, 30, -5, pine, 128, TreeOwner.Unknown, false);
    var expected = new MemoryStream();
    using (var writer = new BinaryWriter(expected, Encoding.UTF8, true))
    {
        foreach (var v in new float[] { -1.5f, 2, 3, 10, -20, 30, 100, 200, -5 }) writer.Write(v);
        writer.Write(new byte[] { 0, 0, 1, 0, 0, 0, 7, 0, 255, 1, 10, 4 });
    }
    foreach (string game in new[] { "cs1", "cs2" })
    {
        var doc = JObject.FromObject(new { schema_version = "cmm1.2", metadata = new { origin = new { game } } });
        var path = Path.Combine(dir, game + "-trees.cmm");
        if (game == "cs1") CS1.Write(doc, path, trees: trees);
        else
        {
            var json = doc.ToString(Formatting.None);
            CS2.Write(path, new[] { json[..^3], json[^3..] }, null, trees: trees);
        }
        using var zip = ZipFile.OpenRead(path);
        CheckEntry(zip, "trees.bin", expected.ToArray());
        using var input = new StreamReader(zip.GetEntry("city.json").Open());
        var actual = JObject.Parse(input.ReadToEnd());
        var header = actual["trees"];
        Require((int)header["version"] == 1 && (int)header["count"] == 3 &&
            (string)header["member"] == "trees.bin" && (string)header["types"][0]["asset"] == "松" &&
            (string)header["types"][0]["form"] == "conifer" && (string)header["types"][1]["kind"] == "shrub" &&
            header["types"][1]["foliage_color"].Type == JTokenType.Null, "Invalid trees manifest");
        actual.Remove("trees");
        Require(JToken.DeepEquals(actual, doc), "Tree writer changed city data");
    }
    var empty = Path.Combine(dir, "empty-trees.cmm");
    CS1.Write(JObject.FromObject(new { schema_version = "cmm1.2", metadata = new { origin = new { game = "cs1" } } }),
              empty, trees: new CmmTrees(0));
    using var zero = ZipFile.OpenRead(empty);
    CheckEntry(zero, "trees.bin", Array.Empty<byte>());

    // Uneven length and a filtered tail exercise the last partial block of each column.
    const int count = 1_000_003;
    var large = new CmmTrees(count + 1);
    var type = large.AddType("PineTree01", VegetationKind.Tree, TreeForm.Conifer);
    for (int i = 0; i < count; i++)
        large.Add(i % 8000, -(i % 5000), i % 1000, type, i % 254 * 0.5f + 0.5f,
                  (TreeOwner)(i % 5), (i & 1) != 0);
    var largePath = Path.Combine(dir, "large-trees.cmm");
    CS1.Write(JObject.FromObject(new { schema_version = "cmm1.2", metadata = new { origin = new { game = "cs1" } } }),
              largePath, trees: large);
    using var archive = ZipFile.OpenRead(largePath);
    Require(archive.GetEntry("trees.bin").Length == count * 16, "Unexpected large tree payload size");
}

var folder = Directory.CreateTempSubdirectory();
try
{
    CheckTrees(args.Length == 0 ? folder.FullName : args[0]);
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
    var progress = new List<int>();
    CS1.Write(document, path, (n, _) => progress.Add(n), layers, 2048);
    CheckProgress(progress);
    using (var zip = ZipFile.OpenRead(path))
    {
        CheckEntry(zip, "city.json", Encoding.UTF8.GetBytes(document.ToString(Formatting.None)));
        foreach (var pair in layers) CheckEntry(zip, "satellite/" + pair.Key + ".png", pair.Value, true);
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
    Console.WriteLine("Both archive writers, trees v1, failure cleanup and CS2 grid encoding passed.");
}
finally { folder.Delete(true); }
