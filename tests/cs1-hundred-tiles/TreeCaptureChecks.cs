using System;
using System.IO;
using CSLModernMap.Exporter;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Flags = TreeInstance.Flags;

internal static class TreeCaptureChecks
{
    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static TreeInstance Tree(ushort index, short x, Flags flags = Flags.Created)
    {
        return new TreeInstance { m_flags = (ushort)((int)flags | 0x100), m_infoIndex = index, m_posX = x };
    }

    private static void Scan(MapSnapshot snapshot, TreeInstance[] buffer, Func<TreeInstance, TreeCapture.Prefab> prefab)
    {
        var scan = TreeCapture.Scan(snapshot, buffer, prefab, t => new Vector3(t.m_posX, 3.5f, -21), null);
        while (scan.MoveNext()) Require(snapshot.Trees == null, "partial tree capture published");
    }

    internal static void Run(MapSnapshot snapshot)
    {
        var empty = new MapSnapshot();
        Scan(empty, new TreeInstance[1], t => null);
        Require(empty.Trees.Count == 0 && empty.Problems.Count == 0, "empty tree layer");

        var failed = new MapSnapshot();
        var invalid = TreeCapture.Scan(failed, new[] { default(TreeInstance), Tree(1, 1), Tree(1, 2) },
            t => new TreeCapture.Prefab { Asset = "Alder01" },
            t => new Vector3(t.m_posX == 1 ? 0 : float.NaN, 0, 0), null);
        try
        {
            while (invalid.MoveNext()) { }
            throw new InvalidOperationException("invalid tree position accepted");
        }
        catch (InvalidDataException) { Require(failed.Trees == null, "partial tree layer after failure"); }

        var samples = new[] {
            ("Tree3variant", "tree", "unknown"), ("Bush01Winter", "shrub", "unknown"),
            ("mp9-TallGrassClustervnl", "grass", "unknown"), ("Bamboo1", "tree", "bamboo"),
            ("palm01", "tree", "palm"), ("Alder01", "tree", "broadleaf"),
            ("mp9-GenericPineTree", "tree", "conifer"), ("123.Custom_Data", "unknown", "unknown"),
            ("Umbrella Thorn", "tree", "broadleaf"), ("Flame Tree", "tree", "broadleaf")
        };
        var types = new MapSnapshot();
        var slots = new TreeInstance[samples.Length + 4];
        for (ushort i = 0; i < samples.Length; i++) slots[i + 1] = Tree(i, 0);
        slots[samples.Length + 1] = slots[samples.Length + 2] = Tree(300, 0);
        slots[samples.Length + 3] = Tree(301, 0);
        int lookups = 0;
        Scan(types, slots, t => {
            ++lookups;
            if (t.m_infoIndex == 300) return null;
            return new TreeCapture.Prefab { Asset = t.m_infoIndex == 301 ? " " : samples[t.m_infoIndex].Item1 };
        });
        Require(lookups == samples.Length + 2 && types.Trees.Count == samples.Length &&
            types.Problems.Count == 1 && types.Problems[0].Contains("3 instances"), "missing prefab cache and warning");
        var rows = (JArray)types.Trees.Manifest()["types"];
        for (int i = 0; i < samples.Length; i++)
            Require((string)rows[i]["asset"] == samples[i].Item1 && (string)rows[i]["kind"] == samples[i].Item2 &&
                (string)rows[i]["form"] == samples[i].Item3, samples[i].Item1);

        var buffer = new TreeInstance[262146];
        buffer[0] = Tree(7, 0);
        buffer[1] = Tree(7, 1, Flags.Created | Flags.Hidden);
        buffer[2] = Tree(7, 2, Flags.Created | Flags.Deleted);
        buffer[3] = Tree(7, 3, Flags.Single);
        buffer[4].m_flags = (ushort)Flags.Created;
        buffer[5] = Tree(9, -7);
        buffer[6] = Tree(10, 22, Flags.Created | Flags.Single);
        buffer[262145] = Tree(9, 9600, Flags.Created | Flags.FireDamage);
        lookups = 0;
        Scan(snapshot, buffer, t => {
            ++lookups;
            if (t.m_infoIndex == 10) return new TreeCapture.Prefab { Asset = "Bush02" };
            Require(t.m_infoIndex == 9, "filtered slot reached prefab lookup");
            return new TreeCapture.Prefab { Asset = "Pine01Winter", Height = 10, MinScale = 0.5f, MaxScale = 1.5f };
        });
        Require(lookups == 2 && snapshot.Trees.Count == 3 && snapshot.Problems.Count == 0,
            "independent tree visibility, expanded buffer and prefab reuse");
        Console.WriteLine("CS1 independent tree capture checks passed.");
    }
}
