using System;
using System.Collections.Generic;
using System.Globalization;
using Colossal.Mathematics;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Unity.Entities;
using Unity.Mathematics;
using Net = Game.Net;
using Prefabs = Game.Prefabs;

namespace CSLModernMap.Systems
{
    /// <summary>采集当前交通状态数据</summary>
    internal sealed class TrafficExport
    {
        private readonly float[] m_Weights;
        private readonly JObject m_Snapshot;
        private readonly JArray m_Segments = new JArray();
        private readonly JArray m_Lights = new JArray();
        private readonly JObject m_Volumes = new JObject();
        private readonly JObject m_Quality = new JObject();
        private readonly JObject m_LightFacts = new JObject();
        private readonly JObject m_Metadata;
        internal int SegmentCount => m_Segments.Count;
        internal int LaneCount { get; private set; }
        internal int ValidLaneCount { get; private set; }
        internal int ValidSegmentCount { get; private set; }
        internal int LightCount => m_Lights.Count;

        internal TrafficExport(World world, string cityName, DateTime capturedAt)
        {
            var time = world.GetOrCreateSystemManaged<Game.Simulation.TimeSystem>();
            var simulation = world.GetOrCreateSystemManaged<Game.Simulation.SimulationSystem>();
            var normalizedTime = time.normalizedTime;
            var timestamp = capturedAt.ToUniversalTime().ToString("o", CultureInfo.InvariantCulture);
            bool paused = simulation.selectedSpeed == 0;
            m_Weights = TrafficSnapshotMath.Weights(normalizedTime);
            m_Metadata = new JObject {
                ["source"] = "cs2-native", ["method"] = "current-game-time-interpolation-v1",
                ["normalized_time"] = normalizedTime, ["frame_index"] = simulation.frameIndex,
                ["game_time"] = time.GetCurrentDateTime().ToString("o", CultureInfo.InvariantCulture),
                ["captured_at"] = timestamp,
                ["simulation_paused"] = paused,
                ["weights"] = new JArray(m_Weights), ["sampling"] = "latest-completed-native-statistics",
                ["physical_speed_available"] = false, ["vehicle_count_available"] = false,
                ["lane_geometry"] = "edge-midpoint-cross-section",
                ["volume_unit"] = "native-road-section-volume", ["volumes"] = m_Volumes,
                ["road_quality"] = m_Quality, ["light_facts"] = m_LightFacts
            };
            m_Snapshot = new JObject {
                ["schema_version"] = "1.2", ["city_name"] = cityName,
                ["timestamp"] = timestamp,
                ["simulation_paused"] = paused,
                ["segments"] = m_Segments, ["lights"] = m_Lights
            };
        }

        internal string SnapshotJson()
        {
            m_Snapshot["stats"] = new JObject {
                ["source"] = "cs2-native", ["segments"] = SegmentCount,
                ["valid_segments"] = ValidSegmentCount, ["lanes"] = LaneCount,
                ["valid_lanes"] = ValidLaneCount, ["lights"] = LightCount
            };
            return m_Snapshot.ToString(Formatting.None);
        }

        internal string MetadataJson() => m_Metadata.ToString(Formatting.None);

        private sealed class RoadSample
        {
            internal readonly CarNavigationExport Car = new CarNavigationExport();
            internal readonly JArray Lanes = new JArray();
            internal float CongestionSum, ValidWidth;
            internal bool Forward, Backward, BusLane;
        }

        internal CarNavigationExport CaptureRoad(EntityManager em, Entity entity, Bezier4x3 curve, bool hasRoad,
            IList<float3> points, float width, string name, string prefabName, string level, CmmIssueCollector issues)
        {
            var sample = new RoadSample();
            ReadLanes(em, entity, curve, hasRoad, sample, issues);
            if (sample.Car.Assumed)
                issues.WarnGrouped("CAR_DIRECTION_ASSUMED", "缺少机动车道方向，未知方向按允许通行处理", "Segment " + entity.Index);
            if (!hasRoad) return sample.Car;

            var road = em.GetComponentData<Net.Road>(entity);
            var (flow, volume) = TrafficSnapshotMath.Sample(
                Values(road.m_TrafficFlowDuration0 + road.m_TrafficFlowDuration1),
                Values(road.m_TrafficFlowDistance0 + road.m_TrafficFlowDistance1), m_Weights);
            bool useLanes = sample.ValidWidth > 0;
            float congestion = useLanes ? sample.CongestionSum / sample.ValidWidth : flow < 0 ? -1 : 1 - flow;
            if (congestion >= 0) ValidSegmentCount++;
            string key = entity.Index.ToString(CultureInfo.InvariantCulture);
            m_Volumes[key] = volume < 0 ? JValue.CreateNull() : new JValue(volume);
            m_Quality[key] = new JObject {
                ["entity_version"] = entity.Version, ["source"] = useLanes ? "lane-flow" : "road-flow",
                ["valid"] = congestion >= 0,
                ["reason"] = congestion >= 0 ? "available" : "missing-or-invalid-active-time-bin"
            };
            var interior = new JArray();
            for (int i = 1; i < points.Count - 1; i++) interior.Add(Vec(points[i]));
            m_Segments.Add(new JObject {
                ["segment_id"] = entity.Index, ["road_name"] = name, ["item_class"] = prefabName,
                ["width"] = width, ["node_a"] = Vec(points[0]), ["node_b"] = Vec(points[points.Count - 1]),
                ["curve_points"] = interior, ["lanes"] = sample.Lanes,
                ["seg_stats"] = new JObject {
                    ["total_lanes"] = sample.Lanes.Count, ["vehicle_lanes"] = sample.Lanes.Count,
                    ["one_way"] = sample.Forward ^ sample.Backward, ["highway"] = level == "HIGHWAY",
                    ["has_buslane"] = sample.BusLane, ["weighted_avg_congestion"] = congestion,
                    ["weighted_avg_relative_speed"] = congestion < 0 ? -1 : 1 - congestion
                }
            });
            return sample.Car;
        }

        private void ReadLanes(EntityManager em, Entity road, Bezier4x3 curve, bool hasRoad,
            RoadSample sample, CmmIssueCollector issues)
        {
            if (!em.HasBuffer<Net.SubLane>(road)) return;
            DynamicBuffer<Net.SubLane> lanes;
            try { lanes = em.GetBuffer<Net.SubLane>(road, true); }
            catch (Exception e) when (LaneUnavailable(e)) { return; }
            if (lanes.Length == 0) return;

            sample.Car.MissingDirection = false;
            var center = MathUtils.Position(curve, 0.5f);
            var tangent = (curve.d + curve.c - curve.b - curve.a).xz;
            var normal = math.normalizesafe(new float2(-tangent.y, tangent.x));
            bool draw = hasRoad && math.any(normal != 0f);
            var seen = new HashSet<Entity>();
            for (int i = 0; i < lanes.Length; i++)
            {
                try
                {
                    var lane = lanes[i].m_SubLane;
                    if (seen.Add(lane)) ReadLane(em, lane, i, center, normal, draw, sample);
                }
                catch (Exception e) when (LaneUnavailable(e))
                {
                    sample.Car.MissingDirection = true;
                    issues.WarnGrouped("TRAFFIC_LANE_UNAVAILABLE", "车道数据读取不完整",
                        "Segment " + road.Index + ", lane index " + i + ": " + e.Message);
                }
            }
        }

        private static bool LaneUnavailable(Exception e) =>
            e is ArgumentException || e is InvalidOperationException && !(e is ObjectDisposedException);

        private void ReadLane(EntityManager em, Entity lane, int index, float3 center, float2 normal,
            bool draw, RoadSample sample)
        {
            if (!em.HasComponent<Net.CarLane>(lane) || em.HasComponent<Net.NodeLane>(lane)
                || em.HasComponent<Net.MasterLane>(lane) || em.HasComponent<Net.SecondaryLane>(lane)
                || em.HasComponent<Game.Common.Deleted>(lane) || em.HasComponent<Game.Tools.Temp>(lane)) return;
            var car = em.GetComponentData<Net.CarLane>(lane);
            if ((car.m_Flags & (Net.CarLaneFlags.Runway | Net.CarLaneFlags.Forbidden)) != 0) return;
            bool publicOnly = (car.m_Flags & Net.CarLaneFlags.PublicOnly) != 0;
            if (!em.HasComponent<Net.EdgeLane>(lane) || !em.HasComponent<Prefabs.PrefabRef>(lane))
            {
                if (!publicOnly) sample.Car.MissingDirection = true;
                return;
            }

            var delta = em.GetComponentData<Net.EdgeLane>(lane).m_EdgeDelta;
            if (math.cmin(delta) > 0.5f || math.cmax(delta) <= 0.5f) return;
            var prefab = em.GetComponentData<Prefabs.PrefabRef>(lane).m_Prefab;
            if (!em.HasComponent<Prefabs.CarLaneData>(prefab))
            {
                if (!publicOnly) sample.Car.MissingDirection = true;
                return;
            }
            var data = em.GetComponentData<Prefabs.CarLaneData>(prefab);
            if ((data.m_RoadTypes & Net.RoadTypes.Car) == 0) return;

            bool both = (car.m_Flags & Net.CarLaneFlags.Twoway) != 0;
            bool forward = both || delta.y > delta.x;
            bool backward = both || delta.y < delta.x;
            float? speed = car.m_SpeedLimit > 0 && math.isfinite(car.m_SpeedLimit) ? car.m_SpeedLimit : null;
            if (!publicOnly) sample.Car.Add(data, forward, backward, speed);

            // 车道绘制数据缺失时，已取得的导航方向和限速仍然有效。
            if (!draw || !em.HasComponent<Net.Curve>(lane) || !em.HasComponent<Prefabs.NetLaneData>(prefab)) return;
            float width = em.GetComponentData<Prefabs.NetLaneData>(prefab).m_Width;
            var curve = em.GetComponentData<Net.Curve>(lane).m_Bezier;
            float t = (0.5f - delta.x) / (delta.y - delta.x);
            float position = math.dot((MathUtils.Position(curve, t) - center).xz, normal);
            if (!(width > 0) || !math.isfinite(width) || !math.isfinite(position)) return;

            float flow = -1;
            if (em.HasComponent<Net.LaneFlow>(lane))
            {
                var stats = em.GetComponentData<Net.LaneFlow>(lane);
                flow = TrafficSnapshotMath.Sample(Values(stats.m_Duration), Values(stats.m_Distance), m_Weights).Flow;
            }
            sample.Lanes.Add(new JObject {
                ["lane_index"] = index, ["lane_type"] = "Vehicle", ["position"] = position,
                ["width"] = width, ["relative_speed"] = flow,
                ["speed_limit_mps"] = speed.HasValue ? new JValue(speed.Value) : JValue.CreateNull(),
                ["congestion"] = flow < 0 ? -1 : 1 - flow, ["data_quality"] = flow < 0 ? 1 : 0,
                ["direction"] = both ? "Both" : forward ? "Forward" : "Backward"
            });
            sample.Forward |= forward;
            sample.Backward |= backward;
            sample.BusLane |= publicOnly;
            LaneCount++;
            if (flow < 0) return;
            sample.CongestionSum += (1 - flow) * width;
            sample.ValidWidth += width;
            ValidLaneCount++;
        }

        internal void AddLight(EntityManager em, Entity node, float3 position)
        {
            if (!em.HasComponent<Net.TrafficLights>(node)) return;
            var lights = em.GetComponentData<Net.TrafficLights>(node);
            if ((lights.m_Flags & Net.TrafficLightFlags.MoveableBridge) != 0) return;
            bool crossing = (lights.m_Flags & Net.TrafficLightFlags.LevelCrossing) != 0;
            m_LightFacts[node.Index.ToString(CultureInfo.InvariantCulture)] = new JObject {
                ["kind"] = crossing ? "level_crossing" : "traffic_light",
                ["state"] = lights.m_State.ToString(), ["flags"] = lights.m_Flags.ToString(),
                ["current_signal_group"] = lights.m_CurrentSignalGroup
            };
            if (crossing) return;
            m_Lights.Add(new JObject {
                ["node_id"] = node.Index, ["position"] = Vec(position),
                ["active"] = lights.m_State != Net.TrafficLightState.None,
                ["custom"] = false, ["states"] = new JArray()
            });
        }

        private static float[] Values(float4 v) => new[] { v.x, v.y, v.z, v.w };
        private static JObject Vec(float3 v) => new JObject { ["x"] = v.x, ["y"] = v.y, ["z"] = v.z };
    }
}
