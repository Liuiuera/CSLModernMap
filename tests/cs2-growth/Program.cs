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

    private static JObject Network(Dictionary<int, int> growth)
    {
        var json = new StringBuilder("{\"id\":1");
        CmmJson.AppendTrackKinds(json, "ROAD", tram: true, train: false, subway: false);
        CmmJson.AppendGrowth(json, growth, 1);
        return JObject.Parse(json.Append('}').ToString());
    }

    private static void CheckRouteIntervals()
    {
        static bool Append(int index, List<int> path) { path.Add(index); return true; }
        var legs = TransitRouteIntervals.Build(new[] { (1, 0), (2, 3), (3, 4) }, 5, false,
            (index, path) => index != 1 && Append(index, path), out var closed);
        if (closed || legs.Count != 2 || legs[0].Path.Count != 0 || !legs[1].Path.SequenceEqual(new[] { 3 }))
            throw new Exception("Broken interval joined across a gap or discarded the next interval");

        legs = TransitRouteIntervals.Build(new[] { (1, 1), (2, 3) }, 5, true, Append, out closed);
        if (!closed || legs.Count != 2 || !legs[1].Path.SequenceEqual(new[] { 3, 4, 0 }))
            throw new Exception("Closing interval lost a waypoint");
        legs = TransitRouteIntervals.Build(new[] { (1, 0), (2, 1), (1, 2) }, 3, true, Append, out closed);
        if (!closed || legs.Count != 2 || legs[1].To != 2)
            throw new Exception("Repeated terminal gained an extra interval");
    }

    private static void Main(string[] args)
    {
        TreeCaptureChecks.Run(args.Length == 0 ? null : args[0]);
        AnRoadNameChecks.Run(args.Length > 1 ? args[1] : null);
        CheckRouteIntervals();
        MapExtentChecks.Run();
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
        components[(10, typeof(Building))] = new Building { m_RoadEdge = E(1) };
        components[(11, typeof(Building))] = new Building { m_RoadEdge = E(3) };
        components[(12, typeof(Native))] = new Native();
        var parents = new Dictionary<int, int>();
        var children = new Dictionary<int, List<int>>();
        AddChildLink(children, parents, 10, 13);
        AddChildLink(children, parents, 10, 14);
        var issues = new CmmIssueCollector();
        Dictionary<int, int> Networks() => ReadGrowthLayer("Network", issues, () => system.ReadNetworkGrowth(edges, issues));
        Dictionary<int, int> Buildings(Dictionary<int, int> networks) => ReadGrowthLayer("Building", issues, () =>
            system.ReadBuildingGrowth(buildings, parents, children, networks, exported, issues));

        var baseline = Networks();
        Expect(baseline, (1, 1), (2, 1), (3, 2), (4, 0));
        Expect(Buildings(baseline), (10, 1), (11, 2), (12, 0), (13, 1), (14, 1));
        if (issues.Count != 0) throw new Exception("Missing optional data generated warnings");

        var fault = new InvalidOperationException("Injected ECS failure");
        components[(1, typeof(BuildOrder))] = fault;
        var partial = Networks();
        Expect(partial, (2, 1), (3, 2), (4, 0));
        Expect(Buildings(partial), (11, 2), (12, 0));
        var track = Network(baseline);
        if (!JToken.DeepEquals(track["track_kinds"], new JArray("TRAM"))) throw new Exception("Missing tram");
        if ((int)track["build_index"] != 1) throw new Exception("Track lost its source order");
        track["build_index"] = JValue.CreateNull();
        if (!JToken.DeepEquals(track, Network(partial))) throw new Exception("Other track fields changed");
        components[(11, typeof(Building))] = fault;
        AddChildLink(children, parents, 99, 13);
        AddChildLink(children, parents, 10, 13);
        AddChildLink(children, parents, 10, 10);
        if (parents.Count != 2 || parents[13] != 10 || parents[14] != 10 ||
            children.Count != 1 || !children[10].SequenceEqual(new[] { 13, 14 }))
            throw new Exception("Conflicting, duplicate or self links changed the building hierarchy");
        Expect(Buildings(baseline), (10, 1), (12, 0), (13, 1), (14, 1));
        if (issues.Count != 2) throw new Exception("Expected network and building diagnostics");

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
