using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using ColossalFramework;
using ColossalFramework.Plugins;
using ColossalFramework.UI;
using AlgernonCommons.Translation;
using AlgernonCommons.Notifications;
using CSLModernMap.Config;
using CSLModernMap.Exporter;
using CSLModernMap.Traffic;
using UnityEngine;

namespace CSLModernMap.UI
{
    internal static class ExportActions
    {
        private static void LogExportFailure(Exception error)
        {
            Assembly mod = typeof(ExportActions).Assembly;
            System.Text.StringBuilder context = new System.Text.StringBuilder("CS1 export failed. Assemblies:\n");
            foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (assembly != mod && assembly.GetName().Name != "Newtonsoft.Json") continue;
                context.Append(assembly.FullName).Append(" | ");
                try { context.Append(assembly.Location); }
                catch (NotSupportedException) { context.Append("<dynamic assembly>"); }
                context.Append('\n');
            }
            AlgernonCommons.Logging.Error(context.ToString(), error.ToString());
        }

        private static volatile bool _isExporting;

        // 面板可能重建；后台线程不访问这些控件。
        private static UIButton _exportButton;
        private static UIButton _rendererButton;
        private static UIButton _openRendererButton;
        private static UIButton _installRendererButton;
        private static UILabel _lastExportLabel, _countsLabel, _rendererStatusLabel;
        private static ExportSummary _lastExport;
        private static UILabel _statusLabel;
        private static string _statusMessage;
        private static Color32 _statusColor;
        private static UIProgressBar _progressBar;
        private static UILabel _progressLabel;

        // 后台线程只写状态，游戏 UI 在主线程读取。
        private static readonly object ProgressLock = new object();
        private static int _progressPercent;
        private static string _pendingProgressStage;
        private static string _rendererStatusMessage;

        /// <summary>注册当前面板的按钮与状态标签（面板每次创建时调用）。</summary>
        public static void Register(UIButton exportButton, UIButton rendererButton,
                                    UIButton openRendererButton, UIButton installRendererButton,
                                    UILabel lastExportLabel, UILabel countsLabel, UILabel rendererStatusLabel,
                                    UIProgressBar progressBar, UILabel progressLabel,
                                    UILabel statusLabel)
        {
            _exportButton = exportButton;
            _rendererButton = rendererButton;
            _openRendererButton = openRendererButton;
            _installRendererButton = installRendererButton;
            _lastExportLabel = lastExportLabel; _countsLabel = countsLabel; _rendererStatusLabel = rendererStatusLabel;
            RefreshRendererStatus(out _);
            _progressBar = progressBar;
            _progressLabel = progressLabel;
            _statusLabel = statusLabel;
            SetButtonsEnabled(!_isExporting);
            if (_statusMessage == null) SetStatusNeutral(Translations.Translate("EXPORT_IDLE"));
            else RefreshStatusUI();
        }

        /// <summary>由常驻任务组件在游戏主线程刷新 UI。</summary>
        public static void RefreshProgressUI()
        {
            int percent;
            string stageKey;
            lock (ProgressLock)
            {
                stageKey = _pendingProgressStage;
                if (stageKey == null) return;
                percent = _progressPercent;
                _pendingProgressStage = null;
            }
            if (_progressBar != null) _progressBar.value = percent;
            if (_progressLabel != null)
                _progressLabel.text = Translations.Translate(stageKey) + " " + percent + "%";
        }

        public static bool SafeTmpeAvailable()
        {
            try
            {
                return ReadTmpeAvailability();
            }
            catch (Exception error) when (error is TypeLoadException || error is FileNotFoundException ||
                                         error is FileLoadException || error is MissingMemberException ||
                                         error is TypeInitializationException || error is BadImageFormatException)
            {
                return false;
            }
        }

        // 游戏 Mono 在 JIT 编译方法时解析 TM:PE 类型，必须让解析发生在调用方的 try 内。
        [MethodImpl(MethodImplOptions.NoInlining)]
        private static bool ReadTmpeAvailability() => TMPEBridge.IsAvailable;

        public static void InstallRenderer()
        {
            try
            {
                StartViewerInstaller();
                SetStatusNeutral(Translations.Translate("VIEWER_INSTALL_HINT"));
            }
            catch (Exception error) { SetStatus(error.Message, true); }
        }

        private static void StartViewerInstaller()
        {
            if (IsMacClient)
            {
                string guide = MaterializeMacGuide(CSLModernMapConfig.LoadOrDefault().GetOutputDirPath());
                using (Process.Start(new ProcessStartInfo("/usr/bin/open", QuoteArgument(guide)) { UseShellExecute = false })) { }
            }
            else new WindowsRenderer(GetModDirPath()).Install();
        }

        public static void OpenRenderer()
        {
            if (_isExporting) return;
            if (IsMacClient) OpenMacViewer(null, null);
            else OpenWindowsViewer(null);
        }

        public static void OpenMacApplications()
        {
            try
            {
                using (Process.Start(new ProcessStartInfo("/usr/bin/open", "/Applications") { UseShellExecute = false })) { }
            }
            catch (Exception ex) { SetStatus(ex.Message, true); }
        }

        internal static void OpenFolder(string directory)
        {
            try
            {
                Directory.CreateDirectory(directory);
                Process.Start(new ProcessStartInfo(IsMacClient ? "/usr/bin/open" : "explorer.exe", QuoteArgument(directory)) { UseShellExecute = false });
            }
            catch (Exception ex) { SetStatus(ex.Message, true); }
        }

        /// <summary>
        /// 客户端是否为 macOS 版本。读取 Unity 的运行平台，不依赖 Mod 自身是否被 Mac 编译。
        /// 任何异常按 Windows 处理（游戏主机只有这两个平台）。
        /// </summary>
        public static bool IsMacClient
        {
            get
            {
                try
                {
                    return Application.platform == RuntimePlatform.OSXPlayer;
                }
                catch
                {
                    return false;
                }
            }
        }

        public static void DoExport(bool openViewer)
        {
            if (!CanStartExport()) return;
            var city = Singleton<SimulationManager>.instance.m_metaData;
            bool SameCity() => CanStartExport() && ReferenceEquals(city, Singleton<SimulationManager>.instance.m_metaData);
            string macAppPath = null;

            void ContinueExport(PackageStatus? status, string installError = null)
            {
                if (!SameCity()) return;
                string warning = null;
                bool launchAfterExport = status == PackageStatus.Ready;
                if (openViewer && !launchAfterExport)
                {
                    warning = Translations.Translate(status == PackageStatus.Update ? "VIEWER_UPDATE_WARNING" : "VIEWER_EXPORT_WARNING");
                    if (!status.HasValue) warning += "\n" + _rendererStatusMessage;
                    if (installError != null) warning += "\n" + installError;
                }

                if (!CSLModernMapConfig.LoadOrDefault().SatelliteEnabled)
                    StartExport(launchAfterExport, false, warning, macAppPath);
                else if (!ShowChoice("SATELLITE_SAVE_TITLE", "SATELLITE_SAVE_MESSAGE", "SATELLITE_SAVE_CONTINUE",
                    () => { if (SameCity()) StartExport(launchAfterExport, true, warning, macAppPath); }, "SATELLITE_SAVE_BACK", null))
                    SetStatus(Translations.Translate("SATELLITE_SAVE_MESSAGE"), true);
            }

            if (!openViewer)
            {
                ContinueExport(null);
                return;
            }

            PackageStatus? installed = RefreshRendererStatus(out macAppPath);
            if (installed == PackageStatus.Ready || (!IsMacClient && installed == PackageStatus.Update))
            {
                ContinueExport(installed);
                return;
            }

            void InstallFirst()
            {
                if (!SameCity()) return;
                try { StartViewerInstaller(); }
                catch (Exception error)
                {
                    SetStatus(error.Message, true);
                    ContinueExport(installed, error.Message);
                    return;
                }

                NotificationBase.ShowNotification<ListNotification>(dialog =>
                {
                    dialog.Title = Translations.Translate("VIEWER_INSTALL_UPDATE");
                    dialog.AddParas(Translations.Translate("VIEWER_INSTALL_HINT"));
                    dialog.CloseButton.text = Translations.Translate("VIEWER_INSTALL_CONTINUE");
                    dialog.CloseButton.eventClick += (component, click) => ContinueExport(RefreshRendererStatus(out macAppPath));
                });
            }

            string prompt = installed == PackageStatus.Update ? "VIEWER_UPDATE_PROMPT" :
                IsMacClient ? "VIEWER_INSTALL_PROMPT" : "VIEWER_WINDOWS_INSTALL_PROMPT";
            if (!ShowChoice("VIEWER_INSTALL_UPDATE", prompt, "VIEWER_INSTALL_UPDATE",
                InstallFirst, "EXPORT_MAP", () => ContinueExport(installed)))
                ContinueExport(installed);
        }

        private static bool ShowChoice(string title, string message, string yes, Action onYes, string no, Action onNo)
        {
            return NotificationBase.ShowNotification<YesNoNotification>(dialog =>
            {
                dialog.Title = Translations.Translate(title);
                dialog.AddParas(Translations.Translate(message));
                dialog.YesButton.text = Translations.Translate(yes);
                dialog.NoButton.text = Translations.Translate(no);
                dialog.YesButton.eventClick += (component, click) => onYes();
                if (onNo != null) dialog.NoButton.eventClick += (component, click) => onNo();
            }) != null;
        }

        private static bool CanStartExport()
        {
            if (_isExporting) return false;
            if (!CSLModernMapLoadingExtension.IsLevelLoaded)
            { SetStatus(Translations.Translate("LOAD_SAVE_FIRST"), true); return false; }
            return true;
        }

        internal static void RegisterExportDirectory(string directory = null)
        {
            if (Environment.OSVersion.Platform != PlatformID.Win32NT) return;

            try
            {
                GameExportDirectories.Register(GameExportDirectories.RegistryDirectory, ExportGame.CS1,
                    directory ?? CSLModernMapConfig.LoadOrDefault().GetOutputDirPath());
            }
            catch (Exception error) when (error is IOException || error is UnauthorizedAccessException || error is ArgumentException)
            {
                AlgernonCommons.Logging.Error("[export] Could not register the export directory", error.ToString());
            }
        }

        private static void StartExport(bool openViewer, bool withSatellite, string viewerWarning, string macAppPath)
        {
            if (_isExporting) return;
            _isExporting = true; SetButtonsEnabled(false);
            lock (ProgressLock) { _progressPercent = 0; _pendingProgressStage = "EXPORT_PROGRESS_WAITING"; }
            RefreshProgressUI();
            SetStatusNeutral(Translations.Translate("EXPORTING"));
            try
            {
                CSLModernMapExporter exporter = new CSLModernMapExporter {
                    TargetDirectory = CSLModernMapConfig.LoadOrDefault().GetOutputDirPath() };
                ExportCompleted onCompleted = delegate(ExportSummary summary, Exception error)
                {
                    if (error != null)
                    {
                        LogExportFailure(error);
                        _isExporting = false; SetButtonsEnabled(true);
                        SetStatusNeutral(Translations.Translate("EXPORT_FAILED") + error.Message);
                        return;
                    }
                    RegisterExportDirectory(Path.GetDirectoryName(summary.Path));
                    _lastExport = summary; RefreshSummaryUI();
                    _isExporting = false;
                    SetButtonsEnabled(true);

                    string message = Translations.Translate("EXPORT_SUCCESS_STATUS");
                    if (viewerWarning != null) message += "\n" + viewerWarning;
                    message += "\n" + summary.Path + ExportWarningText();
                    if (viewerWarning == null) SetStatus(message, false);
                    else SetStatusNeutral(message);
                    if (openViewer && viewerWarning == null)
                    {
                        if (macAppPath != null) OpenMacViewer(macAppPath, summary.Path);
                        else OpenWindowsViewer(summary.Path);
                    }
                };
                if (withSatellite)
                    SatelliteExport.Begin(exporter.TargetDirectory, onCompleted, ReportExportProgress);
                else ExportTaskRunner.Begin(exporter, ReportExportProgress, onCompleted);
            }
            catch (Exception ex)
            {
                _isExporting = false; SetButtonsEnabled(true);
                LogExportFailure(ex);
                SetStatusNeutral(Translations.Translate("EXPORT_FAILED") + ex.Message);
            }
        }

        private static string ExportWarningText()
        { return _lastExport == null || _lastExport.Issues == 0 ? "" : "\n" + string.Format(Translations.Translate("EXPORT_WARNINGS"), _lastExport.Issues, _lastExport.FirstIssue); }

        private static void RefreshSummaryUI()
        {
            if (_lastExportLabel != null) _lastExportLabel.text = Translations.Translate("LAST_EXPORT") + (_lastExport == null
                ? Translations.Translate("NO_EXPORT_YET") : _lastExport.Time.ToString("yyyy-MM-dd HH:mm:ss") + "  " + Path.GetFileName(_lastExport.Path));
            if (_lastExportLabel != null && _lastExport != null) _lastExportLabel.tooltip = _lastExport.Path;
            if (_countsLabel != null) _countsLabel.text = Translations.Translate("LAST_COUNTS") + (_lastExport == null
                ? Translations.Translate("NO_EXPORT_YET") : string.Format(Translations.Translate("EXPORT_COUNTS"),
                    _lastExport.Nodes, _lastExport.Networks, _lastExport.Buildings, _lastExport.Stops, _lastExport.Lines));
            if (_rendererStatusLabel != null)
            {
                _rendererStatusLabel.text = Translations.Translate("RENDERER_STATUS") + _rendererStatusMessage;
                _rendererStatusLabel.tooltip = _rendererStatusMessage;
            }
        }

        private static PackageStatus? RefreshRendererStatus(out string macAppPath)
        {
            macAppPath = null;
            PackageStatus? status = null;
            try
            {
                if (IsMacClient)
                {
                    var app = MacRenderer.Find(CSLModernMapConfig.LoadOrDefault().GetOutputDirPath());
                    macAppPath = app?.PathName;
                    status = app == null ? PackageStatus.Missing :
                        app.NeedsUpdate(WindowsRenderer.Cmm12MinimumVersion) ? PackageStatus.Update : PackageStatus.Ready;
                }
                else status = new WindowsRenderer(GetModDirPath()).Status(WindowsRenderer.Cmm12MinimumVersion);

                _rendererStatusMessage = Translations.Translate(status == PackageStatus.Ready ? "RENDERER_INSTALLED"
                    : status == PackageStatus.Update ? "RENDERER_UPDATE_AVAILABLE" : "RENDERER_NOT_INSTALLED");
            }
            catch (Exception error) { _rendererStatusMessage = error.Message; }
            RefreshSummaryUI();
            return status;
        }

        private static void OpenWindowsViewer(string mapPath)
        {
            string saved = mapPath == null ? "" : Translations.Translate("EXPORT_SUCCESS_STATUS") + "\n" + mapPath + "\n";
            try
            {
                new WindowsRenderer(GetModDirPath()).Launch(mapPath);
                SetStatus(saved + Translations.Translate("VIEWER_OPEN_REQUESTED") + ExportWarningText(), false);
            }
            catch (Exception error)
            {
                AlgernonCommons.Logging.Error("[renderer]", error.ToString());
                SetStatus(saved + Translations.Translate("VIEWER_OPEN_FAILED") + "\n" + error.Message + ExportWarningText(), true);
            }
        }

        private static void OpenMacViewer(string appPath, string mapPath)
        {
            string saved = mapPath == null ? "" : Translations.Translate("EXPORT_SUCCESS_STATUS") + "\n" + mapPath + "\n";
            try
            {
                if (mapPath == null)
                    appPath = MacRenderer.Find(CSLModernMapConfig.LoadOrDefault().GetOutputDirPath())?.PathName;
                if (appPath == null)
                {
                    SetStatusNeutral(Translations.Translate("RENDERER_NOT_INSTALLED"));
                    return;
                }
                string arguments = "-n " + QuoteArgument(appPath);
                if (mapPath != null) arguments += " --args gui " + QuoteArgument(mapPath);
                using (Process open = Process.Start(new ProcessStartInfo("/usr/bin/open", arguments) { UseShellExecute = false }))
                {
                    open.WaitForExit();
                    if (open.ExitCode != 0) throw new InvalidOperationException("/usr/bin/open (" + open.ExitCode + ")");
                }
                SetStatus(saved + Translations.Translate("RENDERER_OPENED") + ExportWarningText(), false);
            }
            catch (Exception error)
            {
                SetStatus(saved + Translations.Translate("VIEWER_OPEN_FAILED") + "\n" + error.Message + ExportWarningText(), true);
            }
        }

        internal static void ReportExportProgress(int percent, string stageKey)
        {
            lock (ProgressLock)
            {
                if (percent > _progressPercent)
                {
                    _progressPercent = Math.Min(100, percent);
                }
                _pendingProgressStage = stageKey;
            }
        }

        private const string MAC_GUIDE_RESOURCE = "CSLModernMap.mac-guide.html";

        private static string MaterializeMacGuide(string outputDir)
        {
            Directory.CreateDirectory(outputDir);
            string target = Path.Combine(outputDir, "mac-guide.html");
            using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(MAC_GUIDE_RESOURCE))
            using (StreamReader reader = new StreamReader(stream))
            {
                string html = reader.ReadToEnd().Replace("{{LANG}}", GuideLanguageCode());
                File.WriteAllText(target, html);
            }
            return target;
        }

        /// <summary>
        /// 安装指南页面用的语言码：页面只备了中英两套文案，所以这里也只归成两种——
        /// 中文落中文，其余语言（含日、德等第三种语言）一律落英文。
        /// 取“当前生效语言”而非用户存的设置值：用户选“跟随系统”时 CurrentLanguage 会是
        /// "default"，拿它判断会让英文用户也看到中文页面。
        /// </summary>
        private static string GuideLanguageCode() =>
            Translations.ActiveLanguageCode.StartsWith("zh", StringComparison.OrdinalIgnoreCase)
                ? "zh-CN"
                : "en";

        /// <summary>为 ProcessStartInfo.Arguments 编码单个参数（不经 shell 拼接执行）。</summary>
        private static string QuoteArgument(string value)
        {
            if (value == null)
            {
                return "\"\"";
            }
            return "\"" + value.Replace("\"", "\\\"") + "\"";
        }

        /// <summary>
        /// 定位 Mod 安装目录。参考 CSLMapView：用 PluginManager 找 modPath，
        /// 比 Assembly.GetExecutingAssembly().Location 可靠（游戏内 Location 可能不指向安装目录）。
        /// </summary>
        private static string GetModDirPath()
        {
            try
            {
                foreach (PluginManager.PluginInfo plugin in Singleton<PluginManager>.instance.GetPluginsInfo())
                {
                    string assemblies = plugin.assembliesString;
                    if (assemblies != null
                        && assemblies.IndexOf("CSLModernMap", StringComparison.OrdinalIgnoreCase) >= 0
                        && !string.IsNullOrEmpty(plugin.modPath))
                    {
                        return plugin.modPath;
                    }
                }
            }
            catch
            {
            }

            throw new DirectoryNotFoundException("CSLModernMap installation directory was not found");
        }

        /// <summary>状态标签：成功绿 / 失败红。</summary>
        public static void SetStatus(string message, bool error)
        {
            _statusMessage = message;
            _statusColor = error ? new Color32(255, 96, 96, 255) : new Color32(0, 255, 128, 255);
            RefreshStatusUI();
        }

        /// <summary>状态标签：中性提示（金色，如「导出中…」）。</summary>
        private static void SetStatusNeutral(string message)
        {
            _statusMessage = message; _statusColor = new Color32(255, 215, 0, 255);
            RefreshStatusUI();
        }

        private static void RefreshStatusUI()
        {
            if (_statusLabel == null) return;
            try
            {
                _statusLabel.text = _statusMessage.Length > 320 ? _statusMessage.Substring(0, 320) + "…" : _statusMessage;
                _statusLabel.tooltip = _statusMessage;
                _statusLabel.textColor = _statusColor;
            }
            catch
            {
            }
        }

        /// <summary>任务期间禁用导出及安装按钮。</summary>
        private static void SetButtonsEnabled(bool enabled)
        {
            try
            {
                if (!object.ReferenceEquals(_exportButton, null))
                {
                    _exportButton.isEnabled = enabled;
                }
                if (!object.ReferenceEquals(_rendererButton, null))
                {
                    _rendererButton.isEnabled = enabled;
                }
                if (!object.ReferenceEquals(_openRendererButton, null))
                {
                    _openRendererButton.isEnabled = enabled;
                }
                if (!object.ReferenceEquals(_installRendererButton, null))
                {
                    _installRendererButton.isEnabled = enabled;
                }
            }
            catch
            {
            }
        }

    }
}
