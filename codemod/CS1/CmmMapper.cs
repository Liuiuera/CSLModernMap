using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using ICSharpCode.SharpZipLib.Zip.Compression.Streams;
using CSLModernMap.Export;
using Newtonsoft.Json.Linq;

namespace CSLModernMap.Exporter
{
    /// <summary>Pure mapping of a captured city to the CS1 CMM document.</summary>
    internal static class CmmMapper
    {
        public static JArray Vec(XMLVector3 p) { return new JArray(p.X, p.Y, p.Z); }
        private static JArray Xz(XMLVector3 p) { return new JArray(p.X, p.Z); }
        private static JArray Points(List<XMLVector3> points, bool planar)
        {
            JArray result = new JArray();
            foreach (XMLVector3 p in points) result.Add(planar ? Xz(p) : Vec(p));
            return result;
        }
        private static JObject Name(string name, string source)
        {
            return new JObject { { "text", name ?? "" }, { "source", string.IsNullOrEmpty(name) ? "empty" : source } };
        }
        private static string Mode(XMLNode n) { return n.UnderGround ? "TUNNEL" : n.OnGround ? "GROUND" : "ELEVATED"; }
        private static readonly string[] TransitKinds = { "BUS", "TROLLEYBUS", "TRAM", "METRO", "TRAIN", "MONORAIL", "CABLECAR", "SHIP", "FERRY", "AIRPLANE", "HELICOPTER" };
        private static string Transit(string value)
        {
            string text = (value ?? "").Replace(" ", "").Replace("PublicTransport", "").ToUpperInvariant();
            if (text == "PLANE" || text == "BLIMP") return "AIRPLANE";
            foreach (string kind in TransitKinds) if (text == kind) return kind;
            return "OTHER";
        }

        // The first matching row wins. Column zero is the exported name.
        private static readonly string[][] BuildingRoles =
        {
            new[] { "AIRPORT", "airport", "airplane", "blimp" },
            new[] { "TRANSIT_STATION", "publictransport", "station", "metro", "train", "tram", "monorail" },
            new[] { "EDUCATION", "school", "university", "education" },
            new[] { "HEALTHCARE", "hospital", "healthcare", "clinic" },
            new[] { "EMERGENCY", "police", "fire", "emergency" },
            new[] { "PARK_SERVICE", "park", "zoo", "amusement" },
            new[] { "RESIDENTIAL", "residential", "house", "apartment" },
            new[] { "COMMERCIAL", "commercial", "shop" },
            new[] { "INDUSTRIAL", "industrial", "industry", "factory" },
            new[] { "OFFICE", "office" },
            new[] { "INFRASTRUCTURE", "power", "water", "sewage", "sewer", "garbage", "transport" },
            new[] { "LEISURE", "leisure", "stadium", "park" },
        };
        private static readonly string[][] ZoneKinds =
        {
            new[] { "FARMING", "farm" },
            new[] { "FORESTRY", "forest" },
            new[] { "ORE", "ore" },
            new[] { "OIL", "oil" },
            new[] { "HIGH_DENSITY", "highdensity", "high density" },
            new[] { "RESIDENTIAL", "residential" },
            new[] { "COMMERCIAL", "commercial" },
            new[] { "INDUSTRIAL", "industrial" },
            new[] { "OFFICE", "office", "hightech", "financial" },
            new[] { "CAMPUS", "campus", "university", "liberalarts", "tradeschool" },
            new[] { "AIRPORT", "airport" },
            new[] { "INDUSTRY", "industry" },
            new[] { "ZOO", "zoo" },
            new[] { "AMUSEMENT", "amusement" },
            new[] { "NATURE_RESERVE", "nature", "reserve" },
            new[] { "PARK", "park", "generic" },
        };

        private static string Classification(string value, string[][] rules)
        {
            string text = value.ToLowerInvariant();
            foreach (var rule in rules)
                for (int i = 1; i < rule.Length; i++)
                    if (text.Contains(rule[i])) return rule[0];
            return "OTHER";
        }
        private static string BuildingRole(XMLBuilding b)
        {
            return Classification(b.Service + " " + b.SubService + " " + b.ItemClass, BuildingRoles);
        }
        private static string Zone(string value)
        {
            if (string.IsNullOrEmpty(value) || value == "None") return "ORDINARY";
            return Classification(value, ZoneKinds);
        }
        private static JObject Grid(byte[] data, XMLMapTileGrid tiles)
        {
            string encoded = null;
            if (data != null)
                using (MemoryStream buffer = new MemoryStream())
                {
                    using (DeflaterOutputStream compressor = new DeflaterOutputStream(buffer))
                    { compressor.IsStreamOwner = false; compressor.Write(data, 0, data.Length); compressor.Finish(); }
                    encoded = Convert.ToBase64String(buffer.GetBuffer(), 0, (int)buffer.Length);
                }
            return new JObject { { "rows", tiles.TerrainResolution }, { "cols", tiles.TerrainResolution },
                { "origin", new JArray(tiles.TerrainOriginX, tiles.TerrainOriginZ) },
                { "cell", tiles.TerrainCell }, { "axis", "rows=north;columns=east" },
                { "encoding", encoded == null ? null : "base64+zlib+float32-row-major" }, { "data", encoded } };
        }
        private static JObject District(int id, string name, string type, XMLVector3 position, ZoneGrid grid, bool park)
        {
            var points = new JArray();
            List<ZoneGrid.Point> samples;
            if (grid != null && grid.Points.TryGetValue(id, out samples))
                foreach (var point in samples) points.Add(new JArray(point.X, point.Z));
            return new JObject { { "id", park ? -(id + 1) : id }, { "name", Name(name, "game") },
                { "kind", park ? "PARK_ZONE" : "DISTRICT" }, { "zone_kind", Zone(type) },
                { "grid_points", points }, { "grid_cell", grid == null ? 0d : grid.Cell }, { "position", position == null ? null : Xz(position) }, { "source_raw", type ?? "" } };
        }
        private static int? BuildingId(string text, HashSet<int> ids)
        {
            int value;
            return int.TryParse(text, out value) && value != 0 && ids.Contains(value) ? (int?)value : null;
        }
        public static JObject Map(MapSnapshot snapshot, ExportProgress progress = null)
        {
            ExportStages.Report(progress, 60, "EXPORT_PROGRESS_MAPPING");
            Dictionary<int, XMLNode> nodeMap = new Dictionary<int, XMLNode>();
            JArray nodes = new JArray(), networks = new JArray(), issues = new JArray();
            if (snapshot.SatelliteWarning != null) issues.Add(Issue("SATELLITE_CAPTURE_FAILED", snapshot.SatelliteWarning, null));
            foreach (XMLNode n in snapshot.NodeList)
            {
                nodeMap.Add(n.Id, n);
                string station = Transit(n.SubService);
                nodes.Add(new JObject { { "id", n.Id }, { "pos", Vec(n.Position) }, { "mode_hint", Mode(n) },
                    { "station_service", station == "OTHER" ? JValue.CreateNull() : new JValue(station) }, { "source_raw", n.SubService ?? "" } });
            }
            Dictionary<int, JObject> networkMap = new Dictionary<int, JObject>();
            Dictionary<int, Dictionary<string, int>> trackIds = new Dictionary<int, Dictionary<string, int>>();
            JObject networkSources = new JObject();
            int mappedNetworks = 0, footprintCount = 0;
            var pendingPaths = new List<KeyValuePair<XMLSegment, JObject>>();
            foreach (XMLSegment s in snapshot.SegmentList)
            {
                if ((mappedNetworks++ & 63) == 0)
                    ExportStages.Report(progress, 61 + 6 * mappedNetworks / snapshot.SegmentList.Count, "EXPORT_PROGRESS_MAPPING");
                NetworkFacts facts;
                if (!snapshot.Networks.TryGetValue(s.Id, out facts))
                { issues.Add(Issue("MISSING_NETWORK_FACTS", "Segment " + s.Id + " omitted: network facts missing.", s.Id)); continue; }
                if (!nodeMap.ContainsKey(s.StartNodeId) || !nodeMap.ContainsKey(s.EndNodeId))
                { issues.Add(Issue("MISSING_NETWORK_ENDPOINT", "Segment " + s.Id + " omitted: endpoint missing (" + s.StartNodeId + ", " + s.EndNodeId + ").", s.Id)); continue; }
                string level = facts.Highway ? "HIGHWAY" : facts.Kind == "BEAUTIFICATION" ? "BEAUTIFICATION" : facts.CarLaneCount >= 4 ? "MAIN" : "BRANCH";
                bool allowMissingDirection = facts.Kind == "ROAD";
                bool assumedDirection = allowMissingDirection && (!facts.CarForward.HasValue || !facts.CarBackward.HasValue);
                string segmentName = (s.Name ?? "").ToLowerInvariant();
                if (segmentName.Contains("airport") || segmentName.Contains("runway") || segmentName.Contains("taxiway")) level = "SPECIAL";
                JObject record = new JObject { { "id", s.Id }, { "kind", facts.Kind }, { "start_id", s.StartNodeId }, { "end_id", s.EndNodeId },
                    { "geometry", Points(s.Points, false) }, { "mode", facts.Mode }, { "width", s.Width },
                    { "level", facts.Kind == "ROAD" || facts.Kind == "BEAUTIFICATION" ? level : null },
                    { "lane_summary", new JObject { { "car_lane_count", facts.CarLaneCount }, { "direction", facts.Direction } } },
                    { "car_access", new JObject { { "forward", facts.CarSpeedReadFailed ? "unknown" : (facts.CarForward ?? allowMissingDirection) ? "allowed" : "forbidden" },
                        { "backward", facts.CarSpeedReadFailed ? "unknown" : (facts.CarBackward ?? allowMissingDirection) ? "allowed" : "forbidden" },
                        { "source", facts.CarSpeedReadFailed ? "cs1-speed-read-failed-v1" : assumedDirection ? "cs1-default-allow-v1" : "cs1-native-lanes-v1" } } },
                    { "car_speed", new JObject {
                        { "forward", !facts.CarSpeedReadFailed && facts.CarForwardSpeedMps > 0 ? new JValue(facts.CarForwardSpeedMps) : JValue.CreateNull() },
                        { "backward", !facts.CarSpeedReadFailed && facts.CarBackwardSpeedMps > 0 ? new JValue(facts.CarBackwardSpeedMps) : JValue.CreateNull() },
                        { "unit", "m/s" }, { "source", "cs1-effective-car-lanes-v1" } } },
                    { "transit_for", facts.TransitFor }, { "path_segment_ids", new JArray() },
                    { "platform", segmentName.Contains("platform") }, { "name", s.Name ?? "" },
                    { "display_name", s.CustomName ?? "" }, { "game_name", s.GameName ?? "" }, { "source_raw", s.ItemClass ?? "" } };
                record["build_index"] = s.BuildIndex;
                record["growth_initial"] = s.GrowthInitial;
                if (facts.Footprint != null)
                {
                    record["footprint"] = Points(facts.Footprint, true);
                    footprintCount++;
                }
                if (!facts.CarSpeedReadFailed && assumedDirection)
                    issues.Add(Issue("CAR_DIRECTION_ASSUMED", "Segment " + s.Id + " missing car direction; unknown directions allowed.", s.Id, severity: "info"));
                networks.Add(record); networkMap.Add(s.Id, record);
                if (facts.Kind == "STOP_LINE" && s.PathUnit != null)
                    pendingPaths.Add(new KeyValuePair<XMLSegment, JObject>(s, record));
                networkSources[s.Id.ToString(CultureInfo.InvariantCulture)] = new JObject { { "segment_id", s.Id }, { "invert", facts.Invert } };
                if (facts.Kind == "ROAD")
                {
                    Dictionary<string, int> derived = new Dictionary<string, int>(); trackIds.Add(s.Id, derived);
                    for (int t = 0; t < facts.Tracks.Count; t++)
                    {
                        int id = -(s.Id * 8 + t + 1);
                        List<XMLVector3> geometry;
                        float width;
                        if (!facts.TrackGeometry.TryGetValue(facts.Tracks[t], out geometry) || !facts.TrackWidth.TryGetValue(facts.Tracks[t], out width))
                        { issues.Add(Issue("MISSING_TRACK_GEOMETRY", "Segment " + s.Id + " derived " + facts.Tracks[t] + " track omitted: lane geometry or width missing; road retained.", s.Id)); continue; }
                        // Preserve field order without cloning the road geometry or footprint.
                        var track = new JObject();
                        foreach (JProperty property in record.Properties())
                        {
                            if (property.Name == "geometry") track["geometry"] = Points(geometry, false);
                            else if (property.Name != "footprint") track.Add(property.DeepClone());
                        }
                        track["id"] = id; track["kind"] = facts.Tracks[t]; track["level"] = null;
                        track["game_name"] = ""; track["width"] = width;
                        track["lane_summary"] = null;
                        // Shared road/track strip is a source property. Independent ID
                        // keeps rail path references unambiguous without losing ROAD.
                        derived.Add(facts.Tracks[t], id); networks.Add(track); networkMap.Add(id, track);
                        networkSources[id.ToString(CultureInfo.InvariantCulture)] = new JObject { { "segment_id", s.Id }, { "derived_track", facts.Tracks[t] } };
                    }
                }
            }
            foreach (var pending in pendingPaths)
            {
                XMLSegment s = pending.Key;
                JObject record = pending.Value;
                JArray path = new JArray();
                string transit = (string)record["transit_for"];
                string pathKind = transit == "BUS" || transit == "TROLLEYBUS" ? "ROAD"
                    : transit == "TRAIN" ? "RAIL" : transit;
                string problem = null;
                foreach (int sourceId in s.PathUnit.SegmentIdList)
                {
                    int id = sourceId;
                    Dictionary<string, int> derived;
                    if (pathKind != "ROAD" && trackIds.TryGetValue(sourceId, out derived)
                        && !derived.TryGetValue(pathKind ?? "", out id))
                    { problem = "Segment " + sourceId + " has no derived " + pathKind + " track."; break; }
                    JObject target;
                    if (!networkMap.TryGetValue(id, out target))
                    { problem = "Missing segment " + sourceId + "; expected " + pathKind + "."; break; }
                    if ((string)target["kind"] != pathKind)
                    { problem = "Segment " + sourceId + " is " + (string)target["kind"] + "; expected " + pathKind + "."; break; }
                    if (path.Count == 0 || (int)path[path.Count - 1] != id) path.Add(id);
                }
                if (problem == null) record["path_segment_ids"] = path;
                else issues.Add(Issue("INVALID_TRANSIT_PATH", problem + " Path omitted; use stop-to-stop geometry.", s.Id, severity: "info"));
            }
            foreach (string problem in snapshot.Problems) issues.Add(Issue("CS1_GEOMETRY", problem, null));
            foreach (string information in snapshot.Information) issues.Add(Issue("CS1_GEOMETRY", information, null, severity: "info"));
            ExportStages.Report(progress, 68, "EXPORT_PROGRESS_MAPPING");
            JArray buildings = new JArray(); HashSet<int> buildingIds = new HashSet<int>();
            foreach (XMLBuilding b in snapshot.BuildingList) buildingIds.Add(b.Id);
            HashSet<int> parkIds = new HashSet<int>();
            foreach (XMLDistrictPark p in snapshot.ParkList) parkIds.Add(p.Id);
            Dictionary<int, HashSet<int>> children = new Dictionary<int, HashSet<int>>();
            foreach (XMLBuilding b in snapshot.BuildingList)
            {
                int? parent = BuildingId(b.ParentBuildingId, buildingIds), child = BuildingId(b.SubBuildingId, buildingIds);
                if (parent.HasValue) AddChild(children, parent.Value, b.Id);
                if (child.HasValue) AddChild(children, b.Id, child.Value);
            }
            foreach (XMLBuilding b in snapshot.BuildingList)
            {
                JArray childIds = new JArray(); HashSet<int> childSet;
                if (children.TryGetValue(b.Id, out childSet)) foreach (int id in childSet) childIds.Add(id);
                string display = string.IsNullOrEmpty(b.MyName) ? b.DisplayName : b.MyName;
                int? areaId = b.ParkId != 0 && parkIds.Contains(b.ParkId) ? (int?)-(b.ParkId + 1) : null;
                if (b.ParkId != 0 && !areaId.HasValue)
                    issues.Add(Issue("MISSING_BUILDING_AREA", "Building " + b.Id + " area assignment omitted: park " + b.ParkId + " unavailable.", b.Id, "building", "info"));
                if (string.IsNullOrEmpty(b.CategoryId) || string.IsNullOrEmpty(b.CategoryName) || string.IsNullOrEmpty(b.CategoryLocale))
                    issues.Add(Issue("MISSING_BUILDING_CATEGORY", "Building " + b.Id
                        + " has no complete official category localization; category label omitted.", b.Id, "building", "info"));
                buildings.Add(new JObject { { "id", b.Id }, { "name", b.Name ?? "" }, { "display_name", Name(display, string.IsNullOrEmpty(b.MyName) ? "game" : "custom") },
                    { "category_id", b.CategoryId ?? "" }, { "category_name", b.CategoryName ?? "" }, { "category_locale", b.CategoryLocale ?? "" },
                    { "build_index", b.BuildIndex }, { "growth_initial", b.GrowthInitial },
                    { "growth_kind", b.GrowthKind ?? "unknown" }, { "growth_use", b.GrowthUse ?? "" },
                    { "height_m", b.HeightMeters.HasValue ? new JValue(b.HeightMeters.Value) : JValue.CreateNull() },
                    { "base_elevation_m", b.BaseElevationMeters.HasValue ? new JValue(b.BaseElevationMeters.Value) : JValue.CreateNull() },
                    { "height_source", b.HeightMeters.HasValue ? "cs1:generated-bounds" : "" },
                    { "role", BuildingRole(b) }, { "footprint", Points(b.Points, true) }, { "parent_id", BuildingId(b.ParentBuildingId, buildingIds) },
                    { "child_ids", childIds }, { "area_id", areaId }, { "service", b.Service ?? "" }, { "sub_service", b.SubService ?? "" }, { "icls", b.ItemClass ?? "" },
                    { "sub_building_id", b.SubBuildingId ?? "" }, { "parent_building_id", b.ParentBuildingId ?? "" }, { "geometry_source", "cs1-building-bounds" } });
            }
            ExportStages.Report(progress, 71, "EXPORT_PROGRESS_MAPPING");
            JArray districts = new JArray();
            JObject districtSources = new JObject();
            foreach (XMLDistrict d in snapshot.DistrictList) districts.Add(District(d.Id, d.Name, d.Type, d.Position, snapshot.DistrictSamples, false));
            foreach (XMLDistrictPark p in snapshot.ParkList)
            {
                JObject area = District(p.Id, p.Name, p.Type, p.Position, snapshot.ParkSamples, true);
                bool hasOwner = p.MainBuildingId != 0 && buildingIds.Contains(p.MainBuildingId);
                area["owner_building_id"] = hasOwner ? new JValue(p.MainBuildingId) : JValue.CreateNull();
                if (p.MainBuildingId != 0 && !hasOwner)
                    issues.Add(Issue("MISSING_AREA_OWNER", "Park " + p.Id + " owner assignment omitted: building " + p.MainBuildingId + " unavailable.", -(p.Id + 1), "district", "info"));
                districts.Add(area);
                districtSources[(-(p.Id + 1)).ToString(CultureInfo.InvariantCulture)] = p.Id;
            }
            ExportStages.Report(progress, 74, "EXPORT_PROGRESS_MAPPING");
            JArray lines = new JArray(), stops = new JArray(), routes = new JArray();
            Dictionary<string, JObject> stopMap = new Dictionary<string, JObject>(); HashSet<int> stopIds = new HashSet<int>();
            foreach (XMLTransport line in snapshot.TransportList)
            {
                string kind = Transit(line.TransportType); XMLColor color = line.UserColor;
                lines.Add(new JObject { { "id", line.Id }, { "name", line.Name ?? "" }, { "kind", kind }, { "source_raw", line.TransportType ?? "" },
                    { "user_color", color == null || (color.R == 255 && color.G == 255 && color.B == 255 && color.A == 255) ? null : new JArray(color.R, color.G, color.B, color.A) } });
                JArray routeStops = new JArray();
                foreach (XMLStop source in line.Stops)
                {
                    XMLNode n;
                    if (!nodeMap.TryGetValue(source.Node, out n)) { issues.Add(Issue("MISSING_STOP_NODE", "Stop node omitted: " + source.Node, null)); continue; }
                    string stopKind = Transit(n.SubService); if (stopKind == "OTHER") stopKind = kind;
                    string key = n.Id + ":" + stopKind; JObject stop;
                    if (!stopMap.TryGetValue(key, out stop))
                    {
                        int id = n.Id; if (stopIds.Contains(id)) { id = n.Id * 100; while (stopIds.Contains(id)) id++; }
                        stopIds.Add(id);
                        stop = new JObject { { "id", id }, { "network_node_id", n.Id }, { "kind", stopKind },
                            { "name", Name("", "empty") }, { "position", Vec(n.Position) }, { "source_raw", n.SubService ?? "" }, { "serving_line_ids", new JArray() } };
                        stopMap.Add(key, stop); stops.Add(stop);
                    }
                    JArray serving = (JArray)stop["serving_line_ids"]; bool found = false;
                    foreach (JToken id in serving) if ((int)id == line.Id) found = true;
                    if (!found) serving.Add(line.Id);
                    routeStops.Add((int)stop["id"]);
                }
                bool closed = routeStops.Count > 1 && (int)routeStops[0] == (int)routeStops[routeStops.Count - 1];
                routes.Add(new JObject { { "id", line.Id * 2 + 1 }, { "line_id", line.Id }, { "direction", closed ? "LOOP" : "OUTBOUND" },
                    { "stop_ids", routeStops }, { "is_closed", closed }, { "geometry_kind", "STOP_DIRECT" }, { "path_segment_ids", new JArray() } });
            }
            ExportStages.Report(progress, 76, "EXPORT_PROGRESS_MAPPING");
            JArray objects = new JArray();
            if (snapshot.ProceduralObjects != null) foreach (XMLProceduralObject p in snapshot.ProceduralObjects)
                objects.Add(new JObject { { "id", p.Id }, { "pos", new JArray(p.X, p.Y, p.Z) }, { "center_x", p.CenterX }, { "center_z", p.CenterZ },
                    { "extent_x", p.ExtentX }, { "extent_z", p.ExtentZ }, { "rotation_y", p.RotationY }, { "scale", p.Scale },
                    { "prefab_name", p.PrefabName ?? "" }, { "source_type", p.Source ?? "" },
                    { "color_rgb", p.ColorR == 255 && p.ColorG == 255 && p.ColorB == 255 ? null : new JArray(p.ColorR, p.ColorG, p.ColorB) } });
            JObject extensions = new JObject { { "cs1", new JObject { { "network_sources", networkSources }, { "park_source_ids", districtSources },
                { "simulation_paused", snapshot.SimulationPaused },
                { "centerline_tolerance_xz_m", 0.5 }, { "centerline_tolerance_y_m", 0.25 } } } };
            XMLMapTileGrid tiles = snapshot.MapTileGrid;
            extensions["map_tile_grid"] = tiles == null
                ? new JObject { { "source", "unavailable" } }
                : new JObject { { "columns", tiles.Columns }, { "rows", tiles.Rows }, { "tile_size_m", tiles.TileSize }, { "origin", new JArray(tiles.OriginX, tiles.OriginZ) }, { "source", "game" } };
            JObject terrain = new JObject();
            if (tiles != null && (snapshot.TerrainHeight != null || snapshot.TerrainWater != null))
                terrain = new JObject { { "height", Grid(snapshot.TerrainHeight, tiles) }, { "water_depth", Grid(snapshot.TerrainWater, tiles) },
                    { "origin", new JArray(tiles.TerrainOriginX, tiles.TerrainOriginZ) }, { "cell", tiles.TerrainCell },
                    { "rows", tiles.TerrainResolution }, { "cols", tiles.TerrainResolution } };
            ExportStages.Report(progress, 78, "EXPORT_PROGRESS_MAPPING");
            JObject document = new JObject { { "schema_version", "cmm1.2" },
                { "metadata", new JObject { { "origin", new JObject { { "game", "cs1" }, { "exporter", "CSLModernMap" }, { "source_name", snapshot.City } } },
                    { "exported_at", snapshot.Generated }, { "crs", "world-meters-y-up; rows=north" },
                    { "counters", new JObject { { "nodes", nodes.Count }, { "networks", networks.Count }, { "buildings", buildings.Count }, { "footprints", footprintCount } } } } },
                { "sea_level", snapshot.SeaLevel }, { "terrain", terrain },
                { "nodes", nodes }, { "networks", networks }, { "buildings", buildings }, { "districts", districts },
                { "transit_lines", lines }, { "stops", stops }, { "routes", routes }, { "forests", new JArray() }, { "procedural_objects", objects },
                { "derived", new JObject() }, { "issues", issues }, { "extensions", extensions } };
            if (terrain.Count == 0)
            { document.Remove("terrain"); document.Remove("sea_level"); }
            if (snapshot.Traffic != null) document["traffic"] = snapshot.Traffic;
            ExportStages.Report(progress, 80, "EXPORT_PROGRESS_WRITING");
            return document;
        }
        private static void AddChild(Dictionary<int, HashSet<int>> children, int parent, int child)
        { HashSet<int> ids; if (!children.TryGetValue(parent, out ids)) { ids = new HashSet<int>(); children.Add(parent, ids); } ids.Add(child); }
        private static JObject Issue(string code, string message, int? id, string kind = "network", string severity = "warn")
        { return new JObject { { "severity", severity }, { "code", code }, { "message", message }, { "refs", id.HasValue ? new JArray(new JObject { { "kind", kind }, { "id", id.Value } }) : new JArray() } }; }
    }
}
