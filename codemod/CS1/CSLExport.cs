using System;
using System.Collections.Generic;
using System.Xml.Serialization;

namespace CSLModernMap.Export
{
    public class XMLMapTileGrid
    {
        internal static XMLMapTileGrid ForCity(bool hundredTilesEnabled, int terrainPatches)
        {
            int side = hundredTilesEnabled && terrainPatches == 100 ? 10 : 9;
            return new XMLMapTileGrid { Columns = side, Rows = side, TileSize = 1920, OriginX = -8640, OriginZ = -8640 };
        }

        internal bool IsHundredTiles { get { return Columns == 10 && Rows == 10; } }
        internal float WorldSize { get { return Columns * TileSize; } }
        internal int TerrainResolution { get { return IsHundredTiles ? 1201 : CSLExportXML.TERRAIN_RESOLUTION; } }
        internal double TerrainCell { get { return IsHundredTiles ? 16.0 : (double)WorldSize / TerrainResolution; } }
        // CMM stores the outer edge of the first pixel. HundredTiles samples both map endpoints.
        internal double TerrainOriginX { get { return IsHundredTiles ? OriginX - TerrainCell / 2 : OriginX; } }
        internal double TerrainOriginZ { get { return IsHundredTiles ? OriginZ - TerrainCell / 2 : OriginZ; } }

        [XmlAttribute("columns")] public int Columns { get; set; }
        [XmlAttribute("rows")] public int Rows { get; set; }
        [XmlAttribute("tileSize")] public float TileSize { get; set; }
        [XmlAttribute("originX")] public float OriginX { get; set; }
        [XmlAttribute("originZ")] public float OriginZ { get; set; }
    }

    /// <summary>CSL 地图导出 XML 数据模型（与 CSLMapView 4.x 格式兼容）。</summary>
    [XmlRoot("CSLExportXML")]
    public class CSLExportXML
    {
        public const string CURRENT_VERSION = "4.1";
        public const int TERRAIN_RESOLUTION = 1081;

        [XmlAttribute("version")]
        public string FileVersion { get; set; }

        [XmlElement("City")]
        public string City { get; set; }

        [XmlElement("Generated")]
        public string Generated { get; set; }

        [XmlElement("SeaLevel")]
        public float SeaLevel { get; set; }

        // Full city grid, independent of purchased areas and unlock mods.
        [XmlElement("MapTileGrid")]
        public XMLMapTileGrid MapTileGrid { get; set; }

        [XmlArray("Nodes")]
        [XmlArrayItem("Node")]
        public List<XMLNode> NodeList { get; set; }

        [XmlArray("Segments")]
        [XmlArrayItem("Seg")]
        public List<XMLSegment> SegmentList { get; set; }

        [XmlArray("Terrains")]
        [XmlArrayItem("Ter")]
        public List<string> TerrainLines { get; set; }

        [XmlArray("Buildings")]
        [XmlArrayItem("Buil")]
        public List<XMLBuilding> BuildingList { get; set; }

        [XmlArray("Districts")]
        [XmlArrayItem("Dist")]
        public List<XMLDistrict> DistrictList { get; set; }

        [XmlArray("Parks")]
        [XmlArrayItem("Park")]
        public List<XMLDistrictPark> ParkList { get; set; }

        [XmlArray("Transports")]
        [XmlArrayItem("Trans")]
        public List<XMLTransport> TransportList { get; set; }

        [XmlArray("Forests")]
        [XmlArrayItem("Forest")]
        public List<string> ForestList { get; set; }

        /// <summary>
        /// 区划网格（行政区划边界数据，v6.5+）。
        /// 格式：紧凑文本 "cell=96;x,z,id;x,z,id;..."，
        /// 每项为一个区划采样格点（世界坐标 x,z + 区划 id，id 与 DistrictList 的 Id 对应）。
        /// 值为 null / 空时 XmlSerializer 跳过该节点，保持与旧版 .mmap 100% 兼容。
        /// </summary>
        [XmlElement("DistrictGrid")]
        public string DistrictGrid
        {
            get { return _districtGrid; }
            set { _districtGrid = string.IsNullOrEmpty(value) ? null : value; }
        }
        private string _districtGrid;

        /// <summary>
        /// 功能区网格（公园区/产业区边界数据，v6.5+）。
        /// 格式同 DistrictGrid："cell=96;x,z,id;x,z,id;..."，
        /// id 与 Parks / Park 的 id 属性对应。
        /// 值为 null / 空时 XmlSerializer 跳过该节点，保持与旧版 .mmap 100% 兼容。
        /// </summary>
        [XmlElement("ParkGrid")]
        public string ParkGrid
        {
            get { return _parkGrid; }
            set { _parkGrid = string.IsNullOrEmpty(value) ? null : value; }
        }
        private string _parkGrid;

        /// <summary>
        /// 内嵌交通快照 JSON（紧凑字符串）。
        /// 写 XML 时由 XmlSerializer 自动将 &amp; &lt; &gt; ' " 转义为实体，
        /// Python ElementTree 读取时 .text 会自动解转义，无需额外处理。
        /// 值为 null / 空时 XmlSerializer 跳过该节点，保持与旧版 .mmap 100% 兼容。
        /// </summary>
        [XmlElement("TrafficSnapshotJson")]
        public string TrafficSnapshotJson
        {
            get { return _trafficSnapshotJson; }
            set { _trafficSnapshotJson = string.IsNullOrEmpty(value) ? null : value; }
        }
        private string _trafficSnapshotJson;

        public CSLExportXML()
        {
            NodeList = new List<XMLNode>();
            SegmentList = new List<XMLSegment>();
            TerrainLines = new List<string>();
            BuildingList = new List<XMLBuilding>();
            DistrictList = new List<XMLDistrict>();
            ParkList = new List<XMLDistrictPark>();
            TransportList = new List<XMLTransport>();
            ForestList = new List<string>();
        }
    }

    public class XMLNode
    {
        internal bool Outside { get; set; }

        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("ug")]
        public bool UnderGround { get; set; }

        [XmlAttribute("og")]
        public bool OnGround { get; set; }

        [XmlAttribute("subsrv")]
        public string SubService { get; set; }

        [XmlElement("Pos")]
        public XMLVector3 Position { get; set; }
    }

    public class XMLSegment
    {
        [XmlIgnore] public uint? BuildIndex { get; set; }
        [XmlIgnore] public bool GrowthInitial { get; set; }
        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("sn")]
        public int StartNodeId { get; set; }

        [XmlAttribute("en")]
        public int EndNodeId { get; set; }

        [XmlAttribute("icls")]
        public string ItemClass { get; set; }

        [XmlAttribute("width")]
        public float Width { get; set; }

        [XmlElement("Name")]
        public string Name { get; set; }

        [XmlElement("CustomName")]
        public string CustomName { get; set; }

        [XmlElement("GameName")]
        public string GameName { get; set; }

        [XmlArray("Points")]
        [XmlArrayItem("P")]
        public List<XMLVector3> Points { get; set; }

        [XmlElement("Path")]
        public XMLPathUnit PathUnit { get; set; }

        public XMLSegment()
        {
            Points = new List<XMLVector3>();
        }
    }

    public class XMLBuilding
    {
        [XmlIgnore] public int DistrictId { get; set; }
        [XmlIgnore] public int AccessSegmentId { get; set; }
        [XmlIgnore] public uint? BuildIndex { get; set; }
        [XmlIgnore] public bool GrowthInitial { get; set; }
        [XmlIgnore]
        public float? HeightMeters { get; set; }

        [XmlIgnore]
        public float? BaseElevationMeters { get; set; }

        [XmlAttribute("park_id")]
        public int ParkId { get; set; }

        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("name")]
        public string Name { get; set; }

        [XmlAttribute("myname")]
        public string MyName { get; set; }

        [XmlAttribute("displayname")]
        public string DisplayName { get; set; }

        [XmlAttribute("category_id")]
        public string CategoryId { get; set; }

        [XmlAttribute("category_name")]
        public string CategoryName { get; set; }

        [XmlAttribute("category_locale")]
        public string CategoryLocale { get; set; }

        [XmlAttribute("growth_kind")]
        public string GrowthKind { get; set; }

        [XmlAttribute("growth_use")]
        public string GrowthUse { get; set; }


        [XmlAttribute("srv")]
        public string Service { get; set; }

        [XmlAttribute("subsrv")]
        public string SubService { get; set; }

        [XmlAttribute("subb")]
        public string SubBuildingId { get; set; }

        [XmlAttribute("prntb")]
        public string ParentBuildingId { get; set; }

        [XmlAttribute("icls")]
        public string ItemClass { get; set; }

        [XmlArray("Points")]
        [XmlArrayItem("P")]
        public List<XMLVector3> Points { get; set; }

        public XMLBuilding()
        {
            Points = new List<XMLVector3>();
        }
    }

    public class XMLDistrict
    {
        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("name")]
        public string Name { get; set; }

        /// <summary>专精类型（游戏 District.m_districtType，如 Industrial/Ore/Oil/Forestry/Farming/Commercial/Office…）。</summary>
        [XmlAttribute("type")]
        public string Type { get; set; }

        [XmlElement("P")]
        public XMLVector3 Position { get; set; }
    }

    public class XMLDistrictPark
    {
        [XmlAttribute("main_building_id")]
        public int MainBuildingId { get; set; }

        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("name")]
        public string Name { get; set; }

        [XmlElement("P")]
        public XMLVector3 Position { get; set; }

        [XmlElement("type")]
        public string Type { get; set; }
    }

    public class XMLTransport
    {
        [XmlAttribute("id")]
        public int Id { get; set; }

        [XmlAttribute("name")]
        public string Name { get; set; }

        [XmlAttribute("type")]
        public string TransportType { get; set; }

        [XmlElement("color")]
        public XMLColor UserColor { get; set; }

        [XmlArray("Stops")]
        [XmlArrayItem("Stop")]
        public List<XMLNode> Stops { get; set; }

        [XmlAttribute("closed")]
        public bool IsClosed { get; set; }

        public XMLTransport()
        {
            Stops = new List<XMLNode>();
        }
    }

    public class XMLColor
    {
        [XmlAttribute("a")]
        public byte A { get; set; }

        [XmlAttribute("r")]
        public byte R { get; set; }

        [XmlAttribute("g")]
        public byte G { get; set; }

        [XmlAttribute("b")]
        public byte B { get; set; }

        public XMLColor() { }

        public XMLColor(byte a, byte r, byte g, byte b)
        {
            A = a;
            R = r;
            G = g;
            B = b;
        }
    }

    public class XMLVector3 : IEquatable<XMLVector3>
    {
        [XmlAttribute("x")]
        public float X { get; set; }

        [XmlAttribute("y")]
        public float Y { get; set; }

        [XmlAttribute("z")]
        public float Z { get; set; }

        public XMLVector3() { }

        public XMLVector3(float x, float y, float z)
        {
            X = x;
            Y = y;
            Z = z;
        }

        public bool Equals(XMLVector3 other)
        {
            if (other == null) return false;
            return X == other.X && Y == other.Y && Z == other.Z;
        }

        public override bool Equals(object obj)
        {
            return Equals(obj as XMLVector3);
        }

        public override int GetHashCode()
        {
            return X.GetHashCode() ^ Y.GetHashCode() ^ Z.GetHashCode();
        }
    }

    public class XMLPathUnit
    {
        [XmlAttribute("id")]
        public uint Id { get; set; }

        [XmlArray("Segs")]
        [XmlArrayItem("Sg")]
        public List<int> SegmentIdList { get; set; }

        public XMLPathUnit()
        {
            SegmentIdList = new List<int>();
        }
    }

}
