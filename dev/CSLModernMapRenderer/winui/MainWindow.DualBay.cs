#if DEBUG
using System.Diagnostics;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Automation.Provider;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using RibbonSpace;
using RibbonSpace.Controls;
using Windows.System;

namespace CSLModernMapWinUI;

// 仅在本地双湾市工作目录执行固定流程，不接收外部命令。
internal static class DualBay
{
    internal static string? Directory { get; private set; }
    internal static string Map => Path.Combine(Directory!, "双湾市.cmm");

    internal static void Configure(string[] args)
    {
        if (Environment.GetEnvironmentVariable("CSLMM_DUALBAY") != "1") return;
        var root = new DirectoryInfo(Environment.CurrentDirectory);
        if (root.Parent?.Parent?.Name != "dualbay-work" || !root.Parent.Name.StartsWith("winui-", StringComparison.Ordinal) ||
            UserData.DirectoryPath != Path.Combine(root.FullName, "UserData") ||
            args.Any(arg => arg != "gui" && arg != Path.Combine(root.FullName, "双湾市.cmm") &&
                arg != Path.Combine(root.FullName, "broken.cmm")))
            throw new InvalidOperationException("DualBay requires a private workspace.");
        Directory = root.FullName;
        // 迁移可能清理旧文件。仅提供隔离目录，禁止后续 Prepare 从真实引擎目录迁入。
        if (root.Name == "recent-upgrade" && args.Length == 0)
            UserData.Migrate(UserData.DirectoryPath, [Directory], Directory, Path.Combine(Directory, "preferences"));
        if (!File.Exists(Path.Combine(UserData.DirectoryPath, "settings.json")))
            throw new InvalidOperationException("DualBay profile was not prepared.");
    }

    internal static void Invoke(Control target)
    {
        if (!target.IsEnabled || target.Visibility != Visibility.Visible ||
            FrameworkElementAutomationPeer.CreatePeerForElement(target)?.GetPattern(PatternInterface.Invoke) is not IInvokeProvider action)
            throw new InvalidOperationException($"Cannot invoke {target.GetType().Name} {target.Name}");
        action.Invoke();
    }
}

public sealed partial class MainWindow
{
    private async Task RunDualBayAsync()
    {
        var start = Stopwatch.StartNew();
        var steps = new List<object>();
        var stage = "startup";
        string? error = null;
        void Record(object? detail = null) => steps.Add(new { stage, ms = start.ElapsedMilliseconds,
            epoch = _engineDocumentEpoch, context = _context, detail });

        void Commands(bool loaded)
        {
            stage = loaded ? "commands-map" : "commands-empty";
            var enabled = _commands.Keys.Where(id => CommandEnabled(id, _commands[id])).Order().ToArray();
            Record(new { enabled, disabled = _commands.Count - enabled.Length });
            if (!enabled.Contains("file.open") || !enabled.Contains("file.open_city") ||
                enabled.Contains("map.export") != loaded || enabled.Contains("map.save_png") != loaded)
                throw new InvalidDataException("Unexpected open or export availability");
        }

        async Task Wait(Func<bool> ready, bool expectError = false)
        {
            var until = start.Elapsed + TimeSpan.FromSeconds(25);
            while (!ready())
            {
                if (!expectError && OperationError.IsOpen && OperationError.Severity == InfoBarSeverity.Error)
                    throw new InvalidOperationException(OperationError.Message);
                if (start.Elapsed >= until) throw new TimeoutException($"{stage} / {_mapTask.Phase} / {StatusText.Text}");
                await Task.Delay(40);
            }
        }

        async Task Open(string name, Action? activate = null)
        {
            stage = name;
            int epoch = activate is null ? 0 : _engineDocumentEpoch;
            activate?.Invoke();
            if (name == "metro-city-picker")
            {
                Button? discard = null;
                await Wait(() => (discard = VisualTreeHelper.GetOpenPopupsForXamlRoot(Root.XamlRoot)
                    .SelectMany(popup => Descendants(popup.Child)).OfType<Button>()
                    .SingleOrDefault(button => button.Name == "SecondaryButton" &&
                        button.Content?.ToString() == RmpText("Discard"))) is not null);
                Record("discard generated draft");
                DualBay.Invoke(discard!);
            }
            await Wait(() => _engineDocumentEpoch > epoch && _documentEnabled && _mapTask.Phase == MapTaskPhase.Ready &&
                !string.IsNullOrEmpty(_sceneId) && _completeScene == (_sceneId, _revision) &&
                _presentedGuideScene == (_sceneId, _revision) && MapView.Visibility == Visibility.Visible &&
                !OperationError.IsOpen, name == "recovery");
            var city = _snapshot.GetProperty("cityInfo").GetProperty("name").GetString();
            if (city != "双湾市" || _arguments.Last() != DualBay.Map || _context != "map")
                throw new InvalidDataException("Wrong city or workspace");
            Record(new { city, scene = _sceneId, revision = _revision });
        }

        async Task CheckAppearance()
        {
            stage = "range-previews";
            var profile = await _engine.RequestAsync("getRangeProfile");
            var previews = profile.GetProperty("previews");
            var city = previews.GetProperty("city").GetString()!;
            var world = previews.GetProperty("world").GetString()!;
            if (!PreviewImages.IsVectorThumbnail(new Uri(city)) || !PreviewImages.IsVectorThumbnail(new Uri(world)))
                throw new InvalidDataException("Expected vector range previews");
            if (city != world && await PreviewImages.LoadAsync(city) is not { PixelWidth: > 0, PixelHeight: > 0 })
                throw new InvalidDataException("City range preview did not load");
            var range = new MapRangePreview(176);
            await range.LoadAsync(profile, () => true, () => { });
            if (!range.HasMap) throw new InvalidDataException("Range overview did not load");
            Record();

            stage = "theme-groups";
            var groups = _themeChoices.GroupBy(item => item.Category).Select(group => group.Count()).ToArray();
            if (!groups.SequenceEqual(new[] { 6, 6 }) || _themeChoices[0].GalleryName != _themeChoices[6].GalleryName)
                throw new InvalidDataException("Unexpected light/dark gallery groups");
            Record(groups);

            IEnumerable<DependencyObject> Controls() => VisualTreeHelper.GetOpenPopupsForXamlRoot(Root.XamlRoot)
                .SelectMany(popup => Descendants(popup.Child));
            async Task<Button> ButtonFor(string name)
            {
                Button? target = null;
                await Wait(() => (target = Controls().OfType<Button>().FirstOrDefault(b =>
                    b.Name == name && b.IsEnabled && b.ActualWidth > 0)) is not null);
                return target!;
            }
            async Task Settings(bool enabled)
            {
                var action = ShowThemeAppearanceAsync();
                var target = await ButtonFor("PrimaryButton");
                var sync = Controls().OfType<ToggleSwitch>().Single();
                if (Controls().OfType<ComboBox>().Count() != 2)
                    throw new InvalidDataException("Expected both theme switching policies in Map Appearance");
                if (!sync.IsOn) throw new InvalidDataException("Expected sync to start enabled");
                sync.IsOn = enabled;
                DualBay.Invoke(target);
                await action;
                Record();
            }
            async Task Answer(string button, bool remember, string first, string second)
            {
                var target = await ButtonFor(button);
                Image[] images = [];
                await Wait(() => (images = Controls().OfType<Image>().ToArray()).Length == 2 &&
                    images.All(img => img.ActualWidth > 0 && img.Source is Microsoft.UI.Xaml.Media.Imaging.BitmapImage { PixelWidth: > 0 }));
                var ids = images.Select(img => (string)img.Tag).ToArray();
                if (!ids.SequenceEqual(new[] { first, second })) throw new InvalidDataException("Wrong preview order");
                var primary = (await ButtonFor("PrimaryButton")).Content?.ToString();
                var secondary = (await ButtonFor("SecondaryButton")).Content?.ToString();
                if (string.IsNullOrEmpty(primary) || string.IsNullOrEmpty(secondary) || primary == secondary)
                    throw new InvalidDataException("Ambiguous map choice");
                Controls().OfType<CheckBox>().Single().IsChecked = remember;
                Record(new { primary, secondary, ids, button });
                DualBay.Invoke(target);
                await Wait(() => !_appearanceDialog && !_appearancePending);
            }
            Task Applied(string id) => Wait(() => !_mapTask.Active && !_appearancePending &&
                _snapshot.GetProperty("theme").GetString() == id);
            stage = "theme-preset-previews";
            var presets = _themeChoices.Where(choice => choice.Group != "personal").ToArray();
            foreach (var choice in presets)
            {
                if (choice.Id == "satellite")
                {
                    if (choice.Preview?.UriSource?.AbsolutePath != "/Assets/Themes/satellite.png")
                        throw new InvalidDataException("Expected the bundled satellite PNG");
                    continue;
                }
                if (choice.VectorPreviewError is not { } loading)
                    throw new InvalidDataException($"Expected a vector preview for {choice.Id}");
                if (await loading is { } error)
                    throw new InvalidDataException($"Could not load {choice.Id}: {error}");
                if (choice.Preview is not { PixelWidth: > 0, PixelHeight: > 0 })
                    throw new InvalidDataException($"Empty preview for {choice.Id}");
            }
            Record(new { count = presets.Length });

            stage = "theme-appearance-settings";
            await Settings(true);
            var initial = WindowDark ? ElementTheme.Dark : ElementTheme.Light;
            var opposite = WindowDark ? ElementTheme.Light : ElementTheme.Dark;
            var match = WindowDark ? "bright_dark" : "bright";
            var mismatch = WindowDark ? "bright" : "bright_dark";
            stage = "theme-manual-match";
            var action = SetMapThemeAsync(mismatch);
            await Answer("SecondaryButton", false, mismatch, match);
            await action;
            await Applied(match);
            stage = "theme-window-keep";
            Root.RequestedTheme = opposite;
            await Answer("SecondaryButton", false, mismatch, match);
            await Applied(match);
            stage = "theme-window-already-matches";
            Root.RequestedTheme = initial;
            await Wait(() => Root.ActualTheme == initial && _lastWindowDark == WindowDark && !_appearancePending);
            stage = "theme-window-switch";
            Root.RequestedTheme = opposite;
            await Answer("PrimaryButton", true, mismatch, match);
            await Applied(mismatch);
            stage = "theme-window-auto";
            Root.RequestedTheme = initial;
            await Applied(match);
            Record(match);
            stage = "theme-manual-keep";
            action = SetMapThemeAsync(mismatch);
            await Answer("PrimaryButton", true, mismatch, match);
            await action;
            await Applied(mismatch);
            var settings = await _engine.RequestAsync("getThemeAppearance");
            if (!settings.GetProperty("sync").GetBoolean() || settings.GetProperty("manual").GetString() != "keep"
                || settings.GetProperty("system").GetString() != "switch")
                throw new InvalidDataException("Appearance settings did not persist");
            stage = "theme-remembered";
            await SetMapThemeAsync(match);
            await Applied(match);
            await SetMapThemeAsync(mismatch);
            await Applied(mismatch);
            Record(mismatch);
            stage = "theme-personal-pair";
            await _engine.RequestAsync("setField", new { key = "label.size.road", value = 16, documentEpoch = _engineDocumentEpoch });
            await RefreshSnapshotAsync();
            if (_themeChoices.Count(t => t.Group == "personal") != 2)
                throw new InvalidDataException("Expected two personal themes");
            await Settings(false);
            settings = await _engine.RequestAsync("getThemeAppearance");
            if (settings.GetProperty("manual").GetString() != "keep" || settings.GetProperty("system").GetString() != "switch"
                || settings.GetProperty("sync").GetBoolean() || string.IsNullOrEmpty(settings.GetProperty("partner").GetString()))
                throw new InvalidDataException("The sync toggle changed appearance preferences or the personal pair");
            stage = "theme-personal-previews";
            await _engine.RequestAsync("setThemeAppearance", new { manual = "ask", documentEpoch = _engineDocumentEpoch });
            var personal = settings.GetProperty("theme").GetString()!;
            var partner = settings.GetProperty("partner").GetString()!;
            await SetMapThemeAsync(match);
            await Applied(match);
            action = SetMapThemeAsync(personal);
            await Answer("SecondaryButton", false, personal, partner);
            await action;
            await Applied(partner);

            stage = "theme-pairing-choice";
            async Task<string> SavePersonal(string preset, string name)
            {
                var epoch = _engineDocumentEpoch;
                var draft = await _engine.RequestAsync("newThemeDraft", new { baseTheme = preset, documentEpoch = epoch });
                var result = await _engine.RequestAsync("commitThemeDraft", new
                {
                    theme = draft.GetProperty("theme"), baseTheme = preset, data = draft.GetProperty("data"),
                    settingsRevision = draft.GetProperty("settingsRevision"), name, documentEpoch = epoch, @new = true
                });
                return result.GetProperty("theme").GetString()!;
            }
            await SavePersonal("vintage_dark", "Night A");
            var chosen = await SavePersonal("vintage_dark", "Night B");
            await SavePersonal("vintage", "Day");
            await RefreshSnapshotAsync();
            if (!_themePairingButtons.Any(button => button.Visibility == Visibility.Visible))
                throw new InvalidDataException("Missing the ambiguous pairing action");
            action = ShowThemePairingAsync();
            ComboBox? chooser = null;
            await Wait(() => (chooser = Controls().OfType<ComboBox>().FirstOrDefault()) is not null);
            if (chooser!.Items.Count != 2 || chooser.SelectedIndex >= 0)
                throw new InvalidDataException("Expected an explicit choice between two matching themes");
            chooser.SelectedItem = chooser.Items.OfType<ComboBoxItem>().Single(item => (string)item.Tag == chosen);
            DualBay.Invoke(await ButtonFor("PrimaryButton"));
            await action;
            settings = await _engine.RequestAsync("getThemeAppearance");
            if (settings.GetProperty("partner").GetString() != chosen
                || _themePairingButtons.Any(button => button.Visibility == Visibility.Visible))
                throw new InvalidDataException("The selected pair did not resolve the ambiguity");
            Record();
        }

        async Task Inspect()
        {
            stage = "zoom";
            var web = MapView.CoreWebView2;
            const string scale = "document.querySelector('.maplibregl-ctrl-scale').textContent";
            var before = await web.ExecuteScriptAsync(scale);
            await web.ExecuteScriptAsync("document.querySelector('.preview-map-zoom button').click()");
            var after = before;
            for (int i = 0; i < 50 && after == before; ++i)
            {
                await Task.Delay(60);
                after = await web.ExecuteScriptAsync(scale);
            }
            if (before == after || before == "null" || after == "null") throw new InvalidDataException("Map scale did not change");
            Record(new { before, after });

            stage = "building-list";
            DualBay.Invoke(BuildingListButton);
            await Wait(() => _buildingList is not null && !_buildingListLoading);
            var list = Descendants(_buildingList!).OfType<ListView>().Single();
            var item = list.Items.Cast<BuildingListItem>().Single(row => row.Id == 103 && row.Name == "双湾医院");
            Record(new { rows = list.Items.Count });
            stage = "select-building";
            list.SelectedItem = item;
            await Wait(() => _inspectorOpen && _inspectorModel.HasValue && _inspectorSelection is { } selection &&
                selection.GetProperty("properties").GetProperty("buildingId").GetInt32() == item.Id);
            Record(new { item.Id, item.Name });
            CloseBuildingList();
        }

        async Task ExploreMap()
        {
            bool Ready() => PreviewInteractive && !_mapTask.Active && _completeScene == (_sceneId, _revision)
                && _presentedGuideScene == (_sceneId, _revision) && MapView.Visibility == Visibility.Visible;
            stage = "map.refresh_preview";
            var previous = (_sceneId, _revision);
            await ExecuteCommandAsync(stage);
            await Wait(() => previous != (_sceneId, _revision) && Ready());
            Record(new { scene = _sceneId, revision = _revision });

            int Rotation() => _snapshot.GetProperty("output").GetProperty("rotation").GetInt32();
            int initial = Rotation();
            foreach (var (command, expected) in new[] { ("map.rotate_clockwise", (initial + 90) % 360),
                ("map.rotate_counterclockwise", initial) })
            {
                stage = command;
                await ExecuteCommandAsync(stage);
                if (Rotation() != expected) throw new InvalidDataException($"Unexpected rotation {Rotation()}");
                Record(Rotation());
            }

            stage = "style.edit_theme";
            var theme = _snapshot.GetProperty("theme").GetString();
            var edit = ExecuteCommandAsync(stage);
            await Wait(() => _themeEditor is { PropertiesContent.IsLoaded: true, IsBusy: false } && _themeEditor.SelectedThemeId == theme);
            Record(theme);
            stage = "theme-close";
            if (!await _themeEditor!.RequestCloseAsync()) throw new InvalidOperationException("Theme editor did not close");
            await edit;
            await Wait(() => _themeEditor is null && _snapshot.GetProperty("theme").GetString() == theme && Ready());
            Record(theme);

            foreach (var (command, context) in new[] { ("view.transit", "transit"), ("view.transit.close", "map"),
                ("view.metro", "metro"), ("view.metro.close", "map") })
            {
                stage = command;
                await ExecuteCommandAsync(stage);
                await Wait(() => _context == context && (context == "metro"
                    ? RmpWorkspace.Visibility == Visibility.Visible && !RmpBlocked && _rmpView?.IsReady == true
                    : RmpWorkspace.Visibility == Visibility.Collapsed && Ready()));
                Record();
            }
            var modes = ((MenuFlyout)WorkspaceModeButton.Flyout).Items.OfType<RadioMenuFlyoutItem>();
            foreach (var mode in new[] { "Ribbon_Simplified", "Ribbon_Classic", "Workspace_Immersive" })
            {
                stage = mode;
                var item = modes.Single(item => item.IsEnabled && item.Text == UiLanguage.Text(mode));
                var peer = FrameworkElementAutomationPeer.CreatePeerForElement(item);
                if (peer.GetPattern(PatternInterface.SelectionItem) is ISelectionItemProvider selection) selection.Select();
                else ((IToggleProvider)peer.GetPattern(PatternInterface.Toggle)).Toggle();
                await Wait(() => mode == "Workspace_Immersive" ? _immersive && Ribbon.Visibility == Visibility.Collapsed
                    : Ribbon.DisplayMode == (mode == "Ribbon_Simplified" ? RibbonDisplayMode.Simplified : RibbonDisplayMode.Classic));
                Record();
            }
            stage = "exit-immersive";
            DualBay.Invoke(ExitImmersiveButton);
            await Wait(() => !_immersive && Ribbon.Visibility == Visibility.Visible && Ready());
            Record();
        }

        try
        {
            var args = Environment.GetCommandLineArgs()[1..];
            if (args is [] or ["gui"])
            {
                stage = args.Length == 0 ? "empty" : "gui-empty";
                await Wait(() => !_refreshingRecentExport && EmptyMapActions.Visibility == Visibility.Visible &&
                    _mapTask.Phase == MapTaskPhase.Empty && !StatusSpinner.IsActive);
                if (OpenRecentExport.IsEnabled != (args.Length > 0) || !OpenRecentExportFile.IsEnabled)
                    throw new InvalidDataException("Wrong empty-state actions");
                var entry = Path.GetFileName(DualBay.Directory!);
                if (_recentPaths is null || !_recentPaths.SequenceEqual(entry.StartsWith("recent-") ? [DualBay.Map] : Array.Empty<string>()) ||
                    _recentExport is not null && _recentExport.MapFile.FullName != DualBay.Map)
                    throw new InvalidDataException("Unexpected recent files");
                Record(new { message = RecentExportDetails.Text, recent = _recentPaths.Length,
                    latest = _recentExport?.MapFile.Name });
                if (entry == "empty-picker") Commands(false);
                void CtrlO()
                {
                    _ = Root.KeyboardAccelerators.Single(key => key.Key == VirtualKey.O && key.Modifiers == VirtualKeyModifiers.Control && key.IsEnabled);
                    _ = ExecuteCommandAsync("file.open");
                }
                await Open(entry, entry switch
                {
                    "latest-export" => () => DualBay.Invoke(OpenRecentExport),
                    "empty-picker" => () => DualBay.Invoke(OpenRecentExportFile),
                    "ribbon-picker" => () => DualBay.Invoke(_commands["file.open_city"].Controls.OfType<RibbonButton>().Single()),
                    "file-menu-picker" => () => DualBay.Invoke(_workspaceOpenMenu!),
                    "ctrl-o" => CtrlO,
                    "recent-ribbon" => () => DualBay.Invoke(_recentMenu!.Items.OfType<MenuFlyoutItem>().Single()),
                    "recent-menu" or "recent-upgrade" => () => DualBay.Invoke(_fileRecentMenu.Items.OfType<MenuFlyoutItem>().Single()),
                    _ => throw new InvalidDataException(entry)
                });
                if (entry == "recent-upgrade")
                {
                    stage = "upgraded-settings";
                    Record(new {
                        language = UiLanguage.Language, buildings = LayerVisible("building"),
                        rotation = _snapshot.GetProperty("output").GetProperty("rotation").GetInt32(),
                        mask = _snapshot.GetProperty("transitOptions").GetProperty("transit_mask").GetDouble(),
                        spacing = _snapshot.GetProperty("metroOptions").GetProperty("spacing").GetInt32(),
                        theme = _snapshot.GetProperty("theme").GetString(),
                        error = _snapshot.GetProperty("themeLoadError").GetString()
                    });
                    stage = "map.rotate_clockwise";
                    await ExecuteCommandAsync(stage);
                    Record(_snapshot.GetProperty("output").GetProperty("rotation").GetInt32());
                }
                if (entry == "empty-picker")
                {
                    Commands(true);
                    stage = "transit";
                    await ExecuteCommandAsync("view.transit");
                    await Wait(() => _context == "transit" && !_mapTask.Active && _completeScene == (_sceneId, _revision));
                    Record();
                    await Open("transit-picker", () => DualBay.Invoke(_workspaceOpenMenu!));
                    stage = "metro";
                    await ExecuteCommandAsync("view.metro");
                    await Wait(() => _context == "metro" && !RmpBlocked && _rmpView?.IsReady == true);
                    Record();
                    await Open("metro-city-picker", () => DualBay.Invoke(_openCityMenu!));
                }
            }
            else if (Path.GetFileName(args[^1]) == "broken.cmm")
            {
                stage = "broken";
                await Wait(() => _mapTask.Phase == MapTaskPhase.Error && OperationError.IsOpen && !StatusSpinner.IsActive, true);
                if (!OperationError.Message.Contains("CMM")) throw new InvalidDataException(OperationError.Message);
                Record(OperationError.Message);
                var epoch = _engineDocumentEpoch;
                stage = "retry";
                DualBay.Invoke(((StackPanel)OperationError.Content).Children.OfType<Button>().First());
                await Wait(() => _engineDocumentEpoch > epoch && _mapTask.Phase == MapTaskPhase.Error &&
                    OperationError.IsOpen && !StatusSpinner.IsActive, true);
                Record(OperationError.Message);
                stage = "future-version";
                epoch = _engineDocumentEpoch;
                await OpenPathAsync(Path.Combine(DualBay.Directory!, "future.cmm"));
                await Wait(() => _engineDocumentEpoch > epoch && _mapTask.Phase == MapTaskPhase.Error &&
                    OperationError.IsOpen && !StatusSpinner.IsActive, true);
                if (!OperationError.Message.Contains("cmm9.0")) throw new InvalidDataException(OperationError.Message);
                Record(OperationError.Message);
                await Open("recovery", () => DualBay.Invoke(OpenRecentExportFile));
                await Inspect();
            }
            else
            {
                await Open(args.Length == 1 ? "path" : "gui-path");
                if (Path.GetFileName(DualBay.Directory) == "appearance") await CheckAppearance();
                else if (args.Length == 2) await ExploreMap();
                else
                {
                    stage = "buildings-off";
                    if (!LayerVisible("building")) throw new InvalidDataException("Building layer initially hidden");
                    Ribbon.SelectedTab = _layersTab!;
                    DualBay.Invoke(_layerButtons["building"]);
                    await Wait(() => !LayerVisible("building"));
                    await FlushLayerWritesAsync();
                    await Wait(() => !LayerVisible("building") && !_mapTask.Active);
                    Record();
                    stage = "compatibility-image";
                    await FailPreviewAsync(new InvalidOperationException("DualBay preview interruption"), stage);
                    await Wait(() => CompatibilitySurface.Visibility == Visibility.Visible &&
                        CompatibilityImage.Source is not null && _compatibilityRequestId is null &&
                        OperationError.Severity == InfoBarSeverity.Warning, true);
                    Record(OperationError.Message);
                    stage = "png";
                    _ = ExecuteCommandAsync("map.save_png");
                    await Wait(() => _exportWindow is not null && _exportWindow.IsLoaded);
                    var export = _exportWindow!;
                    await export.DualBayPngAsync();
                    await Wait(() => export.DualBayPngWritten);
                    Record();
                    await export.CloseDualBayAsync();
                    stage = "restore-interactive";
                    DualBay.Invoke(CompatibilityRetry);
                    await Wait(() => PreviewInteractive && !_mapTask.Active && MapView.Visibility == Visibility.Visible &&
                        _completeScene == (_sceneId, _revision) && _presentedGuideScene == (_sceneId, _revision));
                    if (LayerVisible("building") || CompatibilityImage.Source is not null)
                        throw new InvalidDataException("Wrong layers or surface after preview recovery");
                    Record();
                }
            }
        }
        catch (Exception failure) { error = failure.ToString(); }
        var commands = _commands.Keys.Order().ToArray();
        File.WriteAllText(Path.Combine(DualBay.Directory!, "result.json"),
            JsonSerializer.Serialize(new { steps, commands, error, stage }));
        _allowMainClose = true;
        Close();
    }

    private static IEnumerable<DependencyObject> Descendants(DependencyObject parent)
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(parent); ++i)
        {
            var child = VisualTreeHelper.GetChild(parent, i);
            yield return child;
            foreach (var inner in Descendants(child)) yield return inner;
        }
    }
}

internal sealed partial class ExportWindow
{
    private static string DualBayPng => Path.Combine(DualBay.Directory!, "desktop.png");
    internal bool DualBayPngWritten => !_busy && _latestResultPath == DualBayPng;
    internal Task CloseDualBayAsync() => _window.RequestCloseAsync();
    internal async Task DualBayPngAsync()
    {
        if (SelectedFormat != "PNG" || _context != "normal") throw new InvalidDataException("Expected an ordinary map PNG");
        _autoOpen.IsChecked = false;
        _size.Value = 2048;
        await StartExportAsync(DualBayPng);
    }
}
#endif
