// 处理主窗口命令及其调度。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using RibbonSpace;
using RibbonSpace.Controls;
using RibbonSpace.State;
using Windows.System;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private readonly List<(RibbonToggleButton Button, ToggleMenuFlyoutItem Item)> _ribbonLabelMenuItems = new();

    private void AddRibbonLabelCommand(RibbonToggleButton button, RoutedEventHandler action)
    {
        button.Click += action;
        var item = new ToggleMenuFlyoutItem
        {
            Text = button.Label,
            Icon = button.Icon is FontIcon font
                ? new FontIcon { Glyph = font.Glyph, FontFamily = font.FontFamily, FontSize = 16 }
                : RibbonItemHelper.CreateMenuIcon(button.Icon),
        };
        // 上游 Toggle 的菜单副本不转发 Click；两处复用同一个现有处理器。
        item.Click += action;
        _ribbonLabelMenuItems.Add((button, item));
    }

    private void ConfigureSimplifiedLayers()
    {
        var tab = _layersTab!;
        foreach (var item in tab.Groups.SelectMany(group => group.Items).OfType<IRibbonItemEditable>())
        {
            item.SimplifiedLabel = RibbonSimplifiedLabel.Show;
            item.SimplifiedVisibility = RibbonSimplifiedVisibility.Overflow;
        }
        foreach (var key in new[] { "terrain", "water", "road", "building", "railway", "metro", "label" })
            _layerButtons[key].SimplifiedVisibility = RibbonSimplifiedVisibility.Pinned;
        _lineLabelToggles.Single(item => item.Context == "map").Toggle.Button.SimplifiedVisibility = RibbonSimplifiedVisibility.Pinned;
        _returnToMapLayers!.SimplifiedVisibility = RibbonSimplifiedVisibility.Pinned;

        var labels = _layerButtons["label"];
        var labelGroup = tab.Groups.Single(group => group.Items.Contains(labels));
        foreach (var item in labelGroup.Items.OfType<IRibbonItemEditable>().Where(item => !ReferenceEquals(item, labels)))
            item.SimplifiedVisibility = RibbonSimplifiedVisibility.Hidden;
        // 1.1.0 的 GetOverflowItems 仍返回 Hidden 项，需要同时折叠其源控件。
        void UpdateLabelChildren()
        {
            foreach (var item in labelGroup.Items.OfType<FrameworkElement>().Where(item => !ReferenceEquals(item, labels)))
                item.Visibility = Ribbon.DisplayMode == RibbonDisplayMode.Simplified ? Visibility.Collapsed : Visibility.Visible;
        }
        Ribbon.RegisterPropertyChangedCallback(Ribbon.DisplayModeProperty, (_, _) => UpdateLabelChildren());
        UpdateLabelChildren();
        var menu = (MenuFlyout)labels.Flyout!;
        var details = menu.Items.Single();
        menu.Opening += (_, _) =>
        {
            menu.Items.Clear();
            if (Ribbon.DisplayMode == RibbonDisplayMode.Simplified)
            {
                foreach (var (button, item) in _ribbonLabelMenuItems)
                {
                    item.IsChecked = button.IsChecked == true;
                    item.IsEnabled = button.IsEnabled;
                    menu.Items.Add(item);
                }
                menu.Items.Add(new MenuFlyoutSeparator());
            }
            menu.Items.Add(details);
        };

        var overflow = tab.OverflowButton;
        overflow.Label = UiLanguage.Text("Ribbon_MoreLayers");
        overflow.ShowLabel = true;
        overflow.ActualShowLabel = true;
        // 上游每次应用布局都会将溢出按钮设为仅图标，图层页保留可读名称。
        overflow.RegisterPropertyChangedCallback(RibbonButton.ActualShowLabelProperty,
            (_, _) => { if (!overflow.ActualShowLabel) overflow.ActualShowLabel = true; });
        ToolTipService.SetToolTip(overflow, overflow.Label);
    }

    private void ConfigureRibbonDisplayMenu()
    {
        Ribbon.IsDisplayOptionsButtonVisible = false;
        var menu = new MenuFlyout();
        RadioMenuFlyoutItem AddOption(string key, string group, IconElement icon, Action select)
        {
            var item = new RadioMenuFlyoutItem
            {
                Text = UiLanguage.Text(key), GroupName = group, Icon = icon,
            };
            item.Click += (_, _) => select();
            menu.Items.Add(item);
            return item;
        }
        void SelectLayout(RibbonDisplayMode mode)
        {
            SetImmersiveMode(false);
            Ribbon.DisplayMode = mode;
        }
        var simplified = AddOption("Ribbon_Simplified", "ribbonLayout", RibbonIcons.Named("layout-navbar"), () => SelectLayout(RibbonDisplayMode.Simplified));
        var classic = AddOption("Ribbon_Classic", "ribbonLayout", RibbonIcons.Named("layout-rows"), () => SelectLayout(RibbonDisplayMode.Classic));
        var immersive = AddOption("Workspace_Immersive", "ribbonLayout", RibbonIcons.Named("maximize"), () => SetImmersiveMode(true));
        menu.Opening += (_, _) =>
        {
            simplified.IsChecked = !_immersive && Ribbon.DisplayMode == RibbonDisplayMode.Simplified;
            classic.IsChecked = !_immersive && Ribbon.DisplayMode == RibbonDisplayMode.Classic;
            immersive.IsChecked = _immersive;
        };
        WorkspaceModeButton.Flyout = menu;
        void UpdateMode()
        {
            var isSimplified = Ribbon.DisplayMode == RibbonDisplayMode.Simplified;
            WorkspaceModeButton.Content = UiLanguage.Text(isSimplified ? "Ribbon_Simplified" : "Ribbon_Classic");
            _settingsOpen = !isSimplified;
            UpdateScaleAndLayout();
        }
        Ribbon.RegisterPropertyChangedCallback(Ribbon.DisplayModeProperty, (_, _) => UpdateMode());
        UpdateMode();
    }

    private static void ConfigureRibbonGalleryLayout(RibbonGallery gallery)
    {
        var classicWidth = gallery.Width;
        // 单行使用上游下拉图库，不保留经典预览条的固定宽度。
        gallery.RegisterPropertyChangedCallback(RibbonControlBase.IsSimplifiedProperty,
            (_, _) => gallery.Width = gallery.IsSimplified ? double.NaN : classicWidth);
    }

    private void ConfigureRibbonLayout()
    {
        ConfigureSimplifiedLayers();
        // 图层页保留按钮尺寸，空间不足时使用控件自带的左右翻页。
        void UpdateLayerPaging() => Ribbon.IsAdaptiveLayoutEnabled = !ReferenceEquals(Ribbon.SelectedTab, _layersTab);
        Ribbon.RegisterPropertyChangedCallback(Ribbon.SelectedTabProperty, (_, _) => UpdateLayerPaging());
        UpdateLayerPaging();
        ConfigureRibbonDisplayMenu();
        _ribbonLayout = UserData.ReadRibbonLayout(_ribbonLayoutDirectory);
        _mapInteractionGuideSeen = UserData.ReadMapInteractionGuideSeen(_ribbonLayoutDirectory);
        _draftWelcomeSeen = UserData.DraftWelcomeSeen(_ribbonLayoutDirectory);
        // 仅恢复布局；选项卡、命令与地图参数仍由现有逻辑管理。
        Ribbon.ApplyState(new RibbonState
        {
            DisplayMode = Enum.Parse<RibbonDisplayMode>(_ribbonLayout.DisplayMode),
            VisibilityMode = Enum.Parse<RibbonVisibilityMode>(_ribbonLayout.VisibilityMode),
            IsQuickAccessVisible = false,
        });
        Ribbon.StateChanged += (_, _) =>
        {
            var state = Ribbon.GetState();
            SaveRibbonLayout(_ribbonLayout with { DisplayMode = state.DisplayMode.ToString(), VisibilityMode = state.VisibilityMode.ToString() });
        };
    }

    private UserData.RibbonLayout _ribbonLayout = null!;
    private TeachingTip? _phoneTip;

    private void TryShowPhoneTip()
    {
        if (_phoneTip is not null || _immersive || _immersiveTip?.IsOpen == true || _context != "map" ||
            Root.XamlRoot is null || !_commands.TryGetValue("map.send_phone", out var command) ||
            command.Controls.OfType<RibbonButton>().FirstOrDefault() is not { IsLoaded: true, IsEnabled: true,
                Visibility: Visibility.Visible, ActualWidth: > 0 } target) return;
        var tip = _phoneTip = new TeachingTip
        {
            Target = target,
            Title = UiLanguage.Text("Phone_Try"),
            ActionButtonContent = UiLanguage.Text("Phone_Send"),
            CloseButtonContent = UiLanguage.Text("Ribbon_IntroLater"),
            IsLightDismissEnabled = true,
            PreferredPlacement = TeachingTipPlacementMode.Bottom,
        };
        tip.ActionButtonClick += async (_, _) =>
        {
            tip.IsOpen = false;
            await ExecuteCommandAsync("map.send_phone");
        };
        Root.Children.Add(tip);
        tip.IsOpen = true;
    }

    private bool _simplifiedIntroPending;
    private TeachingTip? _simplifiedRibbonIntro;

    private void SaveRibbonLayout(UserData.RibbonLayout layout)
    {
        if (layout == _ribbonLayout) return;
        try
        {
            UserData.WriteRibbonLayout(_ribbonLayoutDirectory, layout);
            _ribbonLayout = layout;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            SetError(error);
        }
    }

    private void PrepareSimplifiedRibbonIntro(Version version)
    {
        _simplifiedIntroPending = UserData.ShouldOfferSimplifiedIntro(_ribbonLayout, version);
        TryShowSimplifiedRibbonIntro();
    }

    private void TryShowSimplifiedRibbonIntro()
    {
        if (!_simplifiedIntroPending || _mapGuideOpen || _draftWelcomeOpen || _closing || !_viewerReady || _mapTask.Active || _mapTask.Phase == MapTaskPhase.Error || _engineBusy || OperationError.IsOpen || MapReadNotice.IsOpen ||
            Ribbon.DisplayMode != RibbonDisplayMode.Classic || Root.XamlRoot is null) return;
        _simplifiedIntroPending = false;
        var tip = _simplifiedRibbonIntro = new TeachingTip
        {
            Target = WorkspaceModeButton,
            Title = UiLanguage.Text("Ribbon_IntroTitle"),
            Subtitle = UiLanguage.Text("Ribbon_IntroDescription"),
            ActionButtonContent = UiLanguage.Text("Ribbon_IntroTry"),
            CloseButtonContent = UiLanguage.Text("Ribbon_IntroLater"),
            IsLightDismissEnabled = true,
            PreferredPlacement = TeachingTipPlacementMode.BottomLeft,
        };
        tip.ActionButtonClick += (_, _) =>
        {
            Ribbon.DisplayMode = RibbonDisplayMode.Simplified;
            tip.IsOpen = false;
        };
        tip.RegisterPropertyChangedCallback(TeachingTip.IsOpenProperty, (_, _) =>
        {
            if (!tip.IsOpen)
            {
                SaveRibbonLayout(_ribbonLayout with { SimplifiedIntroSeen = true });
                SendPreviewUiState(); TryShowMapInteractionGuide();
            }
        });
        Root.Children.Add(tip);
        tip.IsOpen = true;
        SendPreviewUiState();
    }

    private sealed record UiCommand(Func<Task> Run, bool Document, List<Control> Controls);
    private readonly Dictionary<string, UiCommand> _commands = new();
    private readonly HashSet<string> _openingEditors = new();
    private bool _documentEnabled, _inspectorOpen, _allowMainClose, _closingEditors;
    private bool _settingsOpen;
    private bool HasCs2Document => _snapshot.ValueKind == JsonValueKind.Object &&
        _snapshot.GetProperty("hasDocument").GetBoolean() && _snapshot.GetProperty("sourceGame").GetString() == "cs2";
    private int _documentGeneration, _pendingFieldWrites;
    private void ApplyPendingSettingsSnapshot() => RefreshLayerBindings();
    private static bool HasFocusedField(DependencyObject root)
    {
        if (root is Control field && (field is TextBox || field is NumberBox || field is ComboBox) && field.FocusState != FocusState.Unfocused) return true;
        for (var i = 0; i < Microsoft.UI.Xaml.Media.VisualTreeHelper.GetChildrenCount(root); i++)
            if (HasFocusedField(Microsoft.UI.Xaml.Media.VisualTreeHelper.GetChild(root, i))) return true;
        return false;
    }
    internal async Task ApplyEditorChangesAsync()
    {
        if (_closing || _allowMainClose) return;
        await RefreshLivePreviewAsync();
        await RefreshSnapshotAsync();
    }
    private async Task CloseEditorsAndWindowAsync()
    {
        if (_closingEditors) return;
        _closingEditors = true;
        try
        {
            if (!await ReleaseRmpAsync()) return;
            if (!await CloseEditorsAsync()) return;
            await FlushContextWritesAsync();
            _closing = true;
            UpdateCommandStates();
            StatusText.Text = UiLanguage.Text("MainWindow_Commands_CloseEditorsAndWindowAsync_663E1A1ED3");
            await _engine.CloseAsync();
            _allowMainClose = true; Close();
        }
        finally { _closingEditors = false; }
    }
    private async Task<bool> CloseEditorsAsync()
    {
        if (_exportWindow is { } export && !await export.RequestCloseAsync()) return false;
        if (_cityArtwork && !await TryLeaveArtworkEditorAsync()) return false;
        CloseBuildingList();
        if (_themeEditor is { } theme && !await theme.RequestCloseAsync()) return false;
        if (_poiEditor is { } poi && !await poi.RequestCloseAsync()) return false;
        if (_mapPoiSettingsWindow is { } settings && !await settings.RequestCloseAsync()) return false;
        if (_previewSettingsWindow is { } previewSettings && !await previewSettings.RequestCloseAsync()) return false;
        return true;
    }
    private ExportWindow? _exportWindow;
    private async Task ShowExportAsync(string? format = null, string? contextOverride = null, object? regionOverride = null, int? growthStage = null)
    {
        await FlushContextWritesAsync();
        var fromDraft = _cityArtwork && contextOverride is null && format is null or "PNG";
        var context = contextOverride ?? (_context == "map" ? "normal" : _context);
        var rmp = context == "metro" && format != "RMG";
        if (rmp && (_rmpView?.IsReady != true || RmpBlocked)) return;
        if (_exportWindow is { } existing)
        {
            existing.Activate();
            return;
        }
        if (!_openingEditors.Add("export")) return;
        try
        {
        var generation = _documentGeneration;
        var expectedContext = _context;
        JsonElement? draftState = null;
        var editor = _artworkEditor;
        if (fromDraft)
        {
            if (_themeGalleries is { } galleries) await galleries.PendingSelection;
            if (!_cityArtwork || editor != _artworkEditor) return;
            if (editor is not null && !await editor.FlushForExportAsync()) return;
            if (_artworkConfig is not null) await UpdateArtworkConfigurationAsync();
            await _artworkWriteTail;
            var state = await _engine.RequestAsync("getCityArtworkState", new { documentEpoch = _engineDocumentEpoch });
            if (!state.GetProperty("active").GetBoolean()) return;
            draftState = state;
        }
        var profile = await _engine.RequestAsync("getExportProfile", new { context, growthStage });
        if (_closing || _allowMainClose || generation != _documentGeneration || _context != expectedContext ||
            (fromDraft && (!_cityArtwork || editor != _artworkEditor))) return;
        var window = _exportWindow = new ExportWindow(_engine, profile, regionOverride, format,
            owner: this,
            rotationChanged: async () =>
            {
                await RefreshSnapshotAsync();
                if (_compatibilityPreview) QueueCompatibilityPreview();
            },
            exportRmp: rmp ? _rmpView!.ExportFileAsync : null,
            draftState: draftState, setDraftPolicy: async (expectedRevision, changes) =>
            {
                var operation = StartCityArtworkOperation("update");
                try
                {
                    return await _engine.RequestAsync("setDraftPoiPolicy", new { documentEpoch = operation.Epoch,
                        operationId = operation.Id, expectedRevision, changes });
                }
                catch
                {
                    if (_cityArtworkOperation?.Id == operation.Id) { _cityArtworkUpdating = false; ApplyMapTaskState(); }
                    throw;
                }
            }, growthStage: growthStage, growthPlayback: growthStage.HasValue ? _growthPlayback : null);
        if (fromDraft) window.BusyChanged += ApplyMapTaskState;
        try
        {
            await window.ShowAsync();
            if (window.GoToDraft && _cityArtwork && editor == _artworkEditor && _artworkPages is not null)
            {
                if (_artworkTab is not null) Ribbon.SelectedTab = _artworkTab;
                _settingsOpen = true;
                _artworkPages.SelectedItem = _artworkDraftTab;
                UpdateScaleAndLayout();
            }
        }
        finally
        {
            if (_exportWindow == window) _exportWindow = null;
            if (!_closing && !_allowMainClose && _context == "map") RefreshMapOverview();
        }
        }
        finally { _openingEditors.Remove("export"); }
    }

    private void RegisterCommand(string id, Func<Task> run, bool document, Control control, VirtualKey? key = null,
        VirtualKeyModifiers modifiers = VirtualKeyModifiers.Control)
    {
        if (!_commands.TryGetValue(id, out var command))
        {
            command = new UiCommand(run, document, new()); _commands.Add(id, command);
            if (key is { } shortcut)
            {
                var accelerator = new KeyboardAccelerator { Key = shortcut, Modifiers = modifiers };
                accelerator.Invoked += async (_, args) =>
                {
                    if (_context != "metro" && id is "rmp.undo" or "rmp.redo") return;
                    if (!CommandEnabled(id, command)) return;
                    if (_context == "metro" && _rmpView?.HasWebFocus == true &&
                        id is "file.open" or "map.save_png" or "workspace.saveAs" or "workspace.export" or "rmp.undo" or "rmp.redo") return;
                    if (id is "rmp.undo" or "rmp.redo" && HasFocusedField(Root)) return;
                    args.Handled = true; await ExecuteCommandAsync(id);
                };
                Root.KeyboardAccelerators.Add(accelerator);
            }
        }
        command.Controls.Add(control);
    }
    private bool CommandEnabled(string id, UiCommand command)
    {
        var busy = _engineBusy || _engineUnavailable;
        if (_closing) return false;
        if (id.StartsWith("editor.", StringComparison.Ordinal)) return EditorCommandEnabled(id);
        if (id == "app.cancel") return !_engineUnavailable && (_generatingRmp ? _mapTask.CanCancel && !_cancellingRmp : busy || _mapTask.Active || _cityArtwork);
        if (id == "file.open_city" || id == "file.open" && _context != "metro") return true;
        if (RmpBlocked) return false;
        if (id == "view.metro.refresh") return _context == "metro" && _documentEnabled && !busy;
        if (id == "rmp.open") return _context == "metro" && !busy;
        if (id.StartsWith("rmp.") || _context == "metro" && id is "map.save_png" or "workspace.saveAs" or "workspace.export")
            return _context == "metro" && _rmpView?.IsReady == true &&
                (id != "rmp.showDefaultNames" || RmpState("showNames")) &&
                (id != "rmp.undo" || RmpState("canUndo")) && (id != "rmp.redo" || RmpState("canRedo"));
        if (id == "app.language") return !busy && _pendingFieldWrites == 0 && !_closingEditors && !_changingLanguage;
        if (id == "map.edit_city") return _documentEnabled && PreviewInteractive && _context != "metro" &&
            !_cityArtwork && !_openingArtwork && !_compatibilityPreview && !string.IsNullOrEmpty(_sceneId) && !busy;
        if (id is "map.rotate_counterclockwise" or "map.rotate_clockwise")
            return _documentEnabled && _context != "metro" && !busy;
        if (id is "file.open" or "map.save_png" or "workspace.saveAs" or "workspace.export" && busy) return false;
        if (command.Document && !_documentEnabled) return false;
        if (id is "view.transit.lines" or "layer.poi.facilities")
            return !busy && (id != "layer.poi.facilities" || _context == "map" && HasCs2Document);
        if (id == "map.select_region") return _documentEnabled && PreviewInteractive && _context != "metro";
        if (id == "create.city_growth") return _documentEnabled && _context == "map" && !_cityArtwork
            && PreviewInteractive && _completeScene == (_sceneId, _revision) && !_compatibilityPreview && !busy;
        if (id == "map.send_phone") return _documentEnabled && _context == "map" && !busy && !_cityArtwork;
        if (id == "create.web_map") return _documentEnabled && _context == "map";
        if (id is "map.render_selection" or "map.clear_selection") return _documentEnabled && _selectedBounds is not null && _context != "metro";
        return true;
    }
    private async Task ExecuteCommandAsync(string id)
    {
        if (_commands.TryGetValue(id, out var command) && CommandEnabled(id, command)) await RunAsync(command.Run);
        UpdateCommandStates();
    }
    private void UpdateCommandStates()
    {
        _workflowDialog?.SetDraftAvailable(CanChooseDraft);
        if (_artworkThemeGallery is not null) _artworkThemeGallery.IsEnabled = EditorCommandEnabled("editor.themes");
        foreach (var (id, command) in _commands)
            foreach (var control in command.Controls)
            {
                control.IsEnabled = CommandEnabled(id, command);
                if (id == "map.select_region")
                    ToolTipService.SetToolTip(control, UiLanguage.Text(_compatibilityPreview
                        ? "Preview_CompatibilityNotice/Text" : "MainWindow_Commands_BuildWorkspaceCommands_840A04872A"));
                if (id == "map.save_png" && control is RibbonButton saveButton)
                    saveButton.Label = _context == "metro" ? RmpText("Save") : UiLanguage.Text("MainWindow_xaml_BuildRibbon_76420433F2");
                if (id == "layer.poi.facilities")
                    control.Visibility = HasCs2Document ? Visibility.Visible : Visibility.Collapsed;
            }
        if (_facilitySelectionGroup is not null)
            _facilitySelectionGroup.IsGroupVisible = HasCs2Document;
    }
    private readonly List<(Button Button, MenuFlyoutItem Overflow)> _mapToolbarActions = new();
    private Button? _mapToolbarMore;
    private void LayoutToolbar()
    {
        if (_mapToolbarMore is null) return;
        var width = ViewerToolbar.ActualWidth;
        var sizes = _mapToolbarActions.Select(item =>
        {
            var content = (FrameworkElement)item.Button.Content;
            content.Measure(new Windows.Foundation.Size(double.PositiveInfinity, double.PositiveInfinity));
            return content.DesiredSize.Width + item.Button.Padding.Left + item.Button.Padding.Right +
                item.Button.BorderThickness.Left + item.Button.BorderThickness.Right;
        }).ToArray();
        _mapToolbarMore.Visibility = Visibility.Visible;
        _mapToolbarMore.Measure(new Windows.Foundation.Size(double.PositiveInfinity, double.PositiveInfinity));
        var available = sizes.Sum() + Math.Max(0, sizes.Length - 1) * ViewerToolbar.ColumnSpacing <= width
            ? width : width - _mapToolbarMore.DesiredSize.Width - ViewerToolbar.ColumnSpacing;
        var used = 0.0;
        var visible = 0;
        while (visible < sizes.Length && used + sizes[visible] <= available)
        {
            used += sizes[visible] + ViewerToolbar.ColumnSpacing;
            visible++;
        }
        ViewerToolbar.ColumnDefinitions.Clear(); ViewerToolbar.RowDefinitions.Clear();
        for (var i = 0; i < _mapToolbarActions.Count; i++)
        {
            var (button, overflow) = _mapToolbarActions[i];
            button.Visibility = i < visible ? Visibility.Visible : Visibility.Collapsed;
            overflow.Visibility = i < visible ? Visibility.Collapsed : Visibility.Visible;
            if (i < visible)
            {
                ViewerToolbar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                Grid.SetColumn(button, i);
            }
        }
        _mapToolbarMore.Visibility = visible < sizes.Length ? Visibility.Visible : Visibility.Collapsed;
        if (visible < sizes.Length)
        {
            ViewerToolbar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(_mapToolbarMore, visible);
        }
    }
    private void ApplyCommandMetadata(JsonElement metadata)
    {
        if (!metadata.TryGetProperty("commands", out var commands)) return;
        foreach (var command in commands.EnumerateObject())
            if (_commands.TryGetValue(command.Name, out var binding))
                foreach (var control in binding.Controls)
                    ToolTipService.SetToolTip(control, command.Value.GetProperty("label").GetString() + " " + command.Value.GetProperty("shortcut").GetString());
    }
    private void BuildWorkspaceCommands()
    {
        ArtworkEntryButton.Content = UiLanguage.Text("Artwork_Enter");
        RegisterCommand("map.edit_city", CreateCityArtworkAsync, true, ArtworkEntryButton);
        ArtworkEntryButton.Click += async (_, _) => await ExecuteCommandAsync("map.edit_city");
        var previewSettingsCommand = new Button { Visibility = Visibility.Collapsed };
        RegisterCommand("settings.preview", ShowPreviewSettingsAsync, false, previewSettingsCommand);
        OverviewButton.Click += (_, _) => ShowMapOverview();
        BuildingListButton.Click += (_, _) => _ = RunAsync(ShowBuildingListAsync);
        ViewerToolbar.SizeChanged += (_, _) => LayoutToolbar();
        MapToolbarHeader.SizeChanged += (_, _) =>
            ContextText.Visibility = MapToolbarHeader.ActualWidth < 900 ? Visibility.Collapsed : Visibility.Visible;
        ConfigureImmersiveMode();
        SettingsPanel.LostFocus += (_, _) => Root.DispatcherQueue.TryEnqueue(ApplyPendingSettingsSnapshot);
        InspectorPanel.LostFocus += (_, _) => Root.DispatcherQueue.TryEnqueue(ApplyPendingSettingsSnapshot);
        Button InspectorCloseButton(string id)
        {
            var button = ObjectInspectorPanel.IconButton("layout-sidebar-right-collapse", UiLanguage.Text("Sidebar_HideInspector"), id);
            button.Click += (_, _) => { _inspectorOpen = false; UpdateScaleAndLayout(); };
            return button;
        }
        InspectorCloseSlot.Content = InspectorCloseButton("inspector.selected.hide");
        InspectorEmptyClose.Content = InspectorCloseButton("inspector.empty.hide");
        InspectorToggle.Click += (_, _) => { _inspectorOpen = !_inspectorOpen; UpdateScaleAndLayout(); };
        SettingsToggle.Click += (_, _) => { _settingsOpen = !_settingsOpen; UpdateScaleAndLayout(); };
        var mapActions = new (string Id, string Label, IconElement Icon, Func<Task> Run, VirtualKey? Shortcut)[]
        {
            ("map.edit_city", UiLanguage.Text("Artwork_Enter"), new SymbolIcon(Symbol.Edit), CreateCityArtworkAsync, null),
            ("map.rotate_counterclockwise", UiLanguage.Text("Map_RotateCounterclockwise"), RibbonIcons.Named("rotate"), () => RotateMapAsync(-90), null),
            ("map.rotate_clockwise", UiLanguage.Text("Map_RotateClockwise"), RibbonIcons.Named("rotate-clockwise"), () => RotateMapAsync(90), null),
            ("map.select_region", UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_840A04872A"), new SymbolIcon(Symbol.SelectAll), () => { _selectedRegionSource = "selection"; SendViewer(new { type = "beginSelection" }); return Task.CompletedTask; }, null),
            ("map.clear_selection", UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_BCE2377283"), new SymbolIcon(Symbol.Clear), () => { _selectedBounds = null; _selectedRegionSource = null; SendViewer(new { type = "clearSelection" }); return Task.CompletedTask; }, null),
            ("map.render_selection", UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_9B8845539A"), new SymbolIcon(Symbol.Save), ExportSelectionAsync, null),
            ("map.refresh_preview", UiLanguage.Text("MainWindow_Commands_BuildWorkspaceCommands_AEE8874341"), new SymbolIcon(Symbol.Refresh), CompilePreviewAsync, VirtualKey.P),
        };
        foreach (var (id, label, icon, run, shortcut) in mapActions)
        {
            var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAccessibilityView(icon,
                Microsoft.UI.Xaml.Automation.Peers.AccessibilityView.Raw);
            content.Children.Add(new Viewbox { Child = icon, Width = 14, Height = 14 });
            content.Children.Add(new TextBlock { Text = label, FontSize = 12, VerticalAlignment = VerticalAlignment.Center });
            var button = new Button { Content = content, HorizontalAlignment = HorizontalAlignment.Left,
                MinWidth = 0, MinHeight = 32, Height = 32, Padding = new Thickness(8, 3, 8, 3) };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, label);
            RegisterCommand(id, run, true, button, shortcut);
            button.Click += async (_, _) => await ExecuteCommandAsync(id);
            ViewerToolbar.Children.Add(button);
            var overflow = new MenuFlyoutItem { Text = label };
            RegisterCommand(id, run, true, overflow);
            overflow.Click += async (_, _) => await ExecuteCommandAsync(id);
            _mapToolbarActions.Add((button, overflow));
        }
        var moreMenu = new MenuFlyout();
        foreach (var (_, overflow) in _mapToolbarActions) moreMenu.Items.Add(overflow);
        _mapToolbarMore = new Button { Content = new SymbolIcon(Symbol.More), Flyout = moreMenu,
            Height = 32, MinHeight = 32, Padding = new Thickness(8, 3, 8, 3) };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(_mapToolbarMore, UiLanguage.Text("Workspace_MoreActions"));
        ToolTipService.SetToolTip(_mapToolbarMore, UiLanguage.Text("Workspace_MoreActions"));
        ViewerToolbar.Children.Add(_mapToolbarMore);
        var export = new Button { Visibility = Visibility.Collapsed };
        RegisterCommand("map.export", () => _context == "metro" ? ShowExportAsync() : ChooseExportAsync(), true, export);
        UpdateCommandStates();
    }

    private async Task RotateMapAsync(int delta)
    {
        if (_cityArtwork && _artworkConfig is { } config && _artworkRotation is not null)
        {
            var next = (config.GetProperty("rotation").GetInt32() + delta + 360) % 360;
            _artworkRotation.SelectedItem = _artworkRotation.Items.OfType<ComboBoxItem>().Single(item => (int)item.Tag == next);
            await UpdateArtworkConfigurationAsync(); return;
        }
        var epoch = _engineDocumentEpoch;
        await _engine.RequestAsync("setOutputOption", new { key = "rotationDelta", value = delta, documentEpoch = epoch });
        if (_closing || epoch != _engineDocumentEpoch) return;
        if (_compatibilityPreview) QueueCompatibilityPreview();
        await RefreshSnapshotAsync();
        if (!_closing && epoch == _engineDocumentEpoch && _cityArtwork) await RefreshCityArtworkAsync();
    }

    private void ApplySharedRotation()
    {
        if (_cityArtwork) return;
        var rotation = _snapshot.GetProperty("output").GetProperty("rotation").GetInt32();
        SendViewer(new { type = "setOutputRotation", rotation });
        _exportWindow?.SetSharedRotation(rotation);
    }
}
