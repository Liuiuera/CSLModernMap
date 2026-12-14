using System;
using System.Globalization;
using System.Reflection;
using System.Text;

namespace CSLModernMap.Systems
{
    /// <summary>用道路中点的普通汽车车道汇总通行方向和各方向最高可用限速。</summary>
    internal sealed class CarNavigationExport
    {
        // 1.6.2 的 CarLaneData 无该字段，提供它的版本使用 CarTypes.PersonalCar 位。
        private static readonly FieldInfo s_RestrictedCarTypes =
            typeof(Game.Prefabs.CarLaneData).GetField("m_RestrictedCarTypes");
        private const int PersonalCar = 1;

        private bool m_Forward, m_Backward;
        private float m_ForwardSpeed, m_BackwardSpeed;
        internal bool MissingDirection = true;
        internal bool Assumed => MissingDirection && !(m_Forward && m_Backward);

        internal void Add(Game.Prefabs.CarLaneData lane, bool forward, bool backward, float? speed)
        {
            if ((Convert.ToInt64(s_RestrictedCarTypes?.GetValue(lane)) & PersonalCar) != 0) return;

            m_Forward |= forward;
            m_Backward |= backward;
            if (!speed.HasValue) return;
            if (forward) m_ForwardSpeed = Math.Max(m_ForwardSpeed, speed.Value);
            if (backward) m_BackwardSpeed = Math.Max(m_BackwardSpeed, speed.Value);
        }

        internal void AppendTo(StringBuilder json)
        {
            bool assumed = Assumed;
            json.Append(", \"car_access\": {\"forward\": \"").Append(m_Forward || assumed ? "allowed" : "forbidden")
                .Append("\", \"backward\": \"").Append(m_Backward || assumed ? "allowed" : "forbidden")
                .Append("\", \"source\": \"").Append(assumed ? "cs2-default-allow-v1" : "cs2-native-lanes-v1")
                .Append("\"}, \"car_speed\": {\"forward\": ").Append(Speed(m_ForwardSpeed))
                .Append(", \"backward\": ").Append(Speed(m_BackwardSpeed))
                .Append(", \"unit\": \"m/s\", \"source\": \"cs2-effective-car-lanes-v1\"}");
        }

        private static string Speed(float value) =>
            value > 0 ? value.ToString("R", CultureInfo.InvariantCulture) : "null";
    }
}
