namespace CSLModernMap
{
    internal static class BuildingHeight
    {
        internal static bool TryMeasure(float minY, float maxY, float positionY,
            out float height, out float elevation)
        {
            height = maxY - minY;
            elevation = positionY + minY;
            return height >= 0f && !float.IsInfinity(height)
                && !float.IsNaN(elevation) && !float.IsInfinity(elevation);
        }
    }
}
