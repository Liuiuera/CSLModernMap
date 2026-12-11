using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Game.Buildings;
using Game.Common;
using Game.Net;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Mathematics;

namespace CSLModernMap.Systems;

public sealed partial class MapExportUISystem
{
    // Use game component types and substitute only the ECS reads that require a running world.
    private sealed class ComponentStore : Dictionary<(int, Type), object>
    {
        internal bool HasComponent<T>(Entity entity) => ContainsKey((entity.Index, typeof(T)));

        internal T GetComponentData<T>(Entity entity)
        {
            var value = this[(entity.Index, typeof(T))];
            return value is Exception error ? throw error : (T)value;
        }
    }

    private readonly ComponentStore EntityManager = new();
    private static Entity E(int index) => new Entity { Index = index, Version = 1 };

    private static void Expect(Dictionary<int, int> actual, params (int Id, int Order)[] expected)
    {
        if (actual.Count != expected.Length || expected.Any(pair =>
            !actual.TryGetValue(pair.Id, out var order) || order != pair.Order))
            throw new Exception("Unexpected construction order: " + string.Join(", ", actual));
    }

    private static JObject Track(Dictionary<int, int> growth)
    {
        var derived = new Cs2DerivedNetworkState();
        derived.AddTrackOverlay(1, "TRAM", "GROUND", 20, 21, new List<float3> { new(0), new(10) }, 3);
        var json = new StringBuilder();
        derived.AppendNetworks(json, 0, growth);
        return JObject.Parse(json.ToString());
    }

    private static void Main()
    {
        var system = new MapExportUISystem();
        var components = system.EntityManager;
        var edges = Enumerable.Range(1, 5).Select(E).ToList();
        var exported = edges.ToHashSet();
        var order = new BuildOrder { m_Start = 8, m_End = 0 };
        components[(1, typeof(BuildOrder))] = components[(2, typeof(BuildOrder))] = order;
        components[(3, typeof(BuildOrder))] = new BuildOrder { m_Start = 8, m_End = 6 };
        components[(4, typeof(Native))] = new Native();
        foreach (var edge in edges) components[(edge.Index, typeof(Road))] = new Road();

        var buildings = Enumerable.Range(10, 5).Select(E).ToArray();
        var included = buildings.Select(b => b.Index).ToHashSet();
        components[(10, typeof(Building))] = new Building { m_RoadEdge = E(1) };
        components[(11, typeof(Building))] = new Building { m_RoadEdge = E(3) };
        components[(12, typeof(Native))] = new Native();
        var parents = new Dictionary<int, int> { [13] = 10, [14] = 10 };
        var children = new Dictionary<int, List<int>> { [10] = new() { 13, 14 } };
        var issues = new CmmIssueCollector();
        Dictionary<int, int> Networks() => ReadGrowthLayer("Network", issues, () => system.ReadNetworkGrowth(edges, issues));
        Dictionary<int, int> Buildings(Dictionary<int, int> networks) => ReadGrowthLayer("Building", issues, () =>
            system.ReadBuildingGrowth(buildings, included, parents, children, networks, exported, issues));

        var baseline = Networks();
        Expect(baseline, (1, 1), (2, 1), (3, 2), (4, 0));
        Expect(Buildings(baseline), (10, 1), (11, 2), (12, 0), (13, 1), (14, 1));
        if (issues.Count != 0) throw new Exception("Missing optional data generated warnings");

        var fault = new InvalidOperationException("Injected ECS failure");
        components[(1, typeof(BuildOrder))] = fault;
        var partial = Networks();
        Expect(partial, (2, 1), (3, 2), (4, 0));
        Expect(Buildings(partial), (11, 2), (12, 0));
        var track = Track(baseline);
        if ((int)track["build_index"] != 1) throw new Exception("Track lost its source order");
        track["build_index"] = JValue.CreateNull();
        if (!JToken.DeepEquals(track, Track(partial))) throw new Exception("Other track fields changed");
        components[(11, typeof(Building))] = fault;
        parents[13] = 99;
        Expect(Buildings(baseline), (10, 1), (12, 0), (14, 1));
        if (issues.Count != 3) throw new Exception("Expected network, building and link diagnostics");

        edges.AddRange(Enumerable.Range(200, 2000).Select(E));
        for (int id = 200; id < 299; id++) components[(id, typeof(BuildOrder))] = fault;
        issues = new CmmIssueCollector();
        Expect(Networks(), (2, 1), (3, 2), (4, 0));
        if (issues.Count != 1 || !issues.First.Contains("100 occurrences") || issues.First.Contains("Network 202:"))
            throw new Exception("Repeated read failures must produce one warning with bounded examples");

        // Duplicate collected IDs fail the whole stage after some valid data was read.
        edges.Add(E(2));
        var noNetworks = Networks();
        Expect(noNetworks);
        Expect(Buildings(noNetworks), (12, 0));
        buildings = buildings.Append(E(12)).ToArray();
        Expect(Buildings(baseline));
        Expect(Buildings(noNetworks));
        Console.WriteLine("CS2 growth capture and fault isolation passed.");
    }
}
