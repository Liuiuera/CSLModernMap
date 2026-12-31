// 初始化主窗口并连接主要界面事件。
using System.Collections.ObjectModel;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Navigation;
using Microsoft.UI.Xaml.Input;
using Microsoft.Web.WebView2.Core;
using RibbonSpace;
using RibbonSpace.Controls;
using Windows.System;
using Windows.Storage.Pickers;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow : Window
{
    private readonly EngineClient _engine;
    private readonly string _ribbonLayoutDirectory = UserData.DirectoryPath;
    private bool _showLanguageNotice;
    private bool _initialized;
    private string[] _arguments;
    private readonly Dictionary<string, RibbonSplitButton> _layerButtons = new();
    private readonly List<Control> _documentControls = new();
    private JsonElement _snapshot;
    private int _engineDocumentEpoch;
    private JsonElement? _selectedBounds;
    private string? _selectedRegionSource;
    private string _sceneId = "";
    private int _revision;
    private bool _viewerReady;
    private bool _awaitingScene;
    private bool _closing;
    private ThemeGalleryBinding? _themeGalleries;
    private RibbonGallery? _poiGallery;
    private readonly ObservableCollection<PoiStyleChoice> _poiChoices = new();
    private readonly ObservableCollection<ThemeGalleryChoice> _themeChoices = new();
    private bool _syncingPoiGallery;
    private MenuFlyout? _recentMenu;
    private RibbonTab? _transitTab;
    private RibbonTab? _metroTab;
    private RibbonGroup? _metroOutputGroup;
    private RibbonGroup? _transitOutputGroup;
    private RibbonGroup? _transitCloseGroup;
    private RibbonGroup? _metroCloseGroup;
    private string _context = "map";
    private ThemeEditorDialog? _themeEditor;
    private string _themeLoadErrorShown = "";
    private PoiMappingDialog? _poiEditor;

    internal MainWindow(string[] arguments, EngineClient engine, Exception? startupError, bool showLanguageNotice = false)
    {
        _engine = engine;
        _arguments = arguments;
        _previewQuality = UserData.ReadPreviewQuality(_ribbonLayoutDirectory);
        _showLanguageNotice = showLanguageNotice;
        _ = UiLanguage.Language;
        try { InitializeComponent(); }
        catch (Exception ex) { StartupTrace.Write("MainWindow XAML exception: " + ex); throw; }

        _artworkDraftScroll.Content = _artworkDraftPanel;
        Title = "CSLModernMap";
        SizeInitialWindow();
        // 主题变化通知中避免重写功能区资源。
        Root.ActualThemeChanged += (_, _) => Root.DispatcherQueue.TryEnqueue(() =>
        {
            ApplyRibbonColors();
            SendPreviewAppearance();
        });
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(AppTitleBar);
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "app.ico"));
        SystemBackdrop = new WorkspaceBackdrop();

        BuildRibbon();
        LanguageName.Text = UiLanguage.Options.First(option => option.code == UiLanguage.Language).nativeName;
        var languageLabel = UiLanguage.Text("MainWindow_xaml_BuildRibbon_3D13868593") + " / Language";
        ToolTipService.SetToolTip(LanguageButton, languageLabel);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(LanguageButton, languageLabel);
        LanguageButton.Click += async (_, _) => await ExecuteCommandAsync("app.language");
        RegisterCommand("app.language", ChangeLanguageAsync, false, LanguageButton);
        BuildFileMenu();
        BuildWorkspaceCommands();
        ShowMapOverview();
        ChangeInspectorContext();
        OpenRecentExport.Click += async (_, _) => await RunAsync(OpenRecentExportAsync);
        OpenRecentExportFile.Click += async (_, _) => await RunAsync(OpenCityAsync);
        Activated += (_, args) =>
        {
            if (args.WindowActivationState != WindowActivationState.Deactivated)
                _ = RunAsync(RefreshRecentExportAsync);
        };
        OutsideTerrainNotice.Message = QualityText("OutsideHint") + " " + QualityText("OutsideMemory");
        OutsideTerrainNotice.CloseButtonClick += (_, _) => _outsideNoticeDismissed = true;
        EnableOutsideTerrain.Content = QualityText("OutsideEnable");
        EnableOutsideTerrain.Click += async (_, _) => await RunAsync(() => ApplyOutsideTerrainAsync(true));
        MapOverlayCancel.Click += async (_, _) => await RunAsync(CancelCurrentTaskAsync);
        PreviewRetry.Click += async (_, _) => await RunAsync(RetryPreviewAsync);
        PreviewCancel.Click += (_, _) => DismissPreviewNotice();
        PreviewCompatibility.Click += async (_, _) => await RunAsync(EnableCompatibilityPreviewAsync);
        CompatibilityRetry.Click += async (_, _) => await RunAsync(RetryPreviewAsync);
        CompatibilitySurface.SizeChanged += (_, _) =>
        {
            CompatibilityImage.Width = CompatibilitySurface.ActualWidth;
            CompatibilityImage.Height = CompatibilitySurface.ActualHeight;
        };
        PreviewHtml.Click += async (_, _) => await RunAsync(OpenExternalPreviewAsync);

        OperationError.RegisterPropertyChangedCallback(InfoBar.MessageProperty, (_, _) => OperationError.Content = null);
        OperationError.Closed += (_, _) => { TryShowSimplifiedRibbonIntro(); TryShowMapInteractionGuide(); };
        MapReadNotice.Closed += (_, _) => { TryShowSimplifiedRibbonIntro(); TryShowMapInteractionGuide(); };
        OperationError.RegisterPropertyChangedCallback(InfoBar.SeverityProperty, (_, _) =>
        {
            if (OperationError.Severity != InfoBarSeverity.Error) OperationError.Content = null;
        });
        _engine.EventReceived += (name, payload) => Root.DispatcherQueue.TryEnqueue(() => HandleEngineEvent(name, payload));
        _engine.Faulted += failure => Root.DispatcherQueue.TryEnqueue(() =>
        {
            if (_closing) return;
            _rmpGeneration?.TrySetException(failure);
            _exportWindow?.HandleEngineFailure(failure);
            _engineBusy = false;
            _engineUnavailable = true;
            FinishOpenError(failure);
        });
        AppWindow.Closing += (sender, args) =>
        {
            if (_allowMainClose) return;
            args.Cancel = true;
            _ = RunAsync(CloseEditorsAndWindowAsync);
        };
        Closed += (_, _) => { _closing = true; _growthPreparation?.Cancel(); _growthTimer?.Stop(); CloseBuildingList(); _previewInstance++; _previewWait?.Cancel(); _contextWriteDelay?.Cancel(); _contextWriteDelay?.Dispose(); MapView.Close(); _rmpView?.Dispose(); _ = _engine.CloseAsync(); };
        Root.Loaded += async (_, _) =>
        {
            _lastWindowDark = WindowDark;
            Root.ActualThemeChanged += (_, _) =>
            {
                if (!_closing && !_appearancePending && _lastWindowDark != WindowDark)
                    _ = RunAsync(HandleWindowAppearanceAsync);
            };
            Root.XamlRoot.Changed += (_, _) => UpdateScaleAndLayout();
            UpdateScaleAndLayout();

            await InitializeAsync(startupError);
#if DEBUG
            if (DualBay.Directory is not null) await RunDualBayAsync();
#endif
        };
        Root.SizeChanged += (_, _) => UpdateScaleAndLayout();
    }

    private void UpdateScaleAndLayout()
    {
        var compact = Root.ActualWidth < 1080;
        ContextText.Visibility = MapToolbarHeader.ActualWidth < 900 ? Visibility.Collapsed : Visibility.Visible;
        InspectorColumn.Width = new GridLength(_immersive || _context == "metro" || compact || !_inspectorOpen ? 0 : 320);
        Grid.SetColumn(InspectorBorder, compact ? 1 : 2);
        Grid.SetColumnSpan(InspectorBorder, compact ? 2 : 1);
        InspectorBorder.HorizontalAlignment = compact ? HorizontalAlignment.Right : HorizontalAlignment.Stretch;
        InspectorBorder.Width = compact ? Math.Min(360, Math.Max(200, Root.ActualWidth - (_settingsOpen ? 260 : 40))) : double.NaN;
        InspectorBorder.Visibility = _immersive || _context == "metro" || !_inspectorOpen ? Visibility.Collapsed : Visibility.Visible;
        SettingsColumn.Width = new GridLength(!_immersive && _settingsOpen ? _cityArtwork ? 224 : Root.ActualWidth < 850 ? 240 : 290 : 0);
        SettingsBorder.Visibility = !_immersive && _settingsOpen ? Visibility.Visible : Visibility.Collapsed;
        InspectorCloseSlot.Visibility = InspectorEmptyClose.Visibility = compact ? Visibility.Visible : Visibility.Collapsed;
        InspectorToggle.Visibility = _context != "metro" ? Visibility.Visible : Visibility.Collapsed;
        UpdateSidebarToggle(SettingsToggle, _settingsOpen, "left", "Settings");
        UpdateSidebarToggle(InspectorToggle, _inspectorOpen, "right", "Inspector");
        LayoutToolbar();
    }

    private static void UpdateSidebarToggle(Button button, bool open, string side, string panel)
    {
        var action = open ? "Hide" : "Show";
        var label = UiLanguage.Text($"Sidebar_{action}{panel}");
        if (ToolTipService.GetToolTip(button) as string == label) return;
        button.Content = RibbonIcons.Named($"layout-sidebar-{side}-{(open ? "collapse" : "expand")}");
        ToolTipService.SetToolTip(button, label);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, label);
    }

    private void BuildRibbon()
    {
        // 本程序没有快速访问工具栏；默认开启时只会在左上角留下一个孤立的“自定义”箭头。
        Ribbon.IsQuickAccessVisible = false;
        var start = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_D2BB025A2E") };
        var city = Group(start, UiLanguage.Text("MainWindow_xaml_BuildRibbon_ED84A1665F"));
        AddButton(city, UiLanguage.Text("MainWindow_xaml_BuildRibbon_706866330A"), OpenCityAsync, "file.open_city", true, requiresDocument: false);
        _recentMenu = new MenuFlyout();
        var recent = new RibbonDropDownButton { Label = UiLanguage.Text("MainWindow_xaml_BuildRibbon_B6D7CBC94D"), Icon = RibbonIcons.Create("file.recent"),
            Flyout = _recentMenu, Size = RibbonItemSize.Medium };
        city.Items.Add(recent);
        RegisterRibbonColors(recent, recent.Icon, "PRIMARY");
        var output = OutputRibbonGroup.Create(UiLanguage.Text("MainWindow_xaml_BuildRibbon_FB04ADDB4C"));
        start.Groups.Add(output);
        AddButton(output, UiLanguage.Text("MainWindow_xaml_BuildRibbon_76420433F2"), ExportPngAsync, "map.save_png", true, key: VirtualKey.S);
        AddButton(output, UiLanguage.Text("Phone_Send"), ShowPhoneAsync, "map.send_phone", large: true);
        AddButton(output, UiLanguage.Text("MainWindow_xaml_BuildRibbon_C4A846B549"), ExportHtmlAsync, "create.web_map");
        Ribbon.Tabs.Add(start);

        var layers = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_F2926EB3BB") };
        _layersTab = layers;
        _layerContextGroup = Group(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_BFF8664A71"));
        _returnToMapLayers = new RibbonButton { Label = UiLanguage.Text("MainWindow_xaml_BuildRibbon_458B5F5678"), Icon = RibbonIcons.Create("view.context.close"),
            Size = RibbonItemSize.Medium };
        _returnToMapLayers.Click += async (_, _) => await RunAsync(async () =>
        {
            await LeaveContextAsync();
            Ribbon.SelectedTab = _layersTab;
        });
        _layerContextGroup.Items.Add(_returnToMapLayers);
        RegisterRibbonColors(_returnToMapLayers, _returnToMapLayers.Icon, "PRIMARY");
        _layerContextGroup.IsGroupVisible = false;
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_4E162D443D"), ("satellite", UiLanguage.Text("Satellite_LayerTitle")), ("terrain", UiLanguage.Text("MainWindow_xaml_BuildRibbon_51695AD45A")), ("water", UiLanguage.Text("MainWindow_xaml_BuildRibbon_207E6D1CF5")), ("forest", UiLanguage.Text("Forest_LayerTitle")),
            ("natural_landscape", UiLanguage.Text("Layer_NaturalLandscape")));
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_ED84A1665F"), ("road", UiLanguage.Text("MainWindow_xaml_BuildRibbon_A44C7BA211")), ("building", UiLanguage.Text("MainWindow_xaml_BuildRibbon_5B46860A8E")),
            ("railway", UiLanguage.Text("MainWindow_xaml_BuildRibbon_97492A0E5D")), ("built_area", UiLanguage.Text("MainWindow_xaml_BuildRibbon_433091EABE")), ("poi_area", UiLanguage.Text("MainWindow_xaml_BuildRibbon_AD68267D54")), ("traffic", UiLanguage.Text("MainWindow_xaml_BuildRibbon_18B9E17D3D")));
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_57F78BA1F9"), ("metro", UiLanguage.Text("MainWindow_xaml_BuildRibbon_1AB216CC0D")));
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_4F0C1E4BF0"), ("label", UiLanguage.Text("MainWindow_xaml_BuildRibbon_4F0C1E4BF0")));
        _facilitySelectionGroup = Group(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_4593C85D33"));
        _facilitySelectionGroup.IsGroupVisible = false;
        AddButton(_facilitySelectionGroup, UiLanguage.Text("MainWindow_xaml_BuildRibbon_803AA8753F"), ShowFacilitiesAsync, "layer.poi.facilities");
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_62AEEB8B65"), ("district", UiLanguage.Text("MainWindow_xaml_BuildRibbon_0983E2CCDD")), ("zone", UiLanguage.Text("MainWindow_xaml_BuildRibbon_8592878D7E")));
        AddLayerGroup(layers, UiLanguage.Text("MainWindow_xaml_BuildRibbon_D2909F1647"), ("watermark", UiLanguage.Text("MainWindow_xaml_BuildRibbon_AA9F217C81")));
        Ribbon.Tabs.Add(layers);

        var style = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_C8FFBDF157") };
        _themeGalleries = new ThemeGalleryBinding(_themeChoices,
            theme => RunAsync(() => SetMapThemeAsync(theme)), () => _artworkEditor);
        Group(start, UiLanguage.Text("MainWindow_xaml_BuildRibbon_8A0BB16307")).Items.Add(CreateThemeGallery());
        AddButton(Group(start, UiLanguage.Text("MainWindow_xaml_BuildRibbon_CA556628F1")), UiLanguage.Text("MainWindow_xaml_BuildRibbon_74F45217E6"), ChooseThemeEditorAsync, "style.edit_theme", true);
        var quickCreate = Group(start, UiLanguage.Text("MainWindow_xaml_BuildRibbon_A0709CF187"));
        AddButton(quickCreate, UiLanguage.Text("Growth_Title"), OpenGrowthAsync, "create.city_growth", true);
        AddButton(quickCreate, UiLanguage.Text("MainWindow_xaml_BuildRibbon_5A85707DE5"), EnterTransitAsync, "view.transit", true);
        AddButton(quickCreate, UiLanguage.Text("MainWindow_xaml_BuildRibbon_FA5D23884E"), EnterMetroAsync, "view.metro", true);
        AddButton(quickCreate, UiLanguage.Text("MainWindow_xaml_BuildRibbon_485DDBB48A"), PickRandomRegionAsync, "create.random_spot", true);
        start.Groups.Remove(output);
        start.Groups.Add(output);
        Group(style, UiLanguage.Text("MainWindow_xaml_BuildRibbon_8A0BB16307")).Items.Add(CreateThemeGallery());
        var styleEditing = Group(style, UiLanguage.Text("MainWindow_xaml_BuildRibbon_AB98197175"));
        AddButton(styleEditing, UiLanguage.Text("Artwork_Enter"), CreateCityArtworkAsync, "map.edit_city", true);
        AddButton(styleEditing, UiLanguage.Text("MainWindow_xaml_BuildRibbon_74F45217E6"), ChooseThemeEditorAsync, "style.edit_theme", true);
        const double poiCardWidth = 88;
        const int poiGalleryColumns = 3;
        // 三列之外还需要为卡片间距、翻页按钮和边框留出空间。
        _poiGallery = new RibbonGallery { ItemWidth = poiCardWidth, ItemHeight = 82,
            MinColumns = poiGalleryColumns, MaxColumns = poiGalleryColumns, DropDownColumns = poiGalleryColumns,
            Width = poiCardWidth * poiGalleryColumns + 28, HorizontalAlignment = HorizontalAlignment.Left,
            Label = UiLanguage.Text("MainWindow_xaml_BuildRibbon_5DFB5B81F2"),
            Size = RibbonItemSize.Large,
            ItemTemplate = (DataTemplate)Root.Resources["PoiStylePreviewTemplate"], ItemsSource = _poiChoices };
        ConfigureRibbonGalleryLayout(_poiGallery);
        ToolTipService.SetToolTip(_poiGallery, UiLanguage.Text("MainWindow_xaml_BuildRibbon_5DFB5B81F2"));
        _poiGallery.ItemClick += async (_, args) =>
        {
            if (_syncingPoiGallery || args.Item is not PoiStyleChoice choice) return;
            await UpdateFieldAsync("poi.set", choice.Id);
        };
        var poiSettings = Group(style, UiLanguage.Text("MainWindow_xaml_BuildRibbon_0BF8C392DA"));
        poiSettings.Items.Add(_poiGallery);
        AddButton(poiSettings, UiLanguage.Text("MainWindow_xaml_BuildRibbon_8CA4689CF5"), EditPoiMappingAsync, "tools.poi_mapping");
        AddButton(poiSettings, UiLanguage.Text("MainWindow_xaml_BuildRibbon_4F0C1E4BF0"), ShowMapPoiSettingsAsync, "settings.map_poi");
        Ribbon.Tabs.Add(style);

        var tools = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_7D3F1EFCF2") };
        AddButton(Group(tools, UiLanguage.Text("MainWindow_xaml_BuildRibbon_1AB216CC0D")), UiLanguage.Text("MainWindow_xaml_BuildRibbon_5A85707DE5"), EnterTransitAsync, "view.transit", true);
        AddButton(Group(tools, UiLanguage.Text("MainWindow_xaml_BuildRibbon_FA5D23884E")), UiLanguage.Text("MainWindow_xaml_BuildRibbon_FA5D23884E"), EnterMetroAsync, "view.metro", true);
        var createGroup = Group(tools, UiLanguage.Text("MainWindow_xaml_BuildRibbon_6BEB3C5ED7"));
        AddButton(createGroup, UiLanguage.Text("MainWindow_xaml_BuildRibbon_485DDBB48A"), PickRandomRegionAsync, "create.random_spot", true);
        AddButton(createGroup, UiLanguage.Text("MainWindow_xaml_BuildRibbon_8BB46E9B58"), () => { ShowInterchanges(); return Task.CompletedTask; }, "create.interchange_collection");

        var external = Group(tools, UiLanguage.Text("MainWindow_xaml_BuildRibbon_F6848EA38A"));
        AddButton(external, RmpText("GenerateRmg"), () => ShowExportAsync("RMG", "metro"), "view.metro.export_rmg");
        var utility = Group(tools, UiLanguage.Text("MainWindow_xaml_BuildRibbon_21138F1B06"));
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_8CA4689CF5"), EditPoiMappingAsync, "tools.poi_mapping");
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_9167EE8B67"), ShowFullDiagnosticsAsync, "tools.diagnostics", requiresDocument: false);
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_B2FD2E2A88"), async () => { await SafeRequestAsync("clearCache"); ShowNotice(UiLanguage.Text("MainWindow_xaml_BuildRibbon_0F0D83A17D")); }, "tools.clear_cache", requiresDocument: false);
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_52D25A9E30"), ShowAboutAsync, "app.about", requiresDocument: false);
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_498E1D59B4"), CloseEditorsAndWindowAsync, "app.quit", requiresDocument: false, key: VirtualKey.Q);
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_A57CFCB842"), ShowHelpAsync, "tools.help", requiresDocument: false);
        AddButton(utility, UiLanguage.Text("MainWindow_xaml_BuildRibbon_3D13868593"), ChangeLanguageAsync, "app.language", requiresDocument: false);
        Ribbon.Tabs.Add(tools);
        _transitTab = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_5A85707DE5") };
        var transit = Group(_transitTab, UiLanguage.Text("MainWindow_xaml_BuildRibbon_1C5C067138"));
        AddButton(transit, UiLanguage.Text("MainWindow_xaml_BuildRibbon_81B0834AA6"), ShowTransitSettingsAsync, "view.transit.settings");
        AddButton(transit, UiLanguage.Text("MainWindow_xaml_BuildRibbon_5060977906"), ShowTransitLinesAsync, "view.transit.lines");
        _transitOutputGroup = OutputRibbonGroup.Create(UiLanguage.Text("ContextRibbon_Output"));
        _transitTab.Groups.Add(_transitOutputGroup);
        AddButton(_transitOutputGroup, UiLanguage.Text("ContextRibbon_Export"), () => ChooseExportAsync("PNG", "transit"), "view.transit.export", true);
        _transitCloseGroup = Group(_transitTab, UiLanguage.Text("ContextRibbon_Close"));
        AddButton(_transitCloseGroup, UiLanguage.Text("MainWindow_xaml_BuildRibbon_71B67FAAD9"), LeaveContextAsync, "view.transit.close", true);
        _metroTab = new RibbonTab { Header = UiLanguage.Text("MainWindow_xaml_BuildRibbon_FA5D23884E") };
        BuildRmpRibbon();
        BuildArtworkRibbon();
        Ribbon.SelectedTab = start;
        ConfigureRibbonLayout();
        SetDocumentEnabled(false);
    }

    private static RibbonGroup Group(RibbonTab tab, string name)
    {
        var group = new RibbonGroup { Header = name };
        tab.Groups.Add(group);
        return group;
    }

    private void UpdateThemeGalleries()
    {
        if (_themeGalleries is null) return;
        var themes = _artworkEditor?.ThemeGalleryChoices ?? _snapshot.GetProperty("themes").EnumerateArray()
            .Select(ThemeGalleryItem.Read);
        _themeGalleries.Synchronize(_artworkEditor?.SelectedThemeId ?? _snapshot.GetProperty("theme").GetString(), () =>
        {
            var index = 0;
            foreach (var item in themes.OrderBy(t => ThemeGalleryChoice.GroupOrder(t.Group)))
            {
                if (index >= _themeChoices.Count) _themeChoices.Add(new ThemeGalleryChoice(item));
                else if (_themeChoices[index].Item != item) _themeChoices[index] = new ThemeGalleryChoice(item);
                index++;
            }
            while (_themeChoices.Count > index) _themeChoices.RemoveAt(_themeChoices.Count - 1);
        });
        UpdateThemeGalleryCommands();
    }

    private RibbonGallery CreateThemeGallery()
    {
        var gallery = new RibbonGallery { ItemWidth = 88, ItemHeight = 82, MaxColumns = 5,
            Width = 472, HorizontalAlignment = HorizontalAlignment.Left,
            Label = UiLanguage.Text("MainWindow_xaml_BuildRibbon_8A0BB16307"),
            Size = RibbonItemSize.Large,
            ItemTemplate = (DataTemplate)Root.Resources["ThemePreviewTemplate"] };
        ConfigureRibbonGalleryLayout(gallery);
        ToolTipService.SetToolTip(gallery, UiLanguage.Text("MainWindow_xaml_CreateThemeGallery_8C82CE6C56"));
        _themeGalleries!.Bind(gallery);
        AddThemeGalleryCommands(gallery);
        _documentControls.Add(gallery);
        return gallery;
    }

    private void AddButton(RibbonGroup group, string title, Func<Task> run, string id,
        bool large = false, bool requiresDocument = true, VirtualKey? key = null)
    {
        var button = new RibbonButton { Label = title, Icon = RibbonIcons.Create(id, large),
            Size = large ? RibbonItemSize.Large : RibbonItemSize.Medium };
        if (id is "map.save_png" or "map.edit_city")
        {
            if (id == "map.save_png") button.Name = "PrimaryExportButton";
            button.MinWidth = 112;
            button.Background = (Brush)Root.Resources["PrimaryExportBackground"];
            button.SimplifiedVisibility = RibbonSimplifiedVisibility.Pinned;
        }
        if (id == "map.send_phone")
        {
            button.MinWidth = 112;
            button.SimplifiedVisibility = RibbonSimplifiedVisibility.Pinned;
            button.Background = (Brush)Root.Resources["PhoneButtonBackground"];
            button.Loaded += (_, _) => TryShowMapInteractionGuide();
        }
        RegisterRibbonColors(button, button.Icon, CommandDomain(id), large);
        RegisterCommand(id, run, requiresDocument, button, key);
        button.Click += async (_, _) => await ExecuteCommandAsync(id);
        group.Items.Add(button);
        if (requiresDocument) _documentControls.Add(button);
    }

    private void AddLayerGroup(RibbonTab tab, string title, params (string key, string label)[] layers)
    {
        var group = Group(tab, title);
        foreach (var (key, label) in layers)
        {
            var large = key is not ("forest" or "natural_landscape" or "built_area" or "poi_area" or "traffic" or "watermark");
            var button = LayerRibbonButton.Create(label, IconForLayer(key, large), large,
                () => ToggleLayerAsync(key), error => SetError(error));
            var flyout = new MenuFlyout();
            var details = new MenuFlyoutItem { Text = UiLanguage.Text("MainWindow_xaml_AddLayerGroup_4358ED3763"), Icon = new SymbolIcon(Symbol.Setting) };
            details.Click += async (_, _) => await RunAsync(async () =>
            {
                ShowLayerStylePage(key);
                if (_cityArtwork) return;
                _settingsOpen = true;
                UpdateScaleAndLayout();
                if (key is "district" or "zone") ShowRegions(key == "district" ? "districts" : "parks");
                else if (key is "label" or "poi") await ShowMapPoiSettingsAsync();
                else if (key == "metro") await ShowTransitSettingsAsync();
                else ShowLayerOptions(key);
            });
            flyout.Items.Add(details);
            if (key != "natural_landscape") button.Flyout = flyout;
            group.Items.Add(button);
            _layerButtons[key] = button;
            RegisterRibbonColors(button, button.Icon, "PRIMARY", large,
                () => button.Visibility == Visibility.Visible && LayerVisible(key));
            ToolTipService.SetToolTip(button, label + UiLanguage.Text("MainWindow_xaml_AddLayerGroup_9AE3E30C84"));
            _documentControls.Add(button);
            if (key == "label") AddRibbonLabelChildren(group);
            if (key == "metro")
            {
                AddLineLabelToggle(group, "map");
                var lines = new RibbonButton { Label = UiLanguage.Text("MainWindow_xaml_AddLayerGroup_5060977906"), Icon = RibbonIcons.Create("view.transit.lines"),
                    Size = RibbonItemSize.Medium };
                lines.Click += async (_, _) => await RunAsync(ShowTransitLinesAsync);
                group.Items.Add(lines);
                _mapLayerSettingsButtons.Add(lines);
                RegisterRibbonColors(lines, lines.Icon, "PRIMARY");
            }
        }
    }


    private static IconElement IconForLayer(string key, bool large = false)
        => RibbonIcons.Create("layer." + (key is "satellite" or "natural_landscape" ? "terrain" : key), large);

    private async Task InitializeAsync(Exception? startupError)
    {
        if (_initialized || _closing) return;
        _initialized = true;
        BeginMapTask(MapTaskPhase.Loading, UiLanguage.Text("MainWindow_xaml_InitializeAsync_656C56EE98"), canCancel: false, waitForScene: false);
        if (startupError is not null)
        {
            _engineUnavailable = true;
            FinishOpenError(TaskError.FromException(startupError, "startup", "hello"));
            return;
        }
        try
        {
            _ = Task.Run(() => RendererCleanup.Run(AppContext.BaseDirectory, StartupTrace.Write));
            _mapTask.Reset(false);
            ApplyMapTaskState();
            var file = _arguments.FirstOrDefault(arg => !arg.Equals("gui", StringComparison.OrdinalIgnoreCase));
            if (_openIntent == 0 && !string.IsNullOrWhiteSpace(file)) await OpenPathAsync(file);
            else if (_openIntent == 0 && UserData.ReadAutoPreview(_ribbonLayoutDirectory)) _ = InitializePreviewAsync();
            await RunAsync(async () =>
            {
                var metadata = await _engine.RequestAsync("getUiMetadata");
                ApplyCommandMetadata(metadata);
                ConfigureAppearance(metadata);
            });
            if (_closing) return;
            await RunAsync(RefreshSnapshotAsync);
            await RunAsync(BuildTransitRibbonAsync);
            if (_openIntent == 0) await RunAsync(RefreshRecentExportAsync);
            await ShowLanguageNoticeAsync();
            await ShowThemeUpdateAsync();
            PrepareSimplifiedRibbonIntro(typeof(MainWindow).Assembly.GetName().Version!);
        }
        catch (Exception error)
        {
            StartupTrace.Write("Workspace initialization failed: " + error);
            SetMapDisplayError(TaskError.FromException(error, "startup", "workspace"), "MapDisplay_Failed", RetryMapDisplayAsync);
        }
    }

    private async Task RefreshSnapshotAsync() =>
        await ApplySnapshotAsync(await _engine.RequestAsync("getSnapshot"));

    private async Task ApplySnapshotAsync(JsonElement snapshot)
    {
        if (_closing || snapshot.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) return;
        var themeChanged = snapshot.TryGetProperty("themeRevision", out var revision) &&
            _snapshot.ValueKind == JsonValueKind.Object && _snapshot.TryGetProperty("themeRevision", out var previous) &&
            revision.GetString() != previous.GetString();
        var previousSnapshot = _snapshot;
        _snapshot = snapshot;
        var title = snapshot.GetProperty("themeAppearanceTitle").GetString()!;
        _themeAppearanceMenu.Text = title;
        _themeAppearanceMenu.IsEnabled = true;
        foreach (var button in _themeAppearanceButtons) button.Label = title;
        UpdateInspectorHeading();
        if (GrowthOpen) UpdateGrowthBar();
        RefreshOutsideTerrainControls();
        ApplySharedRotation();
        SetDocumentEnabled(_snapshot.GetProperty("hasDocument").GetBoolean());
        RefreshRecentMenus(_snapshot.GetProperty("recentFiles"));
        var visibleSuffix = UiLanguage.Text("MainWindow_xaml_RefreshSnapshotAsync_645432A5BF");
        var hiddenSuffix = UiLanguage.Text("MainWindow_xaml_RefreshSnapshotAsync_96E5815C15");
        foreach (var (key, button) in _layerButtons)
        {
            var visible = button.Visibility == Visibility.Visible && LayerVisible(key);
            if (button.IsChecked != visible) button.IsChecked = visible;
            // 点击时勾选状态可能已经更新，无障碍名称仍需独立同步。
            var name = (button.Label ?? key) + (visible ? visibleSuffix : hiddenSuffix);
            if (AutomationProperties.GetName(button) != name) AutomationProperties.SetName(button, name);
        }
        UpdateThemeGalleries();
        var themeError = _snapshot.TryGetProperty("themeLoadError", out var errorValue) ? errorValue.GetString() ?? "" : "";
        if (themeError != _themeLoadErrorShown)
        {
            _themeLoadErrorShown = themeError;
            if (!string.IsNullOrEmpty(themeError))
            {
                OperationError.Severity = InfoBarSeverity.Warning;
                OperationError.Message = UiLanguage.Text("ThemeEditor_CurrentUnreadable");
                OperationError.IsOpen = true;
            }
            else if (OperationError.Message == UiLanguage.Text("ThemeEditor_CurrentUnreadable")) OperationError.IsOpen = false;
        }
        if (_poiGallery is not null)
        {
            if (_poiChoices.Count == 0)
            {
                var choices = _snapshot.GetProperty("fieldSchema").GetProperty("poi.set").GetProperty("choices");
                foreach (var option in choices.EnumerateArray())
                    _poiChoices.Add(new PoiStyleChoice(option.GetProperty("value").GetString()!,
                        option.GetProperty("label").GetString()!));
            }
            var id = _snapshot.GetProperty("fields").GetProperty("poi.set").GetString();
            var choice = _poiChoices.FirstOrDefault(item => item.Id == id);
            if (!ReferenceEquals(_poiGallery.SelectedItem, choice))
            {
                _syncingPoiGallery = true;
                try { _poiGallery.SelectedItem = choice; }
                finally { _syncingPoiGallery = false; }
            }
        }
        if (themeChanged && _objectInspector is { } fields) await fields.RefreshThemeAsync();
        else if (themeChanged && _inspectorSelection is null && _inspectorCategory is { } path && _artworkEditor is null &&
            (previousSnapshot.GetProperty("theme").GetString() != snapshot.GetProperty("theme").GetString() ||
             !CategoryBindings(previousSnapshot, path).SequenceEqual(CategoryBindings(snapshot, path))))
            RenderInspectorCategory();
        if ((_artworkEditor ?? _themeEditor) is { } editor && revision.ValueKind == JsonValueKind.String)
            await editor.SynchronizeThemeAsync(revision.GetString()!);
        RefreshMapOverview(forceSelection: themeChanged);
        await RefreshBuildingCatalogAsync();
    }

    private void SetDocumentEnabled(bool enabled)
    {
        enabled = enabled && !_engineUnavailable;
        enabled &= !_loadingDocument;
        foreach (var control in _documentControls) control.IsEnabled = enabled;
        foreach (var (key, button) in _layerButtons)
        {
            // 后端只为支持自然景观的地图提供此图层。
            if (key == "natural_landscape")
                button.Visibility = _snapshot.ValueKind == JsonValueKind.Object &&
                    _snapshot.GetProperty("layers").TryGetProperty(key, out _)
                    ? Visibility.Visible : Visibility.Collapsed;
            button.IsEnabled = enabled && _context == "map" && button.Visibility == Visibility.Visible &&
                (key != "satellite" || (_snapshot.TryGetProperty("satelliteAvailable", out var available) && available.GetBoolean()));
        }
        foreach (var button in _mapLayerSettingsButtons) button.IsEnabled = enabled && _context == "map";
        if (_poiGallery is not null) _poiGallery.IsEnabled = enabled && _context == "map";
        _documentEnabled = enabled;
        BuildingListButton.IsEnabled = enabled && _context == "map";
        _buildingList?.SetAvailable(enabled && _context == "map");
        if (_context != "map") CloseBuildingList();
        if (_layerContextGroup is not null)
        {
            _layerContextGroup.IsGroupVisible = _context != "map";
            _layerContextGroup.Header = _context == "metro" ? UiLanguage.Text("MainWindow_xaml_SetDocumentEnabled_0E097C11F5") : UiLanguage.Text("MainWindow_xaml_SetDocumentEnabled_336CD8FA47");
            _returnToMapLayers!.IsEnabled = enabled;
        }
        RefreshLayerBindings(paint: false);
        _objectInspector?.SetAvailable(enabled && _context is "map" or "transit");
        RefreshContextRibbon();
        UpdateCommandStates();
        ApplyRibbonColors();
        SendPreviewUiState();
        ApplyPreviewStatus();
    }

    private async Task OpenCityAsync()
    {
#if DEBUG
        if (DualBay.Directory is not null) { await OpenPathAsync(DualBay.Map); return; }
#endif
        var picker = new FileOpenPicker();
        WinRT.Interop.InitializeWithWindow.Initialize(picker, WinRT.Interop.WindowNative.GetWindowHandle(this));
        picker.FileTypeFilter.Add(".mmap");
        picker.FileTypeFilter.Add(".cslmap");
        picker.FileTypeFilter.Add(".cmm");
        picker.FileTypeFilter.Add(".gz");
        picker.FileTypeFilter.Add(".json");
        var file = await picker.PickSingleFileAsync();
        if (file is not null) await OpenPathAsync(file.Path);
    }

    private int _openIntent;
    private Task<bool>? _openPreparation;
    private JsonElement? _pendingViewerScene;
    private (string Scene, int Revision)? _completeScene;
    private (string Scene, int Revision)? _sceneWithFailedDetails;
    private int _cancelledBeforeRevision;

    private async Task OpenPathAsync(string path)
    {
        int intent = ++_openIntent;
        var preparation = _openPreparation ??= PrepareCityChangeAsync();
        bool approved;
        try { approved = await preparation; }
        finally { if (_openPreparation == preparation) _openPreparation = null; }
        if (!approved || intent != _openIntent || _closing) return;
        _arguments = [path];
        if (_engineUnavailable) { await ReplaceWindowAsync(_arguments, intent: intent); return; }
        try
        {
            await _engine.RequestAsync("openDocument", new { path });
        }
        catch (Exception error) { if (intent == _openIntent) FinishOpenError(TaskError.FromException(error, "open", "openDocument")); }
    }

    private async Task<bool> PrepareCityChangeAsync()
    {
        await FlushContextWritesAsync(leaving: true);
        if (_cityArtwork && _artworkEditor is { } artwork)
        {
            if (!await artwork.ConfirmLeaveAsync()) return false;
            await _artworkWriteTail;
        }
        if (_themeEditor is { } theme && !await theme.RequestCloseAsync()) return false;
        if (_poiEditor is { } poi && !await poi.RequestCloseAsync()) return false;
        return _rmpView is null || await _rmpView.ConfirmUnsavedAsync();
    }

    private void FinishOpenError(TaskError error)
    {
        _documentLoaded = null;
        var message = SetMapDisplayError(error, "MapDisplay_Failed", RetryMapDisplayAsync);
        if (!_mapTask.HasMap) _mapTask.Fail(message, _mapTask.Generation);
        ApplyMapTaskState();
    }

    private Task RetryMapDisplayAsync()
    {
        var path = _arguments.FirstOrDefault(arg => !arg.Equals("gui", StringComparison.OrdinalIgnoreCase));
        if (path is not null) return OpenPathAsync(path);
        return ReplaceWindowAsync(_arguments);
    }

    private string SetMapDisplayError(TaskError error, string title, Func<Task> retry)
    {
        var message = error.HasFileFailure ? error.Message :
            UiLanguage.Text(error.IsMemoryFailure ? "MapDisplay_OutOfMemory" : title) + " " + UiLanguage.Text("MapDisplay_MemoryAdvice");
        SetError(message, error.Details);
        OperationError.Content = ErrorFeedback.Actions(error, Root, () => RunAsync(retry));
        return message;
    }

    private void ReplaceCity()
    {
        bool webPreview = !_compatibilityPreview && (_viewerReady || _previewStarting || UserData.ReadAutoPreview(_ribbonLayoutDirectory));
        ResetGrowth();
        _growthJob = null;
        ++_documentGeneration;
        _satelliteGuidanceDialog?.Hide();
        _layerDelay?.Cancel();
        _layerDelay = null;
        _pendingLayerKeys.Clear();
        _layerIntents.Clear();
        _labelIntents.Clear();
        _documentLoaded = false;
        OperationError.IsOpen = false;
        MapReadNotice.IsOpen = false;
        MapReadItems.ItemsSource = null;
        ResetPreview();
        ResetCompatibilityImage();
        _exportWindow?.ForceClose();
        _rmpGeneration?.TrySetCanceled();
        _browserPreviewRequestId = null;
        _externalExporting = false;
        _mapTask.Reset(false);
        BeginMapTask(MapTaskPhase.Loading, UiLanguage.Text("MainWindow_xaml_OpenPathAsync_3AD0FA9F8D"));
        if (webPreview) _ = InitializePreviewAsync();
        _pendingViewerScene = null; _completeScene = null; _sceneWithFailedDetails = null;
        _outsideNoticeDismissed = _previewNoticeDismissed = false;
        _sceneId = ""; _revision = 0;
        _context = "map"; _generationSettingsChanged = false;
        _rmpView?.Dispose(); _rmpView = null; RmpWorkspace.Children.Clear();
        CloseBuildingList();
        if (_transitTab is not null) Ribbon.Tabs.Remove(_transitTab);
        if (_metroTab is not null) Ribbon.Tabs.Remove(_metroTab);
        RmpWorkspace.Visibility = Visibility.Collapsed; Ribbon.SelectedTab = Ribbon.Tabs[0];
        ShowMapOverview(); ChangeInspectorContext();
        _selectedBounds = null; _selectedRegionSource = null;
    }

    private Task ToggleLayerAsync(string key) => QueueLayerVisibilityAsync(key, !LayerVisible(key));

    private async Task EnterTransitAsync()
    {
        if (RmpBlocked) return;
        if (_cityArtwork && !await TryLeaveArtworkEditorAsync()) return;
        _awaitingScene = false;
        _mapTask.Reset(!string.IsNullOrEmpty(_sceneId));
        await FlushContextWritesAsync();
        await CloseGrowthAsync();
        _context = "transit";
        ChangeInspectorContext();
        if (_metroTab is not null) Ribbon.Tabs.Remove(_metroTab);
        RmpWorkspace.Visibility = Visibility.Collapsed;
        if (_transitTab is not null && !Ribbon.Tabs.Contains(_transitTab)) Ribbon.Tabs.Add(_transitTab);
        Ribbon.SelectedTab = Ribbon.Tabs[^1];
        var generation = _documentGeneration;
        await RefreshSnapshotAsync();
        if (_closing || generation != _documentGeneration || _context != "transit" || !CurrentDocumentAvailable) return;
        ApplyContext();
        await RefreshLivePreviewAsync();
        if (_closing || generation != _documentGeneration || _context != "transit") return;
        await ShowContextParametersAsync(false, refresh: false);
        ApplyMapTaskState();
    }

    private async Task EnterMetroAsync()
    {
        if (RmpBlocked) return;
        if (_cityArtwork && !await TryLeaveArtworkEditorAsync()) return;
        await FlushContextWritesAsync();
        await CloseGrowthAsync();
        _context = "metro";
        ChangeInspectorContext();
        _selectedBounds = null;
        _selectedRegionSource = null;
        SendViewer(new { type = "clearSelection" });
        if (_transitTab is not null) Ribbon.Tabs.Remove(_transitTab);
        if (_metroTab is not null && !Ribbon.Tabs.Contains(_metroTab)) Ribbon.Tabs.Add(_metroTab);
        Ribbon.SelectedTab = Ribbon.Tabs[^1];
        RmpWorkspace.Visibility = Visibility.Visible;
        _mapTask.Reset(_rmpView?.IsReady == true);
        var generation = _documentGeneration;
        await ShowMetroSettingsAsync();
        if (_closing || generation != _documentGeneration || _context != "metro" || !CurrentDocumentAvailable) return;
        ApplyContext();
        if (_rmpView?.IsReady != true) await GenerateRmpAsync();
        else if (_generationSettingsChanged) ShowNotice(RmpText("SettingsChanged"));
    }

    private async Task LeaveContextAsync()
    {
        if (RmpBlocked) return;
        if (_cityArtwork && !await TryLeaveArtworkEditorAsync()) return;
        await FlushContextWritesAsync();
        _context = "map";
        ChangeInspectorContext();
        if (_transitTab is not null) Ribbon.Tabs.Remove(_transitTab);
        if (_metroTab is not null) Ribbon.Tabs.Remove(_metroTab);
        RmpWorkspace.Visibility = Visibility.Collapsed;
        _mapTask.Reset(!string.IsNullOrEmpty(_sceneId)); ApplyMapTaskState();
        Ribbon.SelectedTab = Ribbon.Tabs[0];
        var generation = _documentGeneration;
        await RefreshSnapshotAsync();
        if (_closing || generation != _documentGeneration || _context != "map" || !CurrentDocumentAvailable) return;
        ApplyContext();
        await RefreshLivePreviewAsync();
        if (_closing || generation != _documentGeneration || _context != "map") return;
        ShowMapOverview();
        ApplyMapTaskState();
    }

    private void ApplyContext(bool newScene = false)
    {
        var state = _snapshot;
        // 普通操作已在 ApplySnapshotAsync 同步控件，首次呈现场景还要发送旋转和图层状态。
        if (newScene) ApplySharedRotation();
        ContextText.Text = _context switch { "transit" => UiLanguage.Text("MainWindow_xaml_ApplyContextAsync_5A85707DE5"), "metro" => UiLanguage.Text("MainWindow_xaml_ApplyContextAsync_FA5D23884E") + " · RMP", _ => UiLanguage.Text("MainWindow_xaml_ApplyContextAsync_2E9A956FC6") };
        var enabled = state.GetProperty("hasDocument").GetBoolean() && !_engineBusy && !_engineUnavailable && !_loadingDocument;
        if (newScene || enabled != _documentEnabled) SetDocumentEnabled(enabled);
        UpdateScaleAndLayout();
        ViewerToolbar.Visibility = _context == "metro" ? Visibility.Collapsed : Visibility.Visible;
        MapView.Visibility = _context == "metro" || _compatibilityPreview ? Visibility.Collapsed : Visibility.Visible;
        RmpWorkspace.Visibility = _context == "metro" ? Visibility.Visible : Visibility.Collapsed;
        RefreshRmpRibbon();
        RefreshWorkspaceFileMenu();
        if (!_cityArtwork && _context != "metro")
            SendViewer(new { type = "setContextMode", mode = _context,
                options = ContextOptions(false), sceneId = _sceneId, revision = _revision });
        SendViewer(LayerVisibilityCommand.Create("poi",
            (_context != "map" || state.GetProperty("layers").GetProperty("label").GetBoolean()) &&
            state.GetProperty("poiVisibility").GetProperty("icons").EnumerateObject().Any(item => item.Value.GetBoolean()),
            _sceneId, _revision));
        if (_compatibilityPreview && _compatibilityContext != _context) QueueCompatibilityPreview();
        ApplyPreviewStatus();
    }

    private Task ShowTransitSettingsAsync() => ShowContextParametersAsync(false);

    private Task ShowMetroSettingsAsync() => ShowContextParametersAsync(true);

    private Task EditThemeAsync() => EditThemeAsync(null);

    private Task EditThemeAsync(string? section, bool reveal = false) => OpenThemeEditorAsync(section, false, reveal);

    private async Task OpenThemeEditorAsync(string? section, bool create, bool reveal = false)
    {
        if (_artworkEditor is { } embedded)
        {
            if (create) await embedded.NewAsync();
            if (section is not null) SelectInspectorCategory(section);
            _artworkPages!.SelectedItem = _artworkStylesTab;
            _settingsOpen = _inspectorOpen = true;
            Ribbon.SelectedTab = _artworkTab; ShowArtworkProperties(); UpdateScaleAndLayout(); return;
        }
        if (_themeEditor is { } existing) { if (section is not null) existing.FocusSection(section, reveal); existing.Activate(); if (create) await existing.NewAsync(); return; }
        if (!_openingEditors.Add("theme")) return;
        try
        {
        var draft = await _engine.RequestAsync("getThemeDraft");
        if (create)
        {
            var basis = await ThemeEditorDialog.ChooseBaseAsync(Root.XamlRoot, draft.GetProperty("themes"), draft.GetProperty("baseTheme").GetString());
            if (basis is null) return;
            draft = await _engine.RequestAsync("newThemeDraft", new { baseTheme = basis });
        }
        if (_closing || _allowMainClose) return;
        var editor = new ThemeEditorDialog(this, _engine, Root.XamlRoot, draft);
        if (section is not null) editor.FocusSection(section, reveal);
        _themeEditor = editor;
        editor.StateChanged += (_, _) => UpdateThemeGalleryCommands();
        try
        {
            if (await editor.ShowAsync()) await ApplyEditorChangesAsync();
        }
        finally { if (_themeEditor == editor) _themeEditor = null; }
        }
        finally { _openingEditors.Remove("theme"); }
    }

    private async Task EditPoiMappingAsync()
    {
        if (_poiEditor is { } existing) { existing.Activate(); return; }
        if (!_openingEditors.Add("poi")) return;
        try
        {
        var data = await _engine.RequestAsync("getPoiEditor");
        if (_closing || _allowMainClose) return;
        var editor = new PoiMappingDialog(_engine, Root.XamlRoot, data);
        editor.Changed = ApplyEditorChangesAsync;
        _poiEditor = editor;
        try
        {
            if (await editor.ShowAsync()) await ApplyEditorChangesAsync();
        }
        finally { if (_poiEditor == editor) _poiEditor = null; }
        }
        finally { _openingEditors.Remove("poi"); }
    }

    private bool _engineBusy;
    private bool _engineUnavailable;

    private async Task CancelCurrentTaskAsync()
    {
        if (_cityArtwork && !_cityArtworkExporting) { await TryLeaveArtworkEditorAsync(); return; }
        if (_generatingRmp) _cancellingRmp = true;
        var instance = _previewInstance;
        if (_loadingDocument)
        {
            await _engine.RequestAsync("cancelDocumentOpen");
            ++_openIntent; _documentLoaded = null;
            if (!_mapTask.HasMap) _mapTask.Cancel(_mapTask.Generation);
            ApplyMapTaskState();
            return;
        }
        var result = await _engine.RequestAsync("cancel", new { preview = _mapTask.Active && !_generatingRmp, artwork = _cityArtworkExporting });
        if (!IsCurrentPreview(instance)) return;
        if (result.TryGetProperty("cancelRequested", out var requested) && requested.GetBoolean())
        {
            ShowNotice(UiLanguage.Text("MainWindow_xaml_CancelCurrentTaskCoreAsync_E8E08B0F61"));
            return;
        }
        if (result.GetProperty("cancelled").GetBoolean())
        {
            _previewWait?.Cancel();
            _fullSceneCompiled = _previewSlow = false;
            _rmpGeneration?.TrySetCanceled();
            _awaitingScene = false;
            if (result.TryGetProperty("previewRevision", out var cancelled)) _cancelledBeforeRevision = cancelled.GetInt32();
            if (!_previewStarting) _previewRecovering = false;
            _mapTask.Cancel(_mapTask.Generation);
            ApplyMapTaskState();
            _engineBusy = false;
            SetDocumentEnabled(_snapshot.ValueKind == JsonValueKind.Object &&
                _snapshot.GetProperty("hasDocument").GetBoolean());
        }
        else
            ShowNotice(result.GetProperty("message").GetString() ?? UiLanguage.Text("MainWindow_xaml_CancelCurrentTaskCoreAsync_BD768D3131"));
    }

    private async Task UpdateFieldAsync(string key, object value)
    {
        var artworkStarted = _cityArtwork ? System.Diagnostics.Stopwatch.GetTimestamp() : (long?)null;
        _pendingFieldWrites++;
        try
        {
            await RunAsync(async () =>
            {
                await _engine.RequestAsync("setField", new { key, value });
                await RefreshLivePreviewAsync(artworkStarted: artworkStarted); await RefreshSnapshotAsync();
            });
        }
        finally { _pendingFieldWrites--; ApplyPendingSettingsSnapshot(); }
    }

    private async Task SetMapThemeAsync(string theme, bool resolved = false)
    {
        if (_artworkEditor is { } embedded) { await embedded.SelectThemeByIdAsync(theme); return; }
        var generation = _documentGeneration;
        var previousTheme = _snapshot.GetProperty("theme").GetString();
        if (_themeEditor is { } editor && !await editor.RequestCloseAsync())
        {
            _updatingOverview = true;
            try
            {
                if (_overviewTheme is not null)
                    _overviewTheme.SelectedItem = _overviewTheme.Items.OfType<ComboBoxItem>().FirstOrDefault(item => item.Tag is string id && id == _snapshot.GetProperty("theme").GetString());
            }
            finally { _updatingOverview = false; }
            return;
        }
        if (!resolved && theme != previousTheme)
        {
            theme = await ResolveAppearanceAsync(theme, "manual", Root.XamlRoot, _engineDocumentEpoch);
            if (_closing || generation != _documentGeneration) return;
            if (theme == previousTheme) { UpdateThemeGalleries(); RefreshMapOverview(forceSelection: true); return; }
        }
        if (theme == "satellite" && previousTheme != theme &&
            !_snapshot.GetProperty("layers").GetProperty("satellite").GetBoolean())
        {
            await ShowSatelliteGuidanceAsync(selectingTheme: true);
            return;
        }
        if (theme != previousTheme && theme != "satellite" && _context == "map" &&
            (SatelliteVisible || _layerIntents.ContainsKey("satellite")))
        {
            bool Current() => !_closing && generation == _documentGeneration && _context == "map";
            await FlushLayerWritesAsync();
            if (!Current()) return;
            if (SatelliteVisible)
            {
                await QueueLayerActionAsync(async () =>
                {
                    await SetLayerVisibleAsync("satellite", false, exitTheme: theme);
                    if (Current()) await ShowThemeUpdateAsync();
                }, Current);
                return;
            }
        }
        var result = await _engine.RequestAsync("setTheme", new { theme });
        if (_closing || generation != _documentGeneration) return;
        // 主题已生效。检查器或建筑目录同步失败时仍需刷新地图。
        await RunAsync(() => ApplySnapshotAsync(result.GetProperty("snapshot")));
        if (_closing || generation != _documentGeneration) return;
        await RefreshLivePreviewAsync();
        if (!_closing && generation == _documentGeneration && theme != previousTheme && theme != "satellite")
            await ShowThemeUpdateAsync();
    }

    private async Task RefreshLivePreviewAsync(bool backgroundRoadUpdate = false, long? artworkStarted = null,
        bool layerRefresh = false)
    {
        if (_cityArtwork)
        {
            await RefreshCityArtworkAsync(artworkStarted, debounce: !layerRefresh, layerRefresh: layerRefresh);
            return;
        }
        if (_compatibilityPreview) { QueueCompatibilityPreview(immediate: layerRefresh, layerRefresh: layerRefresh); return; }
        if (!_viewerReady) return;
        var previousScene = _sceneId;
        var previousRevision = _revision;
        var instance = _previewInstance;
        var background = backgroundRoadUpdate || !string.IsNullOrEmpty(previousScene);
        var result = await _engine.RequestAsync("refreshPreview", new { map = _context == "map" });
        if (!IsCurrentPreview(instance)) return;
        if (result.GetProperty("started").GetBoolean() && _sceneId == previousScene && _revision == previousRevision)
        {
            if (GrowthOpen)
            {
                ResetGrowthPlayback();
                _growthPending = true;
                _growthTimer?.Stop();
                UpdateGrowthBar();
            }
            if (!_mapTask.Active)
                BeginMapTask(MapTaskPhase.Generating,
                    layerRefresh ? UiLanguage.Text("Layers_Refreshing") : backgroundRoadUpdate ? UiLanguage.Text("MainWindow_xaml_RefreshLivePreviewAsync_8CDBE2C406") : _context == "transit" ? UiLanguage.Text("MainWindow_xaml_RefreshLivePreviewAsync_058E698B71") : UiLanguage.Text("MainWindow_xaml_RefreshLivePreviewAsync_A8A3F1C48A"),
                    canCancel: !background, background: background);
        }
        if (result.TryGetProperty("theme", out var theme))
            SendViewer(new { type = "applyTheme", theme, sceneId = _sceneId, revision = _revision });
    }

    private async Task ExportSelectionAsync()
    {
        if (_context == "metro")
        {
            ShowNotice(UiLanguage.Text("MainWindow_xaml_ExportSelectionAsync_CF3DE91DF4"));
            return;
        }
        if (_selectedBounds is null)
        {
            ShowNotice(UiLanguage.Text("MainWindow_xaml_ExportSelectionAsync_A48B887C5C"));
            return;
        }
        var source = _selectedRegionSource == "random_spot" ? "random_spot" : "selection";
        var bounds = JsonSerializer.Deserialize<double[]>(_selectedBounds.Value.GetRawText());
        await ShowExportAsync(null, source, new { bounds, source });
    }

    private Task ExportPngAsync() => _context == "metro" ? RunRmpCommandAsync("save") : ChooseExportAsync("PNG");
    private Task ExportHtmlAsync() => ShowExportAsync("HTML");


    private async Task ShowAboutAsync()
    {
        await new AboutDialog { XamlRoot = Root.XamlRoot }.ShowAsync();
    }

    private void HandleEngineEvent(string name, JsonElement payload)
    {
        if (_closing) return;
        if (name == "artworkProgress") {
            if (_cityArtwork && _cityArtworkOperation is { } current &&
                payload.GetProperty("documentEpoch").GetInt32() == current.Epoch &&
                payload.GetProperty("operationId").ValueKind == JsonValueKind.Number &&
                payload.GetProperty("operationId").GetInt64() == current.Id) {
                double? percent = payload.TryGetProperty("percent", out var rawPercent) && rawPercent.ValueKind == JsonValueKind.Number && rawPercent.TryGetDouble(out var value) ? value : null;
                UpdateCityArtworkProgress(payload.GetProperty("stage").GetString()!, percent);
            }
            return;
        }
        if (name == "artworkRequested") {
            if (_cityArtwork && _cityArtworkOperation is { } operation &&
                payload.GetProperty("documentEpoch").GetInt32() == operation.Epoch &&
                payload.GetProperty("operationId").GetInt64() == operation.Id) {
                _cityArtworkRevision = payload.GetProperty("artworkRevision").GetInt32();
                _cityArtworkOperation = operation with { Revision = _cityArtworkRevision,
                    SceneId = payload.GetProperty("sceneId").GetString(), SceneRevision = payload.GetProperty("revision").GetInt32() };
                _cityArtworkUpdating = true;
                UpdateCityArtworkProgress("layout");
                SendViewer(new { type = "beginArtwork", sceneId = payload.GetProperty("sceneId").GetString(),
                revision = payload.GetProperty("revision").GetInt32(), documentEpoch = payload.GetProperty("documentEpoch").GetInt32(),
                artworkRevision = payload.GetProperty("artworkRevision").GetInt32() });
            }
            return;
        }
        if (name == "artworkReady") {
            if (MatchesCityArtwork(payload.GetProperty("artwork")) &&
                payload.GetProperty("operationId").GetInt64() == _cityArtworkOperation!.Id) {
                if (payload.TryGetProperty("warnings", out var artworkWarnings)) UpdateMapReadNotice(artworkWarnings);
                _pendingCityArtwork = payload.Clone(); UpdateCityArtworkProgress("delivering"); TryPresentCityArtwork(); }
            return;
        }
        if (name == "artworkFailed") {
            if (!MatchesCityArtwork(payload) && !(_cityArtwork && _cityArtworkOperation is { Revision: 0 } pending &&
                payload.GetProperty("documentEpoch").GetInt32() == pending.Epoch &&
                payload.TryGetProperty("operationId", out var failedId) && failedId.ValueKind == JsonValueKind.Number &&
                failedId.GetInt64() == pending.Id)) return;
            HandleCityArtworkFailure(payload);
            return;
        }
        if (name is "artworkExported" or "artworkExportFailed")
        {
            if (payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) return;
            if (_exportWindow is { } window && payload.TryGetProperty("requestId", out _))
                _ = RunAsync(() => window.HandleEventAsync(name == "artworkExported" ? "exportDone" : "error", payload));
            else if (name == "artworkExportFailed") SetError(payload.GetProperty("message").GetString()!);
            else ShowNotice(payload.GetProperty("path").GetString()!);
            return;
        }
        if (_exportWindow is { } export) _ = RunAsync(() => export.HandleEventAsync(name, payload));
        switch (name)
        {
            case "documentOpenFailed":
                if (payload.GetProperty("documentEpoch").GetInt32() == _engineDocumentEpoch)
                    FinishOpenError(TaskError.FromPayload(payload));
                break;
            case "documentOpening":
                _engineDocumentEpoch = payload.GetProperty("documentEpoch").GetInt32();
                _mapStatistics = null;
                ReplaceCity();
                UnmountArtworkEditor();
                _cityArtwork = _cityArtworkUpdating = false; _pendingCityArtwork = null;
                _cityArtworkOperation = null;
                ChangeInspectorContext();
                break;
            case "progress":
                UpdateMapProgress(payload);
                break;
            case "busy":
                if (_engineUnavailable) break;
                _engineBusy = payload.GetProperty("value").GetBoolean();
                SetDocumentEnabled(_snapshot.ValueKind == JsonValueKind.Object &&
                    CurrentDocumentAvailable);
                ApplyMapTaskState();
                break;
            case "mapStatistics":
                if (payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) break;
                _mapStatistics = payload.GetProperty("stats");
                RefreshOverviewStatistics();
                break;
            case "meta":
                if (payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) break;
                if (payload.GetProperty("source").GetString() == "open")
                {
                    _documentLoaded = true;
                    if (payload.TryGetProperty("warnings", out var warnings) ||
                        payload.GetProperty("info").TryGetProperty("fileWarnings", out warnings))
                        UpdateMapReadNotice(warnings);
                    if (_compatibilityPreview) QueueCompatibilityPreview(immediate: true);
                    _ = SafeRequestAsync("getMapStatistics");
                    if (!_viewerReady && !_previewStarting && !_previewRecovering)
                    {
                        _awaitingScene = false;
                        _mapTask.Reset(false);
                    }
                    ApplyMapTaskState();
                }
                _ = RunAsync(RefreshSnapshotAsync);
                break;
            case "sceneCompiled":
                if (!_viewerReady ||
                    payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) break;
                if (_mapTask.HasMap) break;
                if (!_mapTask.Active)
                    BeginMapTask(MapTaskPhase.Generating, UiLanguage.Text("MainWindow_xaml_HandleEngineEvent_B02EAEF59F"));
                _fullSceneCompiled = true;
                ObservePreviewWait();
                ApplyMapTaskState();
                break;
            case "compatibilityPreviewReady":
            case "compatibilityPreviewFailed":
            case "compatibilityPreviewCancelled":
                _ = RunAsync(() => HandleCompatibilityPreviewAsync(name, payload));
                break;
            case "sceneDetailError":
                if (payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch ||
                    payload.GetProperty("sceneId").GetString() != _sceneId || payload.GetProperty("revision").GetInt32() != _revision) break;
                _sceneWithFailedDetails = (_sceneId, _revision);
                if (_mapTask.HasMap) CompleteMapTask(_mapTask.Generation);
                OperationError.Severity = InfoBarSeverity.Warning;
                OperationError.Message = payload.GetProperty("notice").GetString();
                OperationError.Content = ErrorFeedback.Actions(TaskError.FromPayload(payload), Root);
                OperationError.IsOpen = true;
                break;
            case "sceneReady":
                if (payload.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch ||
                    payload.GetProperty("revision").GetInt32() < _cancelledBeforeRevision) break;
                if (payload.GetProperty("sceneId").GetString() == _sceneId && payload.GetProperty("revision").GetInt32() < _revision) break;
                if (!_viewerReady)
                {
                    _sceneId = payload.GetProperty("sceneId").GetString() ?? "";
                    _revision = payload.GetProperty("revision").GetInt32();
                    _pendingViewerScene = payload.Clone();
                    break;
                }
                if (!_mapTask.HasMap && !_mapTask.Active)
                    BeginMapTask(MapTaskPhase.Generating, UiLanguage.Text("MainWindow_xaml_HandleEngineEvent_B02EAEF59F"));
                _awaitingScene = _mapTask.Active;
                _sceneId = payload.GetProperty("sceneId").GetString() ?? "";
                _revision = payload.GetProperty("revision").GetInt32();
                StartupTrace.Write($"Preview loadScene: epoch={_engineDocumentEpoch}, scene={_sceneId}, revision={_revision}, completion={payload.GetProperty("completion")}");
                if (payload.TryGetProperty("warnings", out var sceneWarnings))
                    UpdateMapReadNotice(sceneWarnings);
                if (payload.GetProperty("completion").GetString() != "base")
                    _mapTask.Progress(95, UiLanguage.Text("MainWindow_xaml_HandleEngineEvent_284E5114E0"));
                ApplyMapTaskState();
                SendViewer(new { type = "loadScene", manifestUrl = payload.GetProperty("manifestUrl").GetString(),
                    sceneId = _sceneId, revision = _revision });
                break;
            case "exportDone":
                if (_browserPreviewRequestId is not null && payload.TryGetProperty("requestId", out var browserId) && browserId.GetString() == _browserPreviewRequestId)
                    _ = RunAsync(() => OpenBrowserPreviewResultAsync(payload));
                ApplyMapTaskState();
                break;
            case "exportCancelled":
                if (_browserPreviewRequestId is not null && payload.TryGetProperty("requestId", out var cancelledId) && cancelledId.GetString() == _browserPreviewRequestId)
                { _browserPreviewRequestId = null; _externalExporting = false; }
                ShowNotice(UiLanguage.Text("MainWindow_xaml_HandleEngineEvent_A37778F17C"));
                ApplyMapTaskState();
                break;
            case "rmpProjectReady":
            case "rmpProjectError":
                if (payload.GetProperty("requestId").GetString() != _rmpGenerationId) break;
                if (name == "rmpProjectReady") _rmpGeneration?.TrySetResult(payload.GetProperty("draft").Clone());
                else if (_cancellingRmp) _rmpGeneration?.TrySetCanceled();
                else _rmpGeneration?.TrySetException(TaskError.FromPayload(payload));
                break;
            case "themePreviewReady":
            case "themePreviewFailed":
                _themeEditor?.HandlePreviewEvent(name, payload);
                break;
            case "themeThumbnailReady":
                _ = RunAsync(() => RefreshThemeThumbnailsAsync(payload.GetProperty("theme").GetString()!));
                break;
            case "themeThumbnailFailed":
                ShowNotice(UiLanguage.Text("ThemeEditor_ThumbnailFailed") + " " + payload.GetProperty("message").GetString());
                break;
            case "externalExportDone":
                _externalExporting = false; ApplyMapTaskState();
                ShowNotice(UiLanguage.Text("MainWindow_xaml_HandleEngineEvent_507F381756") + payload.GetProperty("directory").GetString());
                break;
            case "error":
            case "sceneError":
            case "protocolError":
                if (_browserPreviewRequestId is not null && payload.TryGetProperty("requestId", out var failedBrowserId) && failedBrowserId.GetString() == _browserPreviewRequestId)
                {
                    _browserPreviewRequestId = null; _externalExporting = false;
                    SetError(TaskError.FromPayload(payload));
                    break;
                }
                if (payload.TryGetProperty("context", out _) && payload.TryGetProperty("format", out _)) break;
                if (payload.TryGetProperty("documentEpoch", out var errorEpoch) &&
                    errorEpoch.GetInt32() != _engineDocumentEpoch) break;
                if (payload.TryGetProperty("requestId", out var errorId) && errorId.ValueKind == JsonValueKind.String && errorId.GetString() != _mapTask.RequestId) break;
                if (name == "sceneError")
                {
                    if (_viewerReady)
                        _ = FailPreviewAsync(TaskError.FromPayload(payload), "sceneCompile");
                }
                else SetError(TaskError.FromPayload(payload));
                break;
        }
    }

    private void HandleViewerEvent(string text)
    {
        var instance = _previewInstance;
        Task RunViewerAsync(Func<Task> action) => RunAsync(action, instance);
        try
        {
            using var document = JsonDocument.Parse(text);
            var frame = document.RootElement;
            var name = frame.GetProperty("type").GetString();
            if (name == "artworkSnapshotNeeded")
            {
                if (!MatchesCityArtwork(frame) || _cityArtworkOperation is not { } current) return;
                _ = RunViewerAsync(async () => {
                    var artwork = await _engine.RequestAsync("getCityArtworkSnapshot", new {
                        documentEpoch = current.Epoch, artworkRevision = current.Revision });
                    if (IsCurrentPreview(instance) && artwork.ValueKind == JsonValueKind.Object && _cityArtworkOperation?.Id == current.Id &&
                        MatchesCityArtwork(artwork) && current.SceneId == _sceneId && current.SceneRevision == _revision)
                        SendViewer(new { type = "loadArtwork", sceneId = _sceneId, revision = _revision, artwork });
                });
                return;
            }
            if (name == "artworkFailed")
            {
                if (!MatchesCityArtwork(frame)) return;
                HandleCityArtworkFailure(frame, instance);
                return;
            }
            if (name == "artworkPresented")
            {
                var artworkFrame = frame.Clone();
                if (!MatchesCityArtwork(artworkFrame) || _cityArtworkOperation is not { } operation ||
                    operation.SceneId != _sceneId || operation.SceneRevision != _revision) return;
                _cityArtworkUpdating = false; ApplyMapTaskState();
                _ = SetArtworkToolAsync(_artworkTool);
                RestoreArtworkView();
                TryFocusArtworkStyle();
                {
                    var elapsed = System.Diagnostics.Stopwatch.GetElapsedTime(operation.Started).TotalMilliseconds;
                    var delivery = new { artworkRevision = operation.Revision,
                        serializeMs = operation.SerializeMs, jsonChars = operation.JsonChars,
                        sendToAckMs = System.Diagnostics.Stopwatch.GetElapsedTime(operation.Sent).TotalMilliseconds };
                    _ = RunViewerAsync(async () => { await _engine.RequestAsync("artworkPresented", new {
                        documentEpoch = artworkFrame.GetProperty("documentEpoch").GetInt32(),
                        artworkRevision = artworkFrame.GetProperty("artworkRevision").GetInt32(),
                        operationId = operation.Id, operationKind = operation.Kind,
                        performance = artworkFrame.GetProperty("performance"), hostElapsedMs = elapsed,
                        hostDelivery = delivery }); });
                }
                return;
            }
            if (name == "artworkLeft")
            {
                if (_awaitingScene) return;
                if (MatchesCityArtwork(frame)) {
                    _ = RunViewerAsync(async () => { await TryLeaveArtworkEditorAsync(); });
                }
                return;
            }
            if (name == "requestLeaveArtwork")
            {
                if (MatchesCityArtwork(frame)) _ = RunViewerAsync(async () => { await TryLeaveArtworkEditorAsync(); });
                return;
            }
            if (name == "artworkViewChanged")
            {
                if (MatchesCityArtwork(frame)) {
                    var scale = frame.GetProperty("scale").GetDouble();
                    _artworkObservation.Text = $"{scale*100:0.#}%";
                    _artworkView = new ArtworkObservation(scale, frame.GetProperty("x").GetDouble(), frame.GetProperty("y").GetDouble(),
                        frame.GetProperty("viewportWidth").GetDouble(), frame.GetProperty("viewportHeight").GetDouble());
                }
                return;
            }
            if (name == "navigationOpened") { ShowImmersiveSuggestion(); return; }
            if (name == "exitImmersive") { SetImmersiveMode(false); return; }
            if (name == "previewQualityApplied")
            {
                if (_previewQualityRequestId is not null && frame.TryGetProperty("requestId", out var qualityRequest) &&
                    qualityRequest.GetString() == _previewQualityRequestId)
                    _previewQualityCompletion?.TrySetResult(frame.Clone());
                return;
            }
            if (name == "requestLayerVisibility")
            {
                _ = RunViewerAsync(() => RequestPreviewLayerAsync(frame.Clone()));
                return;
            }
            if (name == "mapInteractionGuideOpened") { _mapGuideOpen = true; return; }
            if (name == "mapInteractionGuideAcknowledged")
            {
                UserData.WriteMapInteractionGuideSeen(_ribbonLayoutDirectory);
                _mapInteractionGuideSeen = true;
                return;
            }
            if (name == "mapInteractionGuideClosed")
            {
                _mapGuideOpen = false;
                TryShowSimplifiedRibbonIntro();
                Root.DispatcherQueue.TryEnqueue(TryShowMapInteractionGuide);
                return;
            }
            if (name == "ready")
            {
                if (_viewerReady) return;
                _viewerReady = true;
                SendPreviewAppearance();
                SendInspectorSession();
                SendViewer(new { type = "setLanguage", language = UiLanguage.Language });
                SendViewer(new { type = "setPreviewQuality",
                    quality = JsonSerializer.SerializeToElement(_previewQuality, PreviewQualitySettings.JsonOptions) });
                _ = FinishPreviewStartupAsync(instance);
                return;
            }
            if (name is "sceneLoaded" or "sceneDetailError" or "scenePresentationReady" or "selectionChanged" or "selectionCleared" or "objectSelected" or "objectSelectionCleared" or "editSelectedObject")
            {
                if (frame.GetProperty("sceneId").GetString() != _sceneId || frame.GetProperty("revision").GetInt32() != _revision)
                {
                    StartupTrace.Write($"Ignored viewer event: {name}, expected={_sceneId}/{_revision}, received={frame}");
                    return;
                }
            }
            switch (name)
            {
                case "growthReady":
                case "growthPresented":
                case "growthError":
                    if (frame.GetProperty("sceneId").GetString() != _sceneId || frame.GetProperty("revision").GetInt32() != _revision ||
                        frame.GetProperty("job").GetString() != _growthJob) break;
                    if (name == "growthError")
                        _ = RunViewerAsync(() => GrowthDisplayFailedAsync(frame.GetProperty("message").GetString()));
                    else
                    {
                        GrowthPresented(frame.GetProperty("stage").GetInt32());
                        if (name == "growthReady") _growthReady?.TrySetResult(true);
                    }
                    break;
                case "sceneLoaded":
                    StartupTrace.Write($"Preview sceneLoaded: scene={_sceneId}, revision={_revision}, presentation={frame.GetProperty("performance").GetProperty("completion")}");
                    if (frame.TryGetProperty("bundleId", out var bundleId))
                        _ = RunViewerAsync(() => _engine.RequestAsync("previewPresented", new { bundleId = bundleId.GetString(),
                            revision = frame.GetProperty("revision").GetInt32(),
                            completion = frame.GetProperty("completion").GetString(), performance = frame.GetProperty("performance").Clone() }));
                    if (_revision < _cancelledBeforeRevision) break;
                    bool full = frame.GetProperty("completion").GetString() != "base";
                    if (!full && _completeScene == (_sceneId, _revision)) break;
                    if (full)
                    {
                        _completeScene = (_sceneId, _revision);
                        if (_growthReady != null) _growthReady.TrySetResult(false);
                        else if (GrowthOpen) _ = RunAsync(async () => { await PrepareGrowthAsync(); });
                    }
                    _awaitingScene = false;
                    if (_context != "metro")
                    {
                        if (!full && _mapTask.Active && _sceneWithFailedDetails != (_sceneId, _revision))
                        {
                            _awaitingScene = true;
                            _mapTask.PresentBase(UiLanguage.Text("MainWindow_xaml_HandleViewerEvent_4C810816D7"));
                            SetDocumentEnabled(CurrentDocumentAvailable && !_engineBusy);
                            ApplyMapTaskState();
                        }
                        else if (_mapTask.Active) CompleteMapTask(_mapTask.Generation);
                        else { _mapTask.Reset(true); ApplyMapTaskState(); }
                    }
                    var presentedScene = _sceneId;
                    var presentedRevision = _revision;
                    _ = RunViewerAsync(async () => {
                        await ApplyPresentedSceneStateAsync(presentedScene, presentedRevision);
                        if (IsCurrentPreview(instance)) TryPresentCityArtwork(); });
                    RestoreInspectorSelection();
                    RestoreBuildingHighlight();
                    break;
                case "scenePresentationReady":
                    if (frame.GetProperty("completion").GetString() == "complete")
                    {
                        _presentedGuideScene = (_sceneId, _revision);
                        TryShowMapInteractionGuide();
                    }
                    break;
                case "selectionChanged":
                    _selectedBounds = frame.GetProperty("bounds").Clone();
                    if (_selectedRegionSource != "random_spot") _selectedRegionSource = "selection";
                    UpdateCommandStates();
                    ApplyMapTaskState();
                    break;
                case "selectionCleared":
                    _selectedBounds = null;
                    _selectedRegionSource = null;
                    UpdateCommandStates();
                    break;
                case "objectSelected":
                    if (AcceptInspectorEvent(frame)) _ = RunViewerAsync(() => ShowObjectInspectorAsync(frame));
                    break;
                case "editSelectedObject":
                    EditSelectedMapObject(frame);
                    break;
                case "objectSelectionCleared":
                    if (AcceptInspectorEvent(frame) && frame.TryGetProperty("origin", out var origin) && origin.GetString() == "user")
                        ClearInspectorObject(clearHighlight: false);
                    break;
                case "sceneDetailError":
                    _sceneWithFailedDetails = (_sceneId, _revision);
                    if (_awaitingScene && _mapTask.HasMap) CompleteMapTask(_mapTask.Generation);
                    ShowNotice(frame.GetProperty("message").GetString()!);
                    break;
                case "renderError":
                case "sceneDiscarded":
                    StartupTrace.Write("Viewer event: " + frame);
                    if (name == "sceneDiscarded" && frame.GetProperty("outcome").GetString() == "stale") break;
                    if (frame.TryGetProperty("fatal", out var fatal) && !fatal.GetBoolean())
                    {
                        OperationError.Severity = frame.TryGetProperty("severity", out var severity) && severity.GetString() == "info"
                            ? InfoBarSeverity.Informational : InfoBarSeverity.Warning;
                        OperationError.Message = frame.GetProperty("message").GetString();
                        OperationError.IsOpen = true;
                        break;
                    }
                    if (frame.TryGetProperty("sceneId", out var failedScene) && failedScene.GetString() != _sceneId ||
                        frame.TryGetProperty("revision", out var failedRevision) && failedRevision.GetInt32() != _revision) break;
                    _ = FailPreviewAsync(new InvalidOperationException(frame.GetProperty("message").GetString()), "sceneLoad");
                    break;
                case "previewContextLost":
                    if (_fullSceneCompiled && !_previewWaitDismissed) _previewSlow = true;
                    ApplyMapTaskState();
                    break;
                case "previewContextRestored":
                    _previewSlow = false; ApplyMapTaskState();
                    break;
            }
        }
        catch (Exception error) { _ = FailPreviewAsync(error, "viewerMessage"); }
    }

    private void SendViewer(object command)
    {
        if (!_viewerReady || MapView.CoreWebView2 is null) return;
        MapView.CoreWebView2.PostWebMessageAsJson(JsonSerializer.Serialize(command));
    }

    private async Task SafeRequestAsync(string method, object? parameters = null)
    {
        try { await _engine.RequestAsync(method, parameters); }
        catch (Exception error) { SetError(error); }
    }

    private async Task RunAsync(Func<Task> run, int? previewInstance = null)
    {
        try { await run(); }
        catch (Exception error)
        {
            if (!_closing && (previewInstance is null || IsCurrentPreview(previewInstance.Value))) SetError(error);
        }
    }

    private void SetError(Exception error)
    {
        var failure = TaskError.FromException(error,
            _context == "metro" ? UiLanguage.Text("Failure_Metro") : UiLanguage.Text("Failure_Operation"), _mapTask.Phase.ToString());
        if (error is not TaskError)
            failure = failure.WithDetails(failure.Details + $"\nRequestId: {_mapTask.RequestId}\nDocumentGeneration: {_documentGeneration}");
        SetError(failure);
    }

    private void SetError(TaskError error)
    {
        SetError(error.Message, error.Details);
        OperationError.Content = ErrorFeedback.Actions(error, Root);
    }

    private void SetError(string message, string? details = null)
    {
        OperationError.Content = null;
        _recentErrors.Enqueue(DateTime.Now.ToString("HH:mm:ss") + " " + (details ?? message));
        while (_recentErrors.Count > 30) _recentErrors.Dequeue();
        StartupTrace.Write("Error: " + (details ?? message));
        OperationError.Severity = InfoBarSeverity.Error;
        OperationError.Message = message;
        OperationError.IsOpen = true;
    }
}
