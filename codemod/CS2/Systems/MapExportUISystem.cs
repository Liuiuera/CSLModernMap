using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using Colossal.PSI.Common;
using CSLModernMap.Settings;
using Game;
using Game.City;
using Game.UI.Localization;
using Game.UI.Menu;
using Game.UI;
using Game.SceneFlow;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using UnityEngine.Scripting;

namespace CSLModernMap.Systems
{
    /// <summary>协调地图导出与选项页操作</summary>
    public sealed partial class MapExportUISystem : GameSystemBase
    {
        private const float CellSizeMeters = 8f;

        private static MapExportUISystem s_Instance;

        private enum SatelliteExportMode { None, Capture, Unsupported }

        private (GameManager Game, SatelliteExportMode Satellite)? m_PendingExport;
        private bool m_OpenAfterExport;

        private Task<ExportResult> m_ExportTask;

        private EntityQuery m_NodeQuery;
        private EntityQuery m_EdgeQuery;
        private EntityQuery m_BuildingQuery;
        private EntityQuery m_TreeQuery;
        private EntityQuery m_DistrictQuery;
        private EntityQuery m_MapTileQuery;
        private EntityQuery? m_LeisureDistrictQuery;

        private readonly Dictionary<Entity, string> m_PrefabNameCache = new Dictionary<Entity, string>();

        private readonly Dictionary<Entity, NetCompositionInfo> m_NetCompositionCache =
            new Dictionary<Entity, NetCompositionInfo>();

        private readonly Dictionary<Entity, string> m_RoadSizeClassCache = new Dictionary<Entity, string>();

        private Game.Prefabs.PrefabSystem m_PrefabSystem;

        [Preserve]
        protected override void OnCreate()
        {
            base.OnCreate();

            s_Instance = this;

            m_NodeQuery = CreateStableQuery(ComponentType.ReadOnly<Game.Net.Node>());
            m_EdgeQuery = CreateStableQuery(ComponentType.ReadOnly<Game.Net.Edge>());
            m_TreeQuery = CreateTreeQuery();
            m_MapTileQuery = CreateStableQuery(ComponentType.ReadOnly<Game.Areas.MapTile>());

            m_BuildingQuery = GetEntityQuery(new EntityQueryDesc
            {
                All = new[]
                {
                    ComponentType.ReadOnly<Game.Objects.Transform>(),
                    ComponentType.ReadOnly<Game.Prefabs.PrefabRef>()
                },
                Any = new[]
                {
                    ComponentType.ReadOnly<Game.Buildings.Building>(),
                    ComponentType.ReadOnly<Game.Buildings.Extension>(),
                    ComponentType.ReadOnly<Game.Buildings.ServiceUpgrade>()
                },
                None = new[]
                {
                    ComponentType.ReadOnly<Game.Tools.Temp>(),
                    ComponentType.ReadOnly<Game.Common.Deleted>()
                }
            });

            m_DistrictQuery = GetEntityQuery(new EntityQueryDesc
            {
                All = new[]
                {
                    ComponentType.ReadOnly<Game.Areas.Area>(),
                    ComponentType.ReadOnly<Game.Areas.District>()
                },
                None = new[]
                {
                    ComponentType.ReadOnly<Game.Tools.Temp>(),
                    ComponentType.ReadOnly<Game.Common.Deleted>()
                }
            });

            var leisureDistrict = typeof(Game.Areas.District).Assembly.GetType("Game.Areas.LeisureDistrict");
            if (leisureDistrict != null)
            {
                m_LeisureDistrictQuery = CreateStableQuery(ComponentType.ReadOnly(leisureDistrict));
            }

            m_PrefabSystem = World.GetOrCreateSystemManaged<Game.Prefabs.PrefabSystem>();
        }

        protected override void OnDestroy()
        {
            CancelSatelliteExport();
#if CS2_SATELLITE_TRIALS
            CancelSatelliteTrials();
#endif
            if (ReferenceEquals(s_Instance, this))
            {
                s_Instance = null;
            }

            base.OnDestroy();
        }

        [Preserve]
        protected override void OnUpdate()
        {
            if (m_ExportTask != null)
                UpdateExport();
            else if (m_PendingExport is { } request)
            {
                m_PendingExport = null;
                ProcessExport(request.Game, request.Satellite);
            }
        }

        private void MarkExportStarted(string statusKey)
        {
            ExportReport.MarkRunning(statusKey);
            ShowNotification(ResultNoticeId, ExportReport.StartNotice, ProgressState.Indeterminate, 0);
        }

        private EntityQuery CreateStableQuery(ComponentType component)
        {
            return GetEntityQuery(new EntityQueryDesc
            {
                All = new[] { component },
                None = new[]
                {
                    ComponentType.ReadOnly<Game.Tools.Temp>(),
                    ComponentType.ReadOnly<Game.Common.Deleted>()
                }
            });
        }

        internal static void OpenExportFolder()
        {
            try
            {
                ShellFolder.Open(ExportPaths.EnsureExportDirectory());
            }
            catch (Exception error)
            {
                Mod.log.Warn("[export] 无法打开导出目录: " + error.Message);
                s_Instance?.ShowNotification(FolderNoticeId, ExportReport.OpenFailed(ExportPaths.ExportDirectory));
            }
        }

        private void ProcessExport(GameManager game, SatelliteExportMode satellite)
        {
            try
            {
                var directory = ExportPaths.EnsureExportDirectory();
                if (satellite == SatelliteExportMode.Capture)
                {
                    m_SatelliteExport = RunSatelliteExport(game, directory);
                    game.StartCoroutine(m_SatelliteExport);
                    return;
                }

                MarkExportStarted("CSLModernMap.UI.ExportProgress.CapturingCity");
                (string Code, string Message)? satelliteIssue = null;
                if (satellite == SatelliteExportMode.Unsupported)
                    satelliteIssue = ("SATELLITE_UNSUPPORTED_MAP_SIZE",
                        ModText.Get("CSLModernMap.UI.ExportProgress.SatelliteUnsupportedMapSize"));
                var result = CaptureCmmExport(out var text, out var attachments, directory, satelliteIssue: satelliteIssue);
                BeginExportWrite(result, text, attachments);
            }
            catch (Exception e)
            {
                FailExport(e);
            }
        }

        private void BeginExportWrite(ExportResult result, string[] text,
            (CmmTrees Trees, string AnRoadNames) attachments, byte[] satellitePng = null)
        {
            ExportReport.BeginWriting();

            // 后台只处理已采集的数据，不访问 ECS、游戏系统或 UI。
            m_ExportTask = Task.Run(() =>
            {
                CmmWriter.Write(result.Path, text, ExportReport.ReportProgress, satellitePng,
                    attachments.Trees, attachments.AnRoadNames);
                return result;
            });
        }

        private void UpdateExport()
        {
            if (!m_ExportTask.IsCompleted) return;

            var task = m_ExportTask;
            m_ExportTask = null;
            try
            {
                var result = task.GetAwaiter().GetResult();
                ExportReport.MarkSucceeded(result, m_ViewerWarning);
                Mod.log.Info(string.Format(
                    "[export] CMM地图已写出: {0}（节点={1}，路网={2}，建筑={3}，站点={4}，线路={5}，issues={6}）",
                    result.Path,
                    result.NodeCount,
                    result.NetworkCount,
                    result.BuildingCount,
                    result.StopCount,
                    result.LineCount,
                    result.IssueCount));
                ShowNotification(ResultNoticeId, ExportReport.ResultNotice(result), ProgressState.Complete, 100);

                if (m_OpenAfterExport) OpenRenderer(result.Path);
            }
            catch (Exception e)
            {
                FailExport(e);
            }
        }

        private void FailExport(Exception e)
        {
            Mod.log.Error("[export] 导出失败: " + e);
            var reason = ExportReport.ShortReason(e);
            ExportReport.MarkFailed(reason);
            ShowNotification(ResultNoticeId, ExportReport.FailureNotice(reason), ProgressState.Failed, 0);
        }

        private string ReadCityName()
        {
            try
            {
                var config = World.GetExistingSystemManaged<CityConfigurationSystem>();
                if (config != null)
                {
                    var name = config.cityName;
                    if (string.IsNullOrWhiteSpace(name))
                    {
                        name = config.overrideCityName;
                    }

                    if (!string.IsNullOrWhiteSpace(name))
                    {
                        return name.Trim();
                    }
                }
            }
            catch (Exception e)
            {
                Mod.log.Warn("[export] 读取城市名失败: " + e.Message);
            }

            return "";
        }

        internal static string GetRenderedDisplayName(
            Game.UI.NameSystem nameSystem, Entity entity, string context, out bool isCustom)
        {
            isCustom = false;
            if (nameSystem == null || entity == Entity.Null)
                return "";
            try
            {
                string customName;
                isCustom = nameSystem.TryGetCustomName(entity, out customName)
                    && !string.IsNullOrEmpty(customName);
                return isCustom ? customName : nameSystem.GetRenderedLabelName(entity) ?? "";
            }
            catch (Exception e)
            {
                Mod.log.Warn("[" + context + "] 名称解析失败: " + e.GetType().Name + ": " + e.Message);
                return "";
            }
        }

        private string GetPrefabName(Entity prefab)
        {
            if (prefab == Entity.Null)
            {
                return "";
            }

            if (m_PrefabNameCache.TryGetValue(prefab, out var name)) return name;
            try
            {
                name = m_PrefabSystem.GetPrefabName(prefab);
                if (string.IsNullOrEmpty(name) && m_PrefabSystem.TryGetPrefab(prefab, out Game.Prefabs.PrefabBase asset))
                    name = asset?.name;
            }
            catch (Exception error)
            {
                Mod.log.Warn("[export] 预制体名称读取失败: " + error.Message);
            }
            return m_PrefabNameCache[prefab] = name ?? "";
        }

        private static string GetNetworkKind(NetCompositionInfo section)
        {
            if (section.AirspaceOnly || section.Waterway) return null;
            if (section.Runway || section.Taxiway) return "ROAD";
            if (section.Marker) return null;
            if (section.Pathway) return "BEAUTIFICATION";
            if (section.Road) return "ROAD";
            if (section.Tram) return "TRAM";
            if (section.Subway) return "METRO";
            if (section.Train) return "RAIL";
            return null;
        }

        private string GetNodeModeHint(Entity node)
        {
            if (!EntityManager.HasComponent<Game.Net.Elevation>(node))
            {
                return "GROUND";
            }

            var elevation = EntityManager.GetComponentData<Game.Net.Elevation>(node).m_Elevation;
            var average = (elevation.x + elevation.y) * 0.5f;
            if (average < -1f) return "TUNNEL";
            if (average > 1f) return "ELEVATED";
            return "GROUND";
        }

        private static void AppendVec3(StringBuilder json, Unity.Mathematics.float3 value)
        {
            json.Append("{\"x\": ").Append(CmmJson.FormatFloat(value.x))
                .Append(", \"y\": ").Append(CmmJson.FormatFloat(value.y))
                .Append(", \"z\": ").Append(CmmJson.FormatFloat(value.z)).Append('}');
        }

        private const string ResultNoticeId = "CSLModernMap.Export.Result";

        private const string FolderNoticeId = "CSLModernMap.Export.Folder";

        private const string RendererNoticeId = "CSLModernMap.Renderer.Result";

        private void ShowNotification(string notificationId, string message,
            ProgressState? progressState = null, int? progress = null)
        {
            try
            {
                var notifications = World.GetOrCreateSystemManaged<NotificationUISystem>();
                notifications.AddOrUpdateNotification(
                    notificationId,
                    LocalizedString.Value(ExportReport.NoticeTitle),
                    LocalizedString.Value(message),
                    string.Empty,
                    progressState,
                    progress,
                    null);
            }
            catch (Exception e)
            {
                Mod.log.Warn("[export] 无法显示游戏内通知: " + e.Message);
            }
        }
    }
}
