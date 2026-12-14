using System;

namespace CSLModernMap.Systems
{
    /// <summary>计算交通状态的统计值</summary>
    internal static class TrafficSnapshotMath
    {
        internal static bool Finite(float value) => !float.IsNaN(value) && !float.IsInfinity(value);

        internal static float[] Weights(float normalizedTime)
        {
            var weights = new float[4];
            if (!Finite(normalizedTime)) return weights;
            float time = (normalizedTime - (float)Math.Floor(normalizedTime)) * 4f;
            int bin = (int)time;
            float fraction = time - bin;
            weights[bin % 4] = 1f - fraction;
            weights[(bin + 1) % 4] = fraction;
            return weights;
        }

        // 同一组有效时段同时给出流畅度与交通量，缺失时沿用快照中的 -1。
        internal static (float Flow, float Volume) Sample(float[] duration, float[] distance, float[] weights)
        {
            float flow = 0, weight = 0;
            double volume = 0;
            for (int i = 0; i < 4; i++)
            {
                if (weights[i] <= 0) continue;
                if (!Finite(duration[i]) || !Finite(distance[i]) || duration[i] <= 0 || distance[i] < 0)
                    continue;
                weight += weights[i];
                flow += weights[i] * (float)Math.Min(1d, (double)distance[i] / duration[i]);
                volume += weights[i] * (double)distance[i] * 8d / 3d;
            }
            if (weight == 0) return (-1, -1);
            volume /= weight;
            return (flow / weight, volume <= float.MaxValue ? (float)volume : -1f);
        }
    }
}
