using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using ColossalFramework;
using ColossalFramework.Math;
using CSLModernMap.Export;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine;
using Debug = UnityEngine.Debug;
using TrafficNs = global::CSLModernMap.Traffic;

namespace CSLModernMap.Exporter
{
    /// <summary>
    /// 地图导出器：从游戏各管理器采集完整快照，映射并写入原生 CMM。
    ///
    /// 本模块改编自 CSLMapView 4.4.7（Cities: Skylines 社区模组，原作者 kkshoko）。
    /// 沿用内容采集 DTO，生产导出不经过 XML 序列化。
    /// 来源：https://steamcommunity.com/sharedfiles/filedetails/?id=845665815
    /// </summary>
    public class CSLModernMapExporter
    {
        // 忽略的线段类别（正则）
        private static readonly string[] IGNORE_SEGMENT_ITEM_CLASS =
        {
            "^(Ship|Airplane) Path$",
            "^Water Pipe$",
            "^Transport Connection$"
        };

        // 忽略的建筑类别（正则）
        private static readonly string[] IGNORE_BUILDING_ITEM_CLASS =
        {
            "^Water Pipe$",
            "^Electricity Wire$",
            "^Highway$",
            "^Train Track$",
            "^Pedestrian Path$",
            "^.* Road$",
            "^Monorail Track$"
        };

        // 忽略的建筑名（正则）
        private static readonly string[] IGNORE_BUILDING_NAME =
        {
            "^Cable Car Pylon.*"
        };

        public const int TERRAIN_RESOLUTION = CSLExportXML.TERRAIN_RESOLUTION;

        // 状态标志位常量（对应游戏枚举位值）
        private const int FLAG_CREATED = 1;               // NetNode/NetSegment/Building/District Created
        private const int FLAG_ON_GROUND = 16384;         // NetNode.OnGround
        private const int FLAG_UNDERGROUND = 524288;      // NetNode.Underground
        private const int FLAG_SEGMENT_CUSTOM_NAME = 134217728; // NetSegment.CustomName
        private const int FLAG_BUILDING_CUSTOM_NAME = 8;  // Building.CustomName

        private readonly Dictionary<int, XMLNode> _nodeDict = new Dictionary<int, XMLNode>();

        /// <summary>输出目录。</summary>
        public string TargetDirectory { get; set; }

        /// <summary>
        /// 共享时间戳（可选）。
        /// 设置后将使用该时间戳而非 DateTime.Now，
        /// 用于地图导出与交通快照导出使用相同时间戳，便于外部程序自动配对。
        /// </summary>
        public DateTime? SharedTimestamp { get; set; }

        internal MapSnapshot CapturedSnapshot { get; private set; }
        internal ExportSummary Summary { get; private set; }
        internal Dictionary<string, byte[]> SatelliteLayers;
        internal int SatelliteOutputSize;

        internal string WriteSnapshot(MapSnapshot snapshot, ExportProgress progress)
        {
            ExportStages.Report(progress, 40, "EXPORT_PROGRESS_SURFACES");
            RoadGeometry.BuildFootprints(snapshot, progress);
            snapshot.Surfaces = null;
            ExportStages.Report(progress, 60, "EXPORT_PROGRESS_MAPPING");
            var document = CmmMapper.Map(snapshot, progress);
            StringBuilder warnings = new StringBuilder();
            StringBuilder information = new StringBuilder();
            foreach (JToken issue in (JArray)document["issues"])
                (ExportSummary.IsWarning(issue) ? warnings : information).AppendLine((string)issue["code"] + ": " + (string)issue["message"]);
            if (information.Length > 0) Debug.Log("[CSLModernMap] Export information:\n" + information);
            if (warnings.Length > 0) Debug.LogWarning("[CSLModernMap] Export warnings:\n" + warnings);
            string fileName = SanitizeFileName(snapshot.City);
            fileName += SharedTimestamp.Value.ToString("-yyyyMMdd-HHmmss", CultureInfo.InvariantCulture);
            string path = Path.Combine(TargetDirectory, fileName + ".cmm");
            string result = CmmWriter.Write(document, path, progress, SatelliteLayers, SatelliteOutputSize, snapshot.Trees);
            Summary = ExportSummary.FromDocument(document, result, SharedTimestamp.Value);
            Debug.Log("[CSLModernMap] Native CMM exported: " + result);
            return result;
        }

        internal IEnumerator CaptureSteps(bool simulationPaused, ExportProgress progress)
        {
            string cityName = Singleton<SimulationManager>.instance.m_metaData.m_CityName;
            NetManager netManager = Singleton<NetManager>.instance;
            TerrainManager terrainManager = Singleton<TerrainManager>.instance;
            BuildingManager buildingManager = Singleton<BuildingManager>.instance;
            DistrictManager districtManager = Singleton<DistrictManager>.instance;
            TransportManager transportManager = Singleton<TransportManager>.instance;
            PathManager pathManager = Singleton<PathManager>.instance;

            _nodeDict.Clear();

            DateTime sharedTs = SharedTimestamp ?? DateTime.Now;
            SharedTimestamp = sharedTs;

            bool hundredTilesEnabled = AlgernonCommons.AssemblyUtils.GetEnabledAssembly("HundredTiles.Runtime") != null;
            int terrainPatches = terrainManager.m_patches == null ? 0 : terrainManager.m_patches.Length;
            MapSnapshot xml = MapSnapshot.ForCity(hundredTilesEnabled, terrainPatches);
            xml.Population = districtManager.m_districts.m_buffer[0].m_populationData.m_finalCount;
            xml.SimulationPaused = simulationPaused;
            xml.FileVersion = CSLExportXML.CURRENT_VERSION;
            xml.City = string.IsNullOrEmpty(cityName) ? "Unknown" : cityName;
            xml.Generated = sharedTs.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture);
            ExportStages.Report(progress, 2, "EXPORT_PROGRESS_NODES"); yield return null;
            IEnumerator nodes = ExportNodes(xml, netManager, progress);
            while (AdvanceLayer(xml, "Nodes", nodes)) yield return null;
            ExportStages.Report(progress, 6, "EXPORT_PROGRESS_NETWORKS"); yield return null;
            bool tmpeEnabled = AlgernonCommons.AssemblyUtils.GetEnabledAssembly("TrafficManager") != null;
            bool tmpeAvailable = tmpeEnabled && UI.ExportActions.SafeTmpeAvailable();
            IEnumerator segments = ExportSegments(xml, netManager, pathManager, progress, tmpeEnabled);
            while (AdvanceLayer(xml, "Networks", segments)) yield return null;
            ExportStages.Report(progress, 17, "EXPORT_PROGRESS_CORNERS"); yield return null;
            CaptureLayer(xml, "Road surfaces", delegate { xml.Surfaces = RoadGeometry.CaptureSurfaces(xml, netManager); });
            ExportStages.Report(progress, 20, "EXPORT_PROGRESS_TERRAIN"); yield return null;
            CaptureLayer(xml, "Terrain and water", delegate { ExportTerrain(xml, terrainManager); });
            ExportStages.Report(progress, 24, "EXPORT_PROGRESS_BUILDINGS"); yield return null;
            CaptureLayer(xml, "Buildings", delegate { ExportBuildings(xml, buildingManager, districtManager); });
            ExportStages.Report(progress, 28, "EXPORT_PROGRESS_AREAS"); yield return null;
            CaptureLayer(xml, "Districts", delegate { ExportDistricts(xml, districtManager); });
            CaptureLayer(xml, "District grid", delegate { ExportDistrictGrid(xml, districtManager); });
            if (SteamHelper.IsDLCOwned((SteamHelper.DLC)715191))
            {
                CaptureLayer(xml, "Parks", delegate { ExportParks(xml, districtManager); });
                CaptureLayer(xml, "Park grid", delegate { ExportParkGrid(xml, districtManager); });
            }
            ExportStages.Report(progress, 32, "EXPORT_PROGRESS_TRANSIT"); yield return null;
            CaptureLayer(xml, "Transport lines", delegate { ExportTransports(xml, transportManager, netManager.m_nodes.m_buffer); });
            ExportStages.Report(progress, 34, "EXPORT_PROGRESS_TREES"); yield return null;
            IEnumerator trees = TreeCapture.Capture(xml, progress);
            while (AdvanceLayer(xml, "Trees", trees)) yield return null;
            if (tmpeAvailable)
            {
                ExportStages.Report(progress, 38, "EXPORT_PROGRESS_TRAFFIC");
                yield return null;
                try
                {
                    var traffic = new TrafficNs.TrafficSnapshotExporter();
                    traffic.RoadGeometry = new Dictionary<int, List<XMLVector3>>();
                    foreach (XMLSegment segment in xml.SegmentList) traffic.RoadGeometry.Add(segment.Id, segment.Points);
                    traffic.SharedTimestamp = sharedTs;
                    traffic.SimulationPausedOverride = simulationPaused;
                    xml.TrafficSnapshotJson = traffic.ExportToJson();
                    if (xml.TrafficSnapshotJson == null)
                        xml.TrafficWarning = AlgernonCommons.Translation.Translations.Translate("TRAFFIC_NO_SAMPLES");
                }
                catch (Exception ex)
                {
                    xml.TrafficWarning = "Traffic snapshot omitted: " + ex.Message;
                }
            }
            else if (tmpeEnabled)
            {
                xml.TrafficWarning = AlgernonCommons.Translation.Translations.Translate("TRAFFIC_NO_SAMPLES");
            }

            CapturedSnapshot = xml;
        }


        private delegate void CaptureAction();

        private static void CaptureLayer(MapSnapshot snapshot, string layer, CaptureAction capture)
        {
            try { capture(); }
            catch (Exception ex) { Warn(snapshot, layer + " capture stopped; remaining content omitted", ex); }
        }

        private static bool AdvanceLayer(MapSnapshot snapshot, string layer, IEnumerator capture)
        {
            try { return capture.MoveNext(); }
            catch (Exception ex)
            {
                Warn(snapshot, layer + " capture stopped; remaining content omitted", ex);
                return false;
            }
        }

        private static void Warn(MapSnapshot snapshot, string context, Exception error)
        {
            string message = context + ": " + error.GetType().Name + ": " + error.Message;
            snapshot.Problems.Add(message);
        }

        private IEnumerator ExportNodes(MapSnapshot xml, NetManager netManager, ExportProgress progress)
        {
            NetNode[] buffer = netManager.m_nodes.m_buffer;
            Stopwatch slice = Stopwatch.StartNew();
            for (int i = 0; i < buffer.Length; i++)
            {
                if ((i & 255) == 0 && slice.ElapsedMilliseconds >= 8)
                { ExportStages.Report(progress, 2 + 4 * i / buffer.Length, "EXPORT_PROGRESS_NODES"); yield return null; slice.Reset(); slice.Start(); }
                NetNode node = buffer[i];
                if (HasFlag((int)node.m_flags, FLAG_CREATED))
                {
                    try
                    {
                        XMLNode xn = new XMLNode();
                        xn.Id = i;
                        xn.Position = ToXML(node.m_position);
                        xn.UnderGround = HasFlag((int)node.m_flags, FLAG_UNDERGROUND);
                        xn.OnGround = HasFlag((int)node.m_flags, FLAG_ON_GROUND);
                        xn.Outside = (node.m_flags & NetNode.Flags.Outside) != 0;
                        NetInfo info = node.Info;
                        if (info == null) xml.Information.Add("Node " + i + " service omitted: network prefab missing; position and connectivity retained.");
                        else xn.SubService = info.GetSubService().ToString();
                        xml.NodeList.Add(xn);
                        _nodeDict.Add(i, xn);
                    }
                    catch (Exception ex) { Warn(xml, "Node " + i + " omitted; connected segments will be omitted", ex); }
                }
            }
        }


        private IEnumerator ExportSegments(MapSnapshot xml, NetManager netManager, PathManager pathManager, ExportProgress progress, bool tmpeEnabled)
        {
            NetNode[] nodes = netManager.m_nodes.m_buffer;
            NetSegment[] buffer = netManager.m_segments.m_buffer;
            Stopwatch slice = Stopwatch.StartNew();

            for (int i = 0; i < buffer.Length; i++)
            {
                if ((i & 255) == 0 && slice.ElapsedMilliseconds >= 8)
                { ExportStages.Report(progress, 6 + 11 * i / buffer.Length, "EXPORT_PROGRESS_NETWORKS"); yield return null; slice.Reset(); slice.Start(); }
                NetSegment seg = buffer[i];
                if (!HasFlag((int)seg.m_flags, FLAG_CREATED))
                {
                    continue;
                }
                try
                {
                    NetInfo info = seg.Info;
                    if (MatchesAny(IGNORE_SEGMENT_ITEM_CLASS, info.m_class.name))
                    {
                        continue;
                    }

                    XMLNode startNode;
                    XMLNode endNode;
                    if (!_nodeDict.TryGetValue(seg.m_startNode, out startNode) ||
                        !_nodeDict.TryGetValue(seg.m_endNode, out endNode))
                    {
                        xml.Problems.Add("Segment " + i + " omitted: missing endpoint " + seg.m_startNode + " or " + seg.m_endNode);
                        continue;
                    }

                    XMLSegment xs = new XMLSegment();
                    xs.Id = i;
                    xs.BuildIndex = seg.m_buildIndex;
                    xs.GrowthInitial = (seg.m_flags & NetSegment.Flags.Original) != 0 ||
                        startNode.Outside || endNode.Outside;
                    xs.StartNodeId = seg.m_startNode;
                    xs.EndNodeId = seg.m_endNode;
                    xs.Name = info.name;
                    xs.ItemClass = info.m_class.name;
                    if (HasFlag((int)seg.m_flags, FLAG_SEGMENT_CUSTOM_NAME))
                    {
                        InstanceID instanceId = default(InstanceID);
                        instanceId.NetSegment = (ushort)i;
                        xs.CustomName = Singleton<InstanceManager>.instance.GetName(instanceId);
                    }
                    else if (info.m_netAI is RoadAI)
                    {
                        xs.GameName = netManager.GetSegmentName((ushort)i);
                    }
                    xs.Width = info.m_halfWidth * 2f;

                    xs.Points = RoadGeometry.Centerline(seg, nodes);
                    NetworkFacts facts = RoadGeometry.Facts(seg, startNode, endNode, tmpeEnabled, netManager.m_lanes.m_buffer);
                    // The global pathfinder wait can block the main capture coroutine while the
                    // simulation thread is held. Read only the already assigned chain and fall
                    // back to STOP_DIRECT geometry when it is unavailable.
                    if (seg.m_path != 0)
                    {
                        try
                        {
                            XMLPathUnit pathUnit = new XMLPathUnit();
                            pathUnit.Id = seg.m_path;
                            AddPathPositions(seg.m_path, pathManager, pathUnit);
                            xs.PathUnit = pathUnit;
                        }
                        catch (Exception ex) { Warn(xml, "Segment " + i + " path " + seg.m_path + " omitted; segment geometry retained", ex); }
                    }

                    xml.Networks.Add(i, facts);
                    xml.SegmentList.Add(xs);
                }
                catch (Exception ex) { Warn(xml, "Segment " + i + " omitted", ex); }

            }



        }

        private static void AddPathPositions(uint first, PathManager pathManager, XMLPathUnit xmlPath)
        {
            uint id = first;
            HashSet<uint> visited = new HashSet<uint>();
            while (id != 0)
            {
                if (id >= pathManager.m_pathUnits.m_buffer.Length || !visited.Add(id))
                    throw new InvalidDataException("Invalid path unit chain at " + id);
                PathUnit unit = pathManager.m_pathUnits.m_buffer[id];
                for (int j = 0; j < unit.m_positionCount; j++)
                {
                    xmlPath.SegmentIdList.Add(unit.GetPosition(j).m_segment);
                }
                id = unit.m_nextPathUnit;
            }
        }


        private void ExportTerrain(MapSnapshot xml, TerrainManager terrainManager)
        {
            xml.SeaLevel = terrainManager.WaterSimulation.m_currentSeaLevel;
            ushort[] rawHeights = terrainManager.RawHeights2;
            ushort[] blockHeights = terrainManager.BlockHeights;
            var waterCells = terrainManager.WaterSimulation.BeginRead();
            try
            {
                xml.CaptureTerrain(rawHeights, blockHeights, waterCells);
            }
            finally
            {
                terrainManager.WaterSimulation.EndRead();
            }
        }


        private void ExportBuildings(MapSnapshot xml, BuildingManager buildingManager, DistrictManager districtManager)
        {
            Building[] buffer = buildingManager.m_buildings.m_buffer;
            for (int i = 0; i < buffer.Length; i++)
            {
                Building building = buffer[i];
                if (!HasFlag((int)building.m_flags, FLAG_CREATED))
                {
                    continue;
                }
                try
                {
                    BuildingInfo info = building.Info;
                    if (MatchesAny(IGNORE_BUILDING_ITEM_CLASS, info.m_class.name) ||
                        MatchesAny(IGNORE_BUILDING_NAME, info.name))
                    {
                        continue;
                    }

                    int width = building.Width;
                    int length = building.Length;
                    Vector3 position = building.m_position;
                    Vector3 dir = new Vector3(Mathf.Cos(building.m_angle), 0f, Mathf.Sin(building.m_angle)) * 8f;
                    Vector3 normal = new Vector3(dir.z, 0f, -dir.x);

                    XMLBuilding xb = new XMLBuilding();
                    xb.Id = i;
                    xb.DistrictId = districtManager.GetDistrict(position);
                    xb.AccessSegmentId = building.m_accessSegment;
                    xb.BuildIndex = building.m_buildIndex;
                    xb.GrowthInitial = (building.m_flags & Building.Flags.Original) != 0;
                    try { xb.ParkId = GetBuildingArea((ushort)i, ref building, info.m_buildingAI, districtManager); }
                    catch (Exception) { xb.ParkId = 0; }
                    xb.Name = info.name;
                    var generated = info.m_generatedInfo;
                    float height, elevation;
                    if (generated != null && BuildingHeight.TryMeasure(
                        generated.m_min.y, generated.m_max.y, position.y, out height, out elevation))
                    {
                        xb.HeightMeters = height;
                        xb.BaseElevationMeters = elevation;
                    }
                    xb.Points.Add(ToXML(position - width / 2f * dir - length / 2f * normal));
                    xb.Points.Add(ToXML(position + width / 2f * dir - length / 2f * normal));
                    xb.Points.Add(ToXML(position + width / 2f * dir + length / 2f * normal));
                    xb.Points.Add(ToXML(position - width / 2f * dir + length / 2f * normal));

                    string renderedName = buildingManager.GetBuildingName((ushort)i, info.m_instanceID);
                    if (HasFlag((int)building.m_flags, FLAG_BUILDING_CUSTOM_NAME))
                    {
                        xb.MyName = renderedName;
                    }
                    else if (!String.IsNullOrEmpty(renderedName))
                    {
                        xb.DisplayName = renderedName;
                    }
                    ItemClass.Service service = info.GetService();
                    xb.Service = service.ToString();
                    xb.GrowthKind = info.m_buildingAI is PrivateBuildingAI ? "zoned" : "placed";
                    if (xb.GrowthKind == "zoned")
                    {
                        switch (service)
                        {
                            case ItemClass.Service.Residential: xb.GrowthUse = "residential"; break;
                            case ItemClass.Service.Commercial: xb.GrowthUse = "commercial"; break;
                            case ItemClass.Service.Industrial: xb.GrowthUse = "industrial"; break;
                            case ItemClass.Service.Office: xb.GrowthUse = "office"; break;
                        }
                    }
                    xb.SubService = info.GetSubService().ToString();
                    xb.ItemClass = info.m_class.name;
                    try { ReadBuildingCategory(xb, info); }
                    catch (Exception ex) { xml.Information.Add("Building " + i + " category label omitted; building retained: " + ex.GetType().Name + ": " + ex.Message); }

                    if (building.m_subBuilding != 0)
                    {
                        xb.SubBuildingId = building.m_subBuilding.ToString();
                    }
                    if (building.m_parentBuilding != 0)
                    {
                        xb.ParentBuildingId = building.m_parentBuilding.ToString();
                    }
                    xml.BuildingList.Add(xb);
                }
                catch (Exception ex) { Warn(xml, "Building " + i + " omitted", ex); }
            }
        }


        private static byte GetBuildingArea(ushort buildingId, ref Building building, BuildingAI ai, DistrictManager districts)
        {
            var campus = ai as CampusBuildingAI;
            if (campus != null)
                return campus.GetArea(buildingId, ref building);

            var airport = ai as AirportBuildingAI;
            if (airport != null)
                return airport.GetArea(buildingId, ref building);

            var airportGate = ai as AirportGateAI;
            if (airportGate != null)
                return airportGate.GetArea(buildingId, ref building);

            var cargoGate = ai as AirportCargoGateAI;
            if (cargoGate != null)
                return cargoGate.GetArea(buildingId, ref building);

            if (ai is ParkBuildingAI || ai is ParkGateAI || ai is MainCampusBuildingAI || ai is IndustryBuildingAI)
                return districts.GetPark(building.m_position);

            return 0;
        }


        private static void ReadBuildingCategory(XMLBuilding building, BuildingInfo info)
        {
            var zone = info.m_class.GetZone();
            string key = zone == ItemClass.Zone.None ? info.gameObject.name : zone.ToString();
            string table = zone == ItemClass.Zone.None ? "BUILDING_TITLE" : "ZONEDBUILDING_TITLE";
            // 与游戏分区建筑信息面板使用相同的专精分类键。
            switch (building.SubService)
            {
                case "CommercialTourist": key = "CommercialTourism"; break;
                case "CommercialLeisure":
                case "CommercialEco":
                case "CommercialWallToWall":
                case "ResidentialWallToWall":
                case "OfficeHightech":
                case "OfficeWallToWall":
                case "OfficeFinancial": key = building.SubService; break;
            }
            building.CategoryId = table + "[" + key + "]";
            building.CategoryLocale = ColossalFramework.Globalization.LocaleManager.instance.language;
            building.CategoryName = ColossalFramework.Globalization.Locale.Exists(table, key)
                ? ColossalFramework.Globalization.Locale.Get(table, key) : "";
        }


        private void ExportDistricts(MapSnapshot xml, DistrictManager districtManager)
        {
            District[] buffer = districtManager.m_districts.m_buffer;
            for (int i = 0; i < buffer.Length; i++)
            {
                District district = buffer[i];
                if (HasFlag((int)district.m_flags, FLAG_CREATED))
                {
                    try
                    {
                        XMLDistrict xd = new XMLDistrict();
                        xd.Id = i;
                        xd.Name = districtManager.GetDistrictName(i);
                        // 专精类型 = 区划策略位标志（如 IndustrialFarming/Ore/Oil/Forestry、
                        // CommercialHigh、OfficeHightech…；None=普通区划）
                        xd.Type = district.m_specializationPolicies.ToString();
                        xd.Position = ToXML(district.m_nameLocation);
                        xml.DistrictList.Add(xd);
                    }
                    catch (Exception ex) { Warn(xml, "District " + i + " omitted", ex); }
                }
            }
        }

        // 注意：通用网格导出的回调**不能用 System.Func<,>/Action<>**——
        // 它们是 .NET 4.0 API（在 .NET 4 里位于 mscorlib 4.0.0.0），而 CS1 运行在
        // .NET 3.5（mscorlib 2.0.0.0，Func<>/Action<> 在 System.Core.dll）。
        // build.cmd 用 csc 4.0 编译会把它们绑定到 mscorlib 4.0.0.0，游戏加载时抛
        // TypeLoadException: Could not load type 'System.Func`2' from 'mscorlib, Version=4.0.0.0'。
        // 一律改用自定义委托（.NET 3.5 完全支持 delegate）。
        private delegate byte ZoneSampler(Vector3 pos);

        private void ExportDistrictGrid(MapSnapshot xml, DistrictManager districtManager)
        {
            CaptureDistrictGrid(xml, districtManager.m_districtGrid, districtManager.SampleDistrict);
        }

        private void CaptureDistrictGrid(MapSnapshot xml, Array grid, ZoneSampler sample)
        {
            var rings = new Dictionary<int, JArray>();
            foreach (XMLDistrict district in xml.DistrictList)
                if (district.Id != 0) rings.Add(district.Id, null);

            xml.DistrictCell = SampleZoneOutlines(xml, "district", grid, sample, rings);
            xml.DistrictRings = rings;
        }

        private void ExportParkGrid(MapSnapshot xml, DistrictManager manager)
        {
            Array grid = xml.MapTileGrid.IsHundredTiles ? manager.m_parkGrid : manager.m_districtGrid;
            CaptureParkGrid(xml, grid, manager.SamplePark);
        }

        private void CaptureParkGrid(MapSnapshot xml, Array grid, ZoneSampler sample)
        {
            var rings = new Dictionary<int, JArray>();
            foreach (XMLDistrictPark park in xml.ParkList)
                if (park.Id != 0 && park.Type != "None") rings.Add(park.Id, null);

            xml.ParkCell = SampleZoneOutlines(xml, "park", grid, sample, rings);
            xml.ParkRings = rings;
        }

        private static double SampleZoneOutlines(MapSnapshot xml, string context, Array grid,
            ZoneSampler sample, Dictionary<int, JArray> rings)
        {
            int side = ZoneGridSide(xml, context, grid);
            float cell = xml.MapTileGrid.WorldSize / side;
            var zones = new ZoneOutline[256];
            foreach (int id in rings.Keys) zones[id] = new ZoneOutline(side);
            var previous = new ZoneOutline[side];
            // The sentinel column and row close regions that meet the map edge.
            for (int row = 0; row <= side; row++)
            {
                float z = xml.MapTileGrid.OriginZ + (row + 0.5f) * cell;
                ZoneOutline left = null;
                for (int col = 0; col <= side; col++)
                {
                    ZoneOutline current = null;
                    if (row < side && col < side)
                    {
                        float x = xml.MapTileGrid.OriginX + (col + 0.5f) * cell;
                        current = zones[sample(new Vector3(x, 0f, z))];
                    }
                    if (current != left)
                    {
                        if (left != null) left.Add(col, row, 1);
                        if (current != null) current.Add(col, row + 1, 3);
                    }
                    if (col < side && current != previous[col])
                    {
                        if (previous[col] != null) previous[col].Add(col + 1, row, 2);
                        if (current != null) current.Add(col, row, 0);
                        previous[col] = current;
                    }
                    left = current;
                }
            }
            bool any = false;
            foreach (int id in new List<int>(rings.Keys))
            {
                rings[id] = zones[id].Trace();
                any |= rings[id].Count > 0;
            }
            return any ? Math.Round((double)cell, 1) : 0;
        }

        private static int ZoneGridSide(MapSnapshot xml, string context, Array grid)
        {
            if (grid == null || grid.Length == 0)
            {
                throw new InvalidOperationException("grid is empty");
            }
            int n = (int)Math.Round(Math.Sqrt(grid.Length));
            if (n <= 1 || n * n != grid.Length)
            {
                throw new InvalidOperationException("invalid grid length: " + grid.Length);
            }
            if (xml.MapTileGrid.IsHundredTiles && n != 1000)
                throw new InvalidDataException("HundredTiles expected a 1000x1000 " + context + " grid, got " + n + "x" + n);
            return n;
        }

        private void ExportParks(MapSnapshot xml, DistrictManager districtManager)
        {
            DistrictPark[] buffer = districtManager.m_parks.m_buffer;
            for (int i = 0; i < buffer.Length; i++)
            {
                DistrictPark park = buffer[i];
                if (HasFlag((int)park.m_flags, FLAG_CREATED))
                {
                    try
                    {
                        XMLDistrictPark xp = new XMLDistrictPark();
                        xp.Id = i;
                        xp.MainBuildingId = park.m_mainGate;
                        xp.Name = districtManager.GetParkName(i);
                        xp.Position = ToXML(park.m_nameLocation);
                        xp.Type = park.m_parkType.ToString();
                        xml.ParkList.Add(xp);
                    }
                    catch (Exception ex) { Warn(xml, "Park " + i + " omitted", ex); }
                }
            }
        }


        private void ExportTransports(MapSnapshot xml, TransportManager transportManager, NetNode[] nodes)
        {
            TransportLine[] buffer = transportManager.m_lines.m_buffer;
            for (int i = 0; i < buffer.Length; i++)
            {
                TransportLine line = buffer[i];
                if ((line.m_flags & TransportLine.Flags.Created) == 0 ||
                    (line.m_flags & TransportLine.Flags.Temporary) != 0)
                {
                    continue;
                }
                try
                {
                    XMLTransport xt = new XMLTransport();
                    xt.Id = i;
                    xt.Name = transportManager.GetLineName((ushort)i);
                    xt.TransportType = line.Info.m_transportType.ToString();
                    Color32 color = (Color32)line.GetColor();
                    xt.UserColor = new XMLColor(color.a, color.r, color.g, color.b);

                    ushort first = line.m_stops;
                    ushort stop = first;
                    var visited = new HashSet<ushort>();
                    while (stop != 0)
                    {
                        if (!visited.Add(stop))
                            throw new InvalidDataException("Stop chain repeats before returning to its first stop: " + stop);
                        NetNode node = nodes[stop];
                        if ((node.m_flags & NetNode.Flags.Created) == 0)
                            throw new InvalidDataException("Stop chain refers to an unused node: " + stop);
                        xt.Stops.Add(new XMLNode {
                            Id = stop, Position = ToXML(node.m_position),
                            OnGround = HasFlag((int)node.m_flags, FLAG_ON_GROUND),
                            UnderGround = HasFlag((int)node.m_flags, FLAG_UNDERGROUND)
                        });
                        stop = TransportLine.GetNextStop(stop);
                        if (stop == first)
                        {
                            xt.IsClosed = true;
                            break;
                        }
                    }
                    xml.TransportList.Add(xt);
                }
                catch (Exception ex) { Warn(xml, "Transport line " + i + " omitted", ex); }
            }
        }


        private static string SanitizeFileName(string cityName)
        {
            char[] invalid = Path.GetInvalidFileNameChars();
            char[] chars = cityName.ToCharArray();
            for (int i = 0; i < chars.Length; i++)
            {
                for (int j = 0; j < invalid.Length; j++)
                {
                    if (chars[i] == invalid[j])
                    {
                        chars[i] = '_';
                        break;
                    }
                }
            }
            return new string(chars);
        }


        private static bool HasFlag(int flags, int flag)
        {
            return (flags & flag) != 0;
        }

        private static bool MatchesAny(string[] patterns, string input)
        {
            if (input == null)
            {
                return false;
            }
            for (int i = 0; i < patterns.Length; i++)
            {
                if (Regex.IsMatch(input, patterns[i]))
                {
                    return true;
                }
            }
            return false;
        }

        private static XMLVector3 ToXML(Vector3 v)
        {
            if (float.IsNaN(v.x) || float.IsNaN(v.y) || float.IsNaN(v.z)
                || float.IsInfinity(v.x) || float.IsInfinity(v.y) || float.IsInfinity(v.z))
                throw new InvalidDataException("Non-finite object position");
            return new XMLVector3(v.x, v.y, v.z);
        }
    }
}
