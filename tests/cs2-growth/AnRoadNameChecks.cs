using System;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Unity.Entities;

namespace BelzontAdr
{
    // Same public signature as A&N. The real ECS lookup needs a running game.
    public static class AdrRoadAddressNumbering
    {
        public static bool TryGetAdrAggregate(EntityManager manager, Entity edge, out Entity owner)
        {
            if (edge.Index == 6) throw new InvalidOperationException("lookup failure");
            owner = new Entity { Index = edge.Index switch { 1 or 3 => 10, 2 => 20, 5 => 30, _ => 0 } };
            return owner != Entity.Null;
        }
    }
}

namespace CSLModernMap.Systems
{
    internal static class AnRoadNameChecks
    {
        internal static void Run(string output)
        {
            var issues = new CmmIssueCollector();
            if (AnRoadNames.Find(new[] { typeof(Entity).Assembly }, issues) != null || issues.Count != 0)
                throw new Exception("Unexpected A&N dependency");
            var an = AnRoadNames.Find(new[] { typeof(AnRoadNameChecks).Assembly }, issues);
            var names = new Dictionary<Entity, (string Custom, string Game)>();
            int reads = 0;
            (string, bool) Read(Entity e)
            {
                reads++;
                return e.Index switch
                {
                    10 => ("环湖路", true),
                    20 => ("<color=\"yellow\">G-2 北</color>\n京沪高速", false),
                    _ => ("", false)
                };
            }
            an.Add(default, new Entity { Index = 4 }, Read);
            if (an.Finish(names) != null || reads != 0) throw new Exception("Empty A&N attachment");
            for (int i = 1; i <= 6; i++) an.Add(default, new Entity { Index = i }, Read);
            var payload = an.Finish(names);
            var roads = (JArray)JObject.Parse(payload)["roads"];
            if (reads != 3 || issues.Count != 2 || roads.Count != 2
                || !JToken.DeepEquals(roads[0]["segments"], new JArray(1, 3))
                || names[new Entity { Index = 10 }] != ("环湖路", "")
                || names[new Entity { Index = 20 }] != ("", "G-2 北 京沪高速"))
                throw new Exception("Incorrect split, repeated group, address or highway name");
            if (output != null)
            {
                var networks = new List<object>();
                for (int id = 1; id <= 4; id++)
                    networks.Add(new { id, kind = "ROAD", start_id = id, end_id = id + 1,
                        geometry = new { points = new[] { new[] { id * 100, 0, 0 }, new[] { (id + 1) * 100, 0, 0 } } },
                        game_name = "原路" });
                var city = new { schema_version = "cmm1.2", metadata = new { origin = new { game = "cs2" } }, networks };
                CmmWriter.Write(output, new[] { JsonConvert.SerializeObject(city) }, null,
                    trees: new CmmTrees(0), anRoadNames: payload);
            }
            Console.WriteLine("CS2 A&N road group and attachment checks passed.");
        }
    }
}
