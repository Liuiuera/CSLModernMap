using Unity.Mathematics;

namespace CSLModernMap.Systems
{
    internal static class BuildingHeight
    {
        internal static bool TryMeasure(float3 min, float3 max,
            float3 meshPosition, quaternion meshRotation, float3 scale, float3 position, quaternion rotation,
            out float height, out float elevation)
        {
            // 将世界竖轴转回局部空间，投影盒子的三条边即可得到垂直跨度。
            var center = (min + max) * .5f * scale;
            var worldCenter = position + math.rotate(rotation, meshPosition + math.rotate(meshRotation, center));
            var up = math.rotate(math.conjugate(math.mul(rotation, meshRotation)), new float3(0f, 1f, 0f));
            height = math.dot(math.abs(up * scale), max - min);
            elevation = worldCenter.y - .5f * height;
            return height >= 0f && math.isfinite(height) && math.isfinite(elevation);
        }
    }
}
