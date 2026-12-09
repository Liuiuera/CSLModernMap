// These game-owned data types are the only substitutes. Grid detection,
// snapshot capture, CMM mapping and archive writing use production sources.
internal static class WaterSimulation
{
    internal struct Cell { internal ushort m_height; }
}
namespace CSLModernMap.Exporter
{
    internal static class RoadGeometry
    {
        internal sealed class SurfaceCapture { }
    }
}
