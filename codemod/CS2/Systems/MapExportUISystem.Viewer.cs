using System;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using Colossal.PSI.Common;
using CSLModernMap.Settings;
using Game;
using Game.SceneFlow;
using Game.Simulation;
using Game.UI;
using Game.UI.Localization;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private bool m_PreparingExport;
        private string m_ViewerWarning;
        private static string s_ModDirectory;
        private static WindowsRenderer s_Renderer;
        private static WindowsRenderer Renderer => s_Renderer ??= new WindowsRenderer(s_ModDirectory);
        private static string s_RendererStatusKey;
        private static string s_RendererError;

        internal static bool RendererSupported => RuntimeInformation.IsOSPlatform(OSPlatform.Windows);
        internal static bool IsExportBusy => ExportReport.IsBusy || s_Instance?.m_PreparingExport == true;
        internal static string RendererStatus => s_RendererError ??
            (s_RendererStatusKey == null ? "" : ModText.Get(s_RendererStatusKey));

        internal static void InitializeRenderer(string directory)
        {
            s_ModDirectory = directory;
            s_Renderer = null;
            s_RendererError = null;
            if (RendererSupported) RefreshRendererStatus();
            else s_RendererStatusKey = "CSLModernMap.UI.MapExportUISystem.RendererStatus.5FC5374073";
        }

        private static PackageStatus? RefreshRendererStatus()
        {
            try
            {
                s_RendererError = null;
                var status = Renderer.Status();
                s_RendererStatusKey = status == PackageStatus.Ready ? "CSLModernMap.UI.Msix.Ready"
                    : status == PackageStatus.Update ? "CSLModernMap.UI.Msix.Update" : "CSLModernMap.UI.Msix.Missing";
                return status;
            }
            catch (Exception error)
            {
                Mod.log.Warn("[renderer] " + error);
                s_RendererError = error.Message;
                return null;
            }
        }

        internal static async void RequestExport(bool openAfterwards)
        {
            var system = s_Instance;
            var game = GameManager.instance;
            if (system == null || game == null || IsExportBusy) return;

            var mode = game.gameMode;
            if ((mode & GameMode.GameOrEditor) == 0)
            {
                var reason = ExportReport.NoCityReason;
                ExportReport.MarkFailed(reason);
                system.ShowNotification(ResultNoticeId, ExportReport.FailureNotice(reason), ProgressState.Failed, 0);
                return;
            }

            system.m_PreparingExport = true;
            try
            {
                var satellite = SatelliteExportMode.None;
                if (mode == GameMode.Game && Mod.Settings.IncludeSatelliteImage)
                {
                    var terrain = system.World.GetExistingSystemManaged<TerrainSystem>();
                    satellite = terrain != null && TerrainExport.IsExpandedPlayableArea(terrain.playableArea)
                        ? SatelliteExportMode.Unsupported
                        : SatelliteExportMode.Capture;
                }
                var warning = openAfterwards ? await PrepareViewer(game) : null;
                if (satellite == SatelliteExportMode.Capture)
                {
                    int choice = await Confirm(game, "CSLModernMap.UI.SatelliteSave.Title", "CSLModernMap.UI.SatelliteSave.Message",
                        "CSLModernMap.UI.SatelliteSave.Continue", "CSLModernMap.UI.SatelliteSave.Back");
                    if (choice != 0) return;
                }

                system.m_ViewerWarning = warning;
                system.m_OpenAfterExport = openAfterwards && warning == null;
                system.m_PendingExport = (game, satellite);
                ExportReport.MarkQueued();
            }
            catch (Exception error)
            {
                system.FailExport(error);
            }
            finally
            {
                system.m_PreparingExport = false;
            }
        }

        private static async Task<string> PrepareViewer(GameManager game)
        {
            var status = RefreshRendererStatus();
            if (status == PackageStatus.Ready) return null;
            if (status == null) return s_RendererError;

            var install = Mod.Settings.GetOptionLabelLocaleID(nameof(CSLModernMapSettings.InstallRenderer));
            var save = Mod.Settings.GetOptionLabelLocaleID(nameof(CSLModernMapSettings.ExportCurrentCity));
            string prompt = status == PackageStatus.Update ? "CSLModernMap.UI.Msix.UpdatePrompt" : "CSLModernMap.UI.Msix.InstallPrompt";
            if (await Confirm(game, install, prompt, install, save) == 0)
            {
                var error = InstallRenderer();
                if (error != null) return error;
                if (await Confirm(game, install, "CSLModernMap.UI.Msix.InstallDone", "CSLModernMap.UI.Msix.Continue", save) == 0)
                    status = RefreshRendererStatus();
            }

            return status == PackageStatus.Ready ? null : s_RendererError ?? ModText.Get("CSLModernMap.UI.Msix.ExportWarning");
        }

        private static async Task<int> Confirm(GameManager game, string title, string message, string confirm, string cancel)
        {
            var dialog = new ConfirmationDialog(LocalizedString.Id(title), LocalizedString.Id(message),
                LocalizedString.Id(confirm), LocalizedString.Id(cancel), Array.Empty<LocalizedString>());
            int choice = await game.userInterface.appBindings.ShowConfirmationDialogAndWait(dialog);
            // Let the native dialog close before opening the next one.
            await Task.Yield();
            return choice;
        }

        internal static string InstallRenderer()
        {
            s_RendererError = null;
            try
            {
                Renderer.Install();
                s_RendererStatusKey = "CSLModernMap.UI.Msix.InstallHint";
            }
            catch (Exception error)
            {
                Mod.log.Error("[renderer] MSIX installer: " + error);
                s_RendererError = error.Message;
            }
            s_Instance?.ShowNotification(RendererNoticeId, RendererStatus);
            return s_RendererError;
        }

        internal static void OpenRenderer(string mapPath = null)
        {
            try
            {
                Renderer.Launch(mapPath);
                s_RendererError = null;
                s_Instance?.ShowNotification(RendererNoticeId, ModText.Get("CSLModernMap.UI.Msix.Opened"));
            }
            catch (Exception error)
            {
                Mod.log.Error("[renderer] MSIX activation: " + error);
                s_RendererError = mapPath == null ? error.Message : error.Message + "\n" + mapPath;
                s_Instance?.ShowNotification(RendererNoticeId, RendererStatus);
            }
        }
    }
}
