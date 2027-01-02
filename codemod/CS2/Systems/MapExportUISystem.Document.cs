using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using UnityEngine;

namespace CSLModernMap.Systems
{
    /// <summary>组装地图导出文档</summary>
    public sealed partial class MapExportUISystem
    {
        private ExportResult CaptureCmmExport(out string[] text, out (CmmTrees Trees, string AnRoadNames) attachments, string outputDirectory,
            SatelliteCapture.Image satellite = null, (string Code, string Message)? satelliteIssue = null)
        {
            var includeOutsideTerrain = Mod.Settings.IncludeOutsideTerrain;

            EntityManager.CompleteAllTrackedJobs();
            m_PrefabNameCache.Clear();
            var now = DateTime.Now;
            var cityName = ReadCityName();
            var traffic = new TrafficExport(World, cityName, now);
            var path = Path.Combine(outputDirectory, ExportPaths.BuildFileName(cityName, now));

            var exportedNodes = new HashSet<Entity>();
            var exportedNetworks = new HashSet<Entity>();
            var issues = new CmmIssueCollector();
            if (satelliteIssue is { } issue)
                issues.Warn(issue.Code, issue.Message);

            var nodeJson = new StringBuilder(2 * 1024 * 1024);
            var networkJson = new StringBuilder(12 * 1024 * 1024);
            var buildingJson = new StringBuilder(12 * 1024 * 1024);
            var areaJson = new StringBuilder(1024 * 1024);
            var derived = new Cs2DerivedNetworkState(nodeJson, networkJson);
            var nodeCount = AppendNodes(nodeJson, exportedNodes, traffic);
            var networkCount = AppendNetworks(
                networkJson, exportedNodes, exportedNetworks, traffic, issues, out var networkGrowth, out var roadNames, out var anRoadNames);
            var (buildingCount, areas) = AppendBuildings(
                buildingJson, areaJson, issues, networkGrowth, exportedNetworks, roadNames);

            if (areas.Partial)
                issues.Warn("CS2_AREA_GEOMETRY_PARTIAL", "部分区域缺少完整几何数据");

            var terrain = TerrainExport.Build(World, includeOutsideTerrain, issues);
            var transit = TransitExport.Build(World, EntityManager, GetPrefabName, exportedNetworks, derived, issues);
            attachments = (CaptureTrees(issues), anRoadNames);
            nodeCount += derived.NodeCount;
            networkCount += derived.NetworkCount;

            var city = World.GetExistingSystemManaged<Game.Simulation.CitySystem>()?.City ?? Entity.Null;
            int? population = EntityManager.HasComponent<Game.City.Population>(city)
                ? EntityManager.GetComponentData<Game.City.Population>(city).m_Population : null;
            var metadata = new
            {
                origin = new { game = "cs2", exporter = "CSLModernMapCs2", source_name = cityName },
                exported_at = now.ToString("o", CultureInfo.InvariantCulture),
                counters = new
                {
                    nodes = nodeCount, networks = networkCount, buildings = buildingCount, population,
                    districts = areas.AreaCount, facility_groups = areas.OwnerCount,
                    stops = transit.StopCount, transit_lines = transit.LineCount, routes = transit.RouteCount
                },
                anonymized = false, crs = "world-meters-y-up; rows=north", source_path = ""
            };
            var grid = CaptureMapTileGrid();
            var image = "";
            if (satellite != null)
            {
                var b = satellite.Bounds;
                image = ",\"satellite\":" + JsonConvert.SerializeObject(new
                {
                    world_bounds_xz = new[] { b.x, b.y, b.z, b.w }, output_size = SatelliteCapture.ImageSize
                });
            }

            // 各段分别交给后台写入，避免在游戏线程拼出整座城市的第二份字符串。
            text = new[]
            {
                "{\"schema_version\":\"cmm1.2\",\"metadata\":", JsonConvert.SerializeObject(metadata),
                ",\"sea_level\":", terrain.SeaLevel.ToString("R", CultureInfo.InvariantCulture),
                ",\"terrain\":", terrain.Json, image,
                ",\"nodes\":[", nodeJson.ToString(),
                "],\"networks\":[", networkJson.ToString(),
                "],\"buildings\":[", buildingJson.ToString(),
                "],\"districts\":[", areaJson.ToString(),
                "],\"stops\":", transit.StopsJson,
                ",\"transit_lines\":", transit.LinesJson,
                ",\"routes\":", transit.RoutesJson,
                ",\"derived\":{\"facility_groups\":[", areas.FacilityGroupsJson.ToString(), "]}",
                ",\"forests\":[],\"traffic\":", traffic.SnapshotJson(),
                ",\"issues\":", issues.ToJson(),
                ",\"extensions\":{\"map_tile_grid\":", JsonConvert.SerializeObject(grid),
                ",\"cs2\":{\"game_version\":", JsonConvert.ToString(Application.version),
                BoundsProperty("playable_bounds_xz", terrain.PlayableBounds),
                BoundsProperty("terrain_bounds_xz", terrain.TerrainBounds),
                ",\"world\":", JsonConvert.ToString(World.Name),
                ",\"traffic_snapshot\":", traffic.MetadataJson(),
                ",\"cargo_routes\":", transit.CargoRouteCount.ToString(CultureInfo.InvariantCulture),
                "}}}"
            };
            return new ExportResult(path, now, nodeCount, networkCount, buildingCount,
                transit.StopCount, transit.LineCount, issues.Count, issues.First);
        }

        private static string BoundsProperty(string name, Unity.Mathematics.float4? bounds)
        {
            if (!bounds.HasValue) return "";
            var b = bounds.Value;
            return ",\"" + name + "\":" + new JArray(b.x, b.y, b.z, b.w).ToString(Formatting.None);
        }
    }
}
