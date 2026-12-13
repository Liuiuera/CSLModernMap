using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using CSLModernMap.Export;
using Newtonsoft.Json.Linq;

namespace CSLModernMap.Exporter
{
    // Reuse the existing in-memory content DTOs, never serialize/read XML on the
    // native path. All Unity access finishes before CMM mapping and file writing.
    public sealed class MapSnapshot : CSLExportXML
    {
        public MapSnapshot() : this(XMLMapTileGrid.ForCity(false, 81)) { }
        internal MapSnapshot(XMLMapTileGrid tiles) { MapTileGrid = tiles; }

        internal static MapSnapshot ForCity(bool hundredTilesEnabled, int terrainPatches)
        {
            MapSnapshot snapshot = new MapSnapshot(XMLMapTileGrid.ForCity(hundredTilesEnabled, terrainPatches));
            if (snapshot.MapTileGrid == null)
                snapshot.Problems.Add("Unrecognized HundredTiles terrain layout (patches=" + terrainPatches
                    + "). Terrain, water and district/park grids omitted; roads, buildings and other city objects retained.");
            return snapshot;
        }

        public readonly Dictionary<int, NetworkFacts> Networks = new Dictionary<int, NetworkFacts>();
        internal ZoneGrid DistrictSamples;
        internal ZoneGrid ParkSamples;
        internal JObject Traffic;
        public byte[] TerrainHeight;
        public byte[] TerrainWater;
        internal void CaptureTerrain(ushort[] rawHeights, ushort[] blockHeights, WaterSimulation.Cell[] waterCells)
        {
            if (MapTileGrid == null)
                throw new InvalidDataException("Terrain omitted: map tile layout is unavailable");
            int side = MapTileGrid.TerrainResolution;
            int total = side * side;
            if (MapTileGrid.IsHundredTiles && (rawHeights.Length != total || blockHeights.Length != total || waterCells.Length != total))
                throw new InvalidDataException(string.Format(CultureInfo.InvariantCulture,
                    "Expected {0}x{0} terrain/water samples. RawHeights2={1}, BlockHeights={2}, water={3}.",
                    side, rawHeights.Length, blockHeights.Length, waterCells.Length));
            byte[] heightData = new byte[total * 4], waterData = new byte[total * 4];
            // Keep the snapshot's byte format without a second full pair of float grids.
            float[] heights = new float[8192], depths = new float[8192];
            for (int offset = 0; offset < total; offset += heights.Length)
            {
                int count = Math.Min(heights.Length, total - offset);
                for (int j = 0; j < count; j++)
                {
                    int i = offset + j;
                    ushort land = rawHeights[i];
                    ushort water = waterCells[i].m_height;
                    ushort waterValue = water < 64
                        ? water
                        : (ushort)(blockHeights[i] - land + water);
                    heights[j] = land / 64f;
                    depths[j] = waterValue / 64f;
                }
                Buffer.BlockCopy(heights, 0, heightData, offset * 4, count * 4);
                Buffer.BlockCopy(depths, 0, waterData, offset * 4, count * 4);
            }
            TerrainHeight = heightData; TerrainWater = waterData;
        }

        public string SatelliteWarning;
        public readonly List<string> Problems = new List<string>();
        public readonly List<string> Information = new List<string>();
        public bool SimulationPaused;
        internal RoadGeometry.SurfaceCapture Surfaces;
    }

    internal sealed class ZoneGrid
    {
        internal readonly double Cell;
        internal readonly Dictionary<int, List<Point>> Points = new Dictionary<int, List<Point>>();

        internal struct Point
        {
            internal double X, Z;
        }

        internal ZoneGrid(double cell) { Cell = cell; }

        internal void Add(int zone, double x, double z)
        {
            List<Point> points;
            if (!Points.TryGetValue(zone, out points))
                Points.Add(zone, points = new List<Point>());
            points.Add(new Point { X = x, Z = z });
        }
    }

    public sealed class NetworkFacts
    {
        public string Mode;
        public string Kind;
        public string TransitFor;
        public int CarLaneCount;
        public int Direction;
        public bool? CarForward;
        public bool? CarBackward;
        public float CarForwardSpeedMps;
        public float CarBackwardSpeedMps;
        public bool CarSpeedReadFailed;
        public bool Highway;
        public bool Invert;
        public readonly List<string> Tracks = new List<string>();
        public readonly Dictionary<string, List<XMLVector3>> TrackGeometry = new Dictionary<string, List<XMLVector3>>();
        public readonly Dictionary<string, float> TrackWidth = new Dictionary<string, float>();
        public List<XMLVector3> Footprint;
    }
}
