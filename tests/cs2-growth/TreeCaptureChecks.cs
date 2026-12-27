using System;
using System.IO;
using System.IO.Compression;
using Game.Objects;
using Game.Prefabs;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems;

internal static class TreeCaptureChecks
{
    private static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    internal static void Run(string output)
    {
        var issues = new CmmIssueCollector();
        var empty = new TreeCapture(0, _ => throw new Exception("Unexpected lookup"));
        Require(empty.Finish(issues).Count == 0 && issues.Count == 0, "empty tree capture");
        var wild = new TreeCapture(1, _ => new TreeCapture.Prefab { Asset = "GreenBushWild01" });
        wild.Add(new Entity { Index = 6, Version = 1 }, default, new Tree { m_State = TreeState.Adult });
        Require((string)wild.Finish(issues).Manifest()["types"][0]["kind"] == "shrub", "wild bush with growth stages");

        int reads = 0;
        var capture = new TreeCapture(12, entity =>
        {
            ++reads;
            return entity.Index switch
            {
                1 => new TreeCapture.Prefab {
                    Asset = "PineTree01", Height = 25, Growth = new GrowthScaleData {
                        m_ChildSize = new float3(1), m_TeenSize = new float3(4), m_AdultSize = new float3(16),
                        m_ElderlySize = new float3(17), m_DeadSize = new float3(12)
                    }
                },
                2 => new TreeCapture.Prefab { Asset = "FlowerBushCity01", Height = 1.25f },
                3 => new TreeCapture.Prefab { Asset = "Modded01", Height = float.NaN },
                4 => null,
                _ => throw new Exception("Stump reached prefab lookup")
            };
        });
        void Add(int id, int x, TreeState? state, byte growth = 128) =>
            capture.Add(new Entity { Index = id, Version = 1 }, new float3(x, 7.5f, -31),
                state.HasValue ? new Tree { m_State = state.Value, m_Growth = growth } : null);
        Add(5, 0, TreeState.Stump | TreeState.Collected);
        Add(1, -2, 0);
        Add(1, 1, TreeState.Teen);
        Add(1, 2, TreeState.Adult, 0);
        Add(1, 3, TreeState.Adult);
        Add(1, 4, TreeState.Elderly);
        Add(1, 5, TreeState.Dead);
        Add(2, 6, null);
        Add(3, 7, TreeState.Adult);
        Add(4, 8, null);
        Add(4, 9, null);
        var trees = capture.Finish(issues);
        Require(trees.Count == 8 && reads == 4 && issues.Count == 1 && issues.First.Contains("2 instances"),
            "tree filtering, missing prefab warning or cache");
        var types = (JArray)trees.Manifest()["types"];
        Require(types.Count == 3 && (string)types[0]["form"] == "conifer" &&
            (string)types[1]["kind"] == "shrub" && (string)types[2]["kind"] == "tree", "plant categories");

        string file = output == null ? Path.Combine(Path.GetTempPath(), Guid.NewGuid() + ".cmm") : output;
        var text = new[] { "{\"schema_version\":\"cmm1.2\",\"metadata\":{\"origin\":{\"game\":\"cs2\"",
            "}}}" };
        CmmWriter.Write(file, text, null, trees: trees);
        try
        {
            using var zip = ZipFile.OpenRead(file);
            using var data = new BinaryReader(zip.GetEntry("trees.bin").Open());
            foreach (int x in new[] { -2, 1, 2, 3, 4, 5, 6, 7 }) Require(data.ReadSingle() == x, "x");
            for (int i = 0; i < 8; i++) Require(data.ReadSingle() == -31, "z");
            for (int i = 0; i < 8; i++) Require(data.ReadSingle() == 7.5f, "y");
            foreach (int id in new[] { 0, 0, 0, 0, 0, 0, 1, 2 }) Require(data.ReadUInt16() == id, "type id");
            foreach (int height in new[] { 2, 8, 16, 32, 34, 24, 3, 0 }) Require(data.ReadByte() == height, "height");
            for (int i = 0; i < 8; i++) Require(data.ReadByte() == (i == 5 ? 8 : 0), "independent and dead flags");
        }
        finally { if (output == null) File.Delete(file); }
        Console.WriteLine("CS2 independent vegetation and tree archive checks passed.");
    }
}
