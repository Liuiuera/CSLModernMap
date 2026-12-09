// 管理主窗口的图层列表和可见性。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using RibbonSpace;
using RibbonSpace.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    // 绑定属于页面和文档，而不是当前选中的地图对象。
    // 清空页面前注销绑定，避免延迟焦点或弹出事件写回。
    private sealed class LayerBinding
    {
        public required Control Control;
        public required StackPanel Scope;
        public required int Generation;
        public required Action ReadSnapshot;
        public required Func<bool> Enabled;
        public bool Syncing;
        public int PendingWrites;
    }
    private readonly List<LayerBinding> _layerBindings = new();
    private Task _layerWriteTail = Task.CompletedTask;
    private readonly Dictionary<string, RibbonToggleButton> _labelChildButtons = new();
    private readonly List<RibbonButton> _mapLayerSettingsButtons = new();
    private readonly Dictionary<string, RibbonToggleButton> _gameNamesButtons = new();
    private RibbonToggleButton? _decorativePoiButton;
    private RibbonTab? _layersTab;
    private RibbonTab? _styleTab;
    private RibbonGroup? _layerContextGroup;
    private RibbonGroup? _facilitySelectionGroup;
    private RibbonButton? _returnToMapLayers;
    private readonly (string Key, string Title)[] LabelChildren =
    {
        ("road_text", UiLanguage.Text("MainWindow_Layers_LabelChildren_8C919EE4A4")),
        ("district_text", UiLanguage.Text("MainWindow_Layers_LabelChildren_5939962905")),
        ("transit_icon", UiLanguage.Text("MainWindow_Layers_LabelChildren_4C2772DFEA")),
        ("transit_icon_text", UiLanguage.Text("MainWindow_Layers_LabelChildren_9239670615")),
        ("facility_icon", UiLanguage.Text("MainWindow_Layers_LabelChildren_905692C294")),
        ("facility_icon_text", UiLanguage.Text("MainWindow_Layers_LabelChildren_4AA668A329")),
        ("ordinary_icon", UiLanguage.Text("MainWindow_Layers_LabelChildren_5D8DBF6BD5")),
        ("ordinary_icon_text", UiLanguage.Text("MainWindow_Layers_LabelChildren_F82CD9C67B")),
        ("area_icon", UiLanguage.Text("Poi_AreaIcons")),
        ("area_icon_text", UiLanguage.Text("Poi_AreaNames")),
    };

    private bool LabelChildEnabled(string key) => key switch
    {
        "facility_icon_text" or "ordinary_icon_text" or "transit_icon_text" or "area_icon_text" => LabelChildVisible(key[..^5]),
        "area_icon" or "facility_icon" or "ordinary_icon" or "transit_icon" => true,
        _ => LayerVisible("label"),
    };

    private static string LayerTitle(string layer) => RibbonIcons.LayerTitle(layer);

    private void ClearLayerPanel(StackPanel scope)
    {
        if (scope == SettingsPanel)
        {
            _regionPageRequest++;
            SettingsHeader.Children.Clear(); SettingsHeader.Visibility = Visibility.Collapsed;
            OverviewButton.Visibility = Visibility.Visible;
            _refreshPublicTransitSettings = null; _selectPublicTransitPage = null;
            _refreshMetroSettings = null;
        }
        _layerBindings.RemoveAll(binding => binding.Scope == scope);
        scope.Children.Clear();
    }

    private bool IsCurrent(LayerBinding binding) => !_closing &&
        binding.Generation == _documentGeneration && _layerBindings.Contains(binding);

    private LayerBinding BindLayerControl(Control control, StackPanel scope, Action read, Func<bool>? enabled = null)
    {
        var binding = new LayerBinding { Control = control, Scope = scope,
            Generation = _documentGeneration, ReadSnapshot = read, Enabled = enabled ?? (() => true) };
        _layerBindings.Add(binding);
        RefreshLayerBinding(binding);
        return binding;
    }

    private void RefreshLayerBinding(LayerBinding binding)
    {
        if (!IsCurrent(binding) || _snapshot.ValueKind != JsonValueKind.Object) return;
        binding.Syncing = true;
        try
        {
            binding.Control.IsEnabled = _documentEnabled && _context == "map" && binding.Enabled();
            if (binding.PendingWrites == 0 && !HasFocusedField(binding.Control)) binding.ReadSnapshot();
        }
        catch (Exception error)
        {
            // 错误字段不能污染后续快照，也不能逃逸异步界面事件。
            _layerBindings.Remove(binding);
            binding.Control.IsEnabled = false;
            SetError(error);
        }
        finally { binding.Syncing = false; }
    }

    private void RefreshLayerBindings()
    {
        if (_snapshot.ValueKind != JsonValueKind.Object) return;
        _layerButtons["terrain"].IsEnabled = _documentEnabled && _context == "map" && !TerrainLayerLocked;
        foreach (var binding in _layerBindings.ToArray()) RefreshLayerBinding(binding);
        foreach (var child in LabelChildren)
        {
            if (!_labelChildButtons.TryGetValue(child.Key, out var button)) continue;
            button.IsChecked = LabelChildVisible(child.Key);
            button.IsEnabled = _documentEnabled && _context == "map" && LabelChildEnabled(child.Key);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, child.Title +
                (button.IsChecked == true ? UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_645432A5BF") : UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_96E5815C15")));
        }
        foreach (var (key, button) in _gameNamesButtons)
        {
            button.IsChecked = key == "road.game_names" ? LabelChildVisible(key) : _snapshot.GetProperty("fields").GetProperty(key).GetBoolean();
            button.IsEnabled = _documentEnabled && _context == "map" && LayerVisible("label");
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button,
                button.Label + (button.IsChecked == true ? UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_645432A5BF") : UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_96E5815C15")));
        }
        if (_decorativePoiButton is { } decorative)
        {
            decorative.IsChecked = _snapshot.GetProperty("showDecorativePois").GetBoolean();
            decorative.IsEnabled = _documentEnabled && _context == "map";
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(decorative,
                decorative.Label + (decorative.IsChecked == true ? UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_645432A5BF") : UiLanguage.Text("MainWindow_Layers_RefreshLayerBindings_96E5815C15")));
        }
        ApplyRibbonColors();
    }

    private Task QueueLayerActionAsync(Func<Task> write, Func<bool> current)
    {
        var previous = _layerWriteTail;
        async Task Execute()
        {
            await previous;
            if (!current() || _context != "map") return;
            await RunAsync(async () =>
            {
                try { await write(); }
                finally { if (current()) await RefreshSnapshotAsync(); }
            });
        }
        return _layerWriteTail = Execute();
    }

    private async Task CommitLayerBindingAsync(LayerBinding binding, Func<Task> write)
    {
        if (!IsCurrent(binding) || binding.Syncing || !binding.Control.IsEnabled) return;
        binding.PendingWrites++;
        try { await QueueLayerActionAsync(write, () => !_closing && binding.Generation == _documentGeneration); }
        finally
        {
            binding.PendingWrites--;
            RefreshLayerBindings();
        }
    }

    private sealed record LayerIntent(bool Visible);
    private readonly Dictionary<string, LayerIntent> _layerIntents = new();
    private readonly List<string> _pendingLayerKeys = new();
    private CancellationTokenSource? _layerDelay;
    private int _layerRefreshes;

    private readonly Dictionary<string, LayerIntent> _labelIntents = new();
    private static readonly string[] LabelPoiGroups = ["transit", "facility", "ordinary", "area"];

    private bool LabelChildVisible(string key) => _labelIntents.TryGetValue(key, out var intent) ? intent.Visible
        : _snapshot.GetProperty(key == "road.game_names" ? "fields" : "labelChildren").GetProperty(key).GetBoolean();

    private bool CanUpdateLabelVisibility => !_cityArtwork && !_compatibilityPreview && _viewerReady;

    private void SendLabelVisibility()
    {
        if (!CanUpdateLabelVisibility || string.IsNullOrEmpty(_sceneId) || _context != "map") return;
        SendViewer(new { type = "setLabelVisibility", sceneId = _sceneId, revision = _revision,
            road = LabelChildVisible("road_text"), district = LabelChildVisible("district_text"),
            gameNames = LabelChildVisible("road.game_names"),
            icons = LabelPoiGroups.ToDictionary(group => group, group => LabelChildVisible(group + "_icon")),
            names = LabelPoiGroups.ToDictionary(group => group, group => LabelChildVisible(group + "_icon_text")),
        });
    }

    private bool SatelliteVisible => _snapshot.GetProperty("layers").GetProperty("satellite").GetBoolean();
    private bool TerrainLayerLocked => SatelliteVisible || _layerIntents.GetValueOrDefault("satellite")?.Visible == true;

    private bool LayerVisible(string layer) => (layer != "terrain" || !SatelliteVisible) &&
        (_layerIntents.TryGetValue(layer, out var intent) ? intent.Visible
            : _snapshot.GetProperty("layers").GetProperty(layer).GetBoolean());

    private bool CanPaintLayerImmediately(string layer) => !_cityArtwork && !_compatibilityPreview &&
        layer is not ("satellite" or "label" or "poi" or "traffic");

    private async Task QueueLayerVisibilityAsync(string layer, bool visible)
    {
        if (layer == "terrain" && TerrainLayerLocked) { SendPreviewUiState(); return; }
        var generation = _documentGeneration;
        _layerIntents[layer] = new LayerIntent(visible);
        _layerButtons[layer].IsChecked = visible;
        if (CanPaintLayerImmediately(layer) && !string.IsNullOrEmpty(_sceneId))
            SendViewer(LayerVisibilityCommand.Create(layer, visible, _sceneId, _revision));
        RefreshLayerBindings();
        _pendingLayerKeys.Remove(layer);
        _pendingLayerKeys.Add(layer);
        _layerDelay?.Cancel();
        using var delay = new CancellationTokenSource();
        _layerDelay = delay;
        SendPreviewUiState();
        ApplyMapTaskState();
        try
        {
            await Task.Delay(250, delay.Token);
        }
        catch (OperationCanceledException) when (delay.IsCancellationRequested) { return; }
        if (!ReferenceEquals(_layerDelay, delay)) return;
        _layerDelay = null;
        await StartLayerRefreshAsync(generation);
    }

    private async Task StartLayerRefreshAsync(int generation)
    {
        bool Current() => !_closing && generation == _documentGeneration && _context == "map";
        var batch = _pendingLayerKeys.Select(key => (Key: key, Intent: _layerIntents[key])).ToArray();
        _pendingLayerKeys.Clear();
        _layerRefreshes++;
        ApplyMapTaskState();
        try
        {
            await QueueLayerActionAsync(async () =>
            {
                var refresh = false;
                foreach (var (key, intent) in batch)
                {
                    if (key == "terrain" && SatelliteVisible) continue;
                    if (Current() && ReferenceEquals(_layerIntents.GetValueOrDefault(key), intent))
                    {
                        await SetLayerVisibleAsync(key, intent.Visible);
                        // 卫星图层在切换时负责自己的图像更新。
                        refresh = key != "satellite";
                    }
                }
                if (Current() && refresh && (_cityArtwork || _compatibilityPreview))
                    await RefreshLayerPreviewAsync();
            }, Current);
        }
        finally
        {
            _layerRefreshes--;
            foreach (var (key, intent) in batch)
            {
                if (!ReferenceEquals(_layerIntents.GetValueOrDefault(key), intent)) continue;
                _layerIntents.Remove(key);
                if (Current())
                {
                    var visible = LayerVisible(key);
                    _layerButtons[key].IsChecked = visible;
                    if (visible != intent.Visible && CanPaintLayerImmediately(key))
                        SendViewer(LayerVisibilityCommand.Create(key, visible, _sceneId, _revision));
                }
            }
            if (Current()) { SendPreviewUiState(); SendLabelVisibility(); RefreshLayerBindings(); }
            if (!_closing) ApplyMapTaskState();
        }
    }

    private Task RefreshLayerPreviewAsync() => RefreshLivePreviewAsync(layerRefresh: true);

    private async Task FlushLayerWritesAsync()
    {
        do
        {
            if (_layerDelay is not null)
            {
                _layerDelay.Cancel();
                _layerDelay = null;
                await StartLayerRefreshAsync(_documentGeneration);
            }
            else await _layerWriteTail;
        } while (_layerDelay is not null || !_layerWriteTail.IsCompleted);
    }
    private bool FieldEnabled(string key)
    {
        if (!_snapshot.GetProperty("fieldDependencies").TryGetProperty(key, out var parents)) return true;
        return parents.EnumerateArray().All(parent => LayerVisible(parent.GetString()!));
    }

    private async Task SetLayerVisibleAsync(string layer, bool enabled, string? exitTheme = null)
    {
        var generation = _documentGeneration;
        bool Current() => !_closing && generation == _documentGeneration && _context == "map";
        var showSatelliteGuidance = layer == "satellite" && enabled && !_snapshot.GetProperty("layers").GetProperty(layer).GetBoolean();
        if (layer == "satellite")
            BeginMapTask(MapTaskPhase.Loading, UiLanguage.Text("Satellite_Composing"), canCancel: false, waitForScene: false);
        try
        {
            int? maxTextureSize = null;
            if (layer == "satellite" && enabled)
                maxTextureSize = await SatelliteTextureLimitAsync();
            if (!Current()) return;
            var documentEpoch = _snapshot.GetProperty("documentEpoch").GetInt32();
            var result = await _engine.RequestAsync("setLayerVisibility", new
            {
                key = layer, enabled, maxTextureSize, documentEpoch, exitTheme, rememberSatelliteSettings = layer == "satellite" && enabled,
            });
            if (Current() && result.TryGetProperty("needsSatelliteExitChoice", out _))
            {
                var restore = await ConfirmSatelliteRestoreAsync(exitTheme is not null);
                if (!Current()) return;
                result = await _engine.RequestAsync("setLayerVisibility", new { key = layer, enabled, documentEpoch, exitTheme, restoreSatellite = restore });
            }
            if (!Current()) return;
            if (layer == "satellite")
            {
                await RefreshSnapshotAsync();
                if (!Current()) return;
                SendSatelliteLayerVisibility(result.GetProperty("mapLayers"));
                await RefreshLayerPreviewAsync();
            }
            else if (!CanPaintLayerImmediately(layer))
            {
                var layers = result.GetProperty("mapLayers");
                SendViewer(LayerVisibilityCommand.Create(layer, layers.GetProperty(layer).GetBoolean(), _sceneId, _revision));
                if (layer == "label")
                    SendViewer(LayerVisibilityCommand.Create("poi", layers.GetProperty("poi").GetBoolean(), _sceneId, _revision));
            }
        }
        finally
        {
            if (layer == "satellite" && !_closing && generation == _documentGeneration)
            {
                _mapTask.Reset(!string.IsNullOrEmpty(_sceneId));
                SetDocumentEnabled(_snapshot.ValueKind == JsonValueKind.Object &&
                    _snapshot.GetProperty("hasDocument").GetBoolean() && !_engineBusy);
                ApplyMapTaskState();
            }
        }
        if (showSatelliteGuidance && Current()) await ShowSatelliteGuidanceAsync();
    }

    private void AddLayerVisibility(StackPanel panel, StackPanel scope, string layer)
    {
        var toggle = AppearanceControls.Toggle(UiLanguage.Text("MainWindow_Layers_AddLayerVisibility_6A23362BFF"));
        panel.Children.Add(toggle);
        var binding = BindLayerControl(toggle, scope, () => toggle.IsOn = LayerVisible(layer),
            () => layer != "terrain" || !TerrainLayerLocked);
        toggle.Toggled += async (_, _) =>
        {
            var enabled = toggle.IsOn;
            if (IsCurrent(binding) && !binding.Syncing && toggle.IsEnabled) await QueueLayerVisibilityAsync(layer, enabled);
        };
    }

    private void AddRibbonLabelChildren(RibbonGroup group)
    {
        group.ItemsLayout = RibbonGroupItemsLayout.Columns;
        group.RowCount = 3;
        group.CanCollapse = false;
        foreach (var child in LabelChildren)
        {
            var iconKey = child.Key switch
            {
                "area_icon" or "facility_icon" or "ordinary_icon" => "building_icon",
                "area_icon_text" or "facility_icon_text" or "ordinary_icon_text" => "building_icon_text",
                _ => child.Key,
            };
            var button = new RibbonToggleButton { Label = child.Title, Icon = RibbonIcons.Create("label." + iconKey),
                Size = RibbonItemSize.Medium };
            AddRibbonLabelCommand(button, async (_, _) =>
            {
                if (_documentEnabled && LabelChildEnabled(child.Key))
                    await QueueLabelChildAsync(child.Key, !LabelChildVisible(child.Key));
            });
            group.Items.Add(button); _labelChildButtons[child.Key] = button;
            ToolTipService.SetToolTip(button, child.Key switch
            {
                "transit_icon" => UiLanguage.Text("MainWindow_Layers_AddRibbonLabelChildren_621D762E4D"),
                "transit_icon_text" => UiLanguage.Text("MainWindow_Layers_AddRibbonLabelChildren_530FC28542"),
                _ => child.Title + UiLanguage.Text("MainWindow_Layers_AddRibbonLabelChildren_7D658F8419"),
            });
            RegisterRibbonColors(button, button.Icon, "PRIMARY", selected: () => LabelChildVisible(child.Key));
        }
        AddGameNamesButton(group, "road.game_names", UiLanguage.Text("TextIcons_RoadGameNames"));
        AddGameNamesButton(group, "poi.game_names", UiLanguage.Text("TextIcons_BuildingGameNames"));
        AddDecorativePoiButton(group);
        var details = new RibbonButton { Label = UiLanguage.Text("MainWindow_xaml_AddLayerGroup_4358ED3763"),
            Icon = new SymbolIcon(Symbol.Setting), Size = RibbonItemSize.Medium };
        details.Click += async (_, _) => await RunAsync(ShowMapPoiSettingsAsync);
        group.Items.Add(details);
        _mapLayerSettingsButtons.Add(details);
        RegisterRibbonColors(details, details.Icon, "PRIMARY");
        // 按列填充三行，让同类图标与名称在同一行相邻。
        var controls = new FrameworkElement[]
        {
            _layerButtons["label"],
            _labelChildButtons["road_text"], _labelChildButtons["transit_icon"], _labelChildButtons["facility_icon"],
            _labelChildButtons["district_text"], _labelChildButtons["transit_icon_text"], _labelChildButtons["facility_icon_text"],
            _labelChildButtons["ordinary_icon"], _labelChildButtons["area_icon"], _gameNamesButtons["road.game_names"],
            _labelChildButtons["ordinary_icon_text"], _labelChildButtons["area_icon_text"], _gameNamesButtons["poi.game_names"],
            _decorativePoiButton!, details,
        };
        group.Items.Clear();
        foreach (var control in controls)
        {
            var item = (IRibbonItemEditable)control;
            // 总开关保留整列，其余按钮在各压缩级别均保留文字。
            item.SizeDefinition = ReferenceEquals(control, _layerButtons["label"])
                ? "Large, Large, Large" : "Medium, Medium, Medium";
            group.Items.Add(control);
        }
        ToolTipService.SetToolTip(_layerButtons["label"], UiLanguage.Text("MainWindow_Layers_AddRibbonLabelChildren_86AD8E73C0"));
    }

    private void AddDecorativePoiButton(RibbonGroup group)
    {
        var button = new RibbonToggleButton { Label = UiLanguage.Text("Poi_ShowDecorative"),
            Icon = RibbonIcons.Create("label.building_icon"), Size = RibbonItemSize.Medium, IsEnabled = false };
        _decorativePoiButton = button;
        group.Items.Add(button);
        ToolTipService.SetToolTip(button, UiLanguage.Text("Poi_ShowDecorativeHint"));
        AddRibbonLabelCommand(button, async (_, _) =>
        {
            var generation = _documentGeneration;
            await QueueLayerActionAsync(async () =>
            {
                if (!_documentEnabled) return;
                await _engine.RequestAsync("setDecorativePoiVisibility", new
                {
                    enabled = !_snapshot.GetProperty("showDecorativePois").GetBoolean(),
                    documentEpoch = _snapshot.GetProperty("documentEpoch").GetInt32(),
                });
                await RefreshLivePreviewAsync(layerRefresh: true);
            }, () => !_closing && generation == _documentGeneration);
        });
        RegisterRibbonColors(button, button.Icon, "PRIMARY", selected: () =>
            _snapshot.GetProperty("showDecorativePois").GetBoolean());
    }

    private void AddGameNamesButton(RibbonGroup group, string key, string title)
    {
        var button = new RibbonToggleButton { Label = title,
            Icon = new SymbolIcon(Symbol.Rename), Size = RibbonItemSize.Medium };
        _gameNamesButtons[key] = button;
        group.Items.Add(button);
        ToolTipService.SetToolTip(button, title);
        AddRibbonLabelCommand(button, async (_, _) =>
        {
            if (key == "road.game_names")
            {
                if (_documentEnabled) await QueueLabelChildAsync(key, !LabelChildVisible(key));
                return;
            }
            var generation = _documentGeneration;
            await QueueLayerActionAsync(async () =>
            {
                await UpdateFieldAsync(key,
                    !_snapshot.GetProperty("fields").GetProperty(key).GetBoolean());
            }, () => !_closing && generation == _documentGeneration);
        });
        RegisterRibbonColors(button, button.Icon, "PRIMARY", selected: () =>
            key == "road.game_names" ? LabelChildVisible(key) : _snapshot.GetProperty("fields").GetProperty(key).GetBoolean());
    }

    private async Task QueueLabelChildAsync(string key, bool enabled)
    {
        var generation = _documentGeneration;
        bool Current() => !_closing && generation == _documentGeneration && _context == "map";
        var intent = _labelIntents[key] = new LayerIntent(enabled);
        RefreshLayerBindings();
        SendLabelVisibility();
        try
        {
            await QueueLayerActionAsync(async () =>
            {
                if (key == "road.game_names")
                    await _engine.RequestAsync("setField", new { key, value = enabled });
                else
                    await _engine.RequestAsync("setLabelChild", new { key, enabled,
                        documentEpoch = _snapshot.GetProperty("documentEpoch").GetInt32() });
                if (Current() && !CanUpdateLabelVisibility) await RefreshLivePreviewAsync(layerRefresh: true);
            }, Current);
        }
        finally
        {
            if (ReferenceEquals(_labelIntents.GetValueOrDefault(key), intent)) _labelIntents.Remove(key);
            if (Current()) { SendLabelVisibility(); RefreshLayerBindings(); }
        }
    }

    private void AddLabelChild(StackPanel panel, StackPanel scope, string key)
    {
        var child = LabelChildren.Single(child => child.Key == key);
        var toggle = AppearanceControls.Toggle(child.Title);
        panel.Children.Add(toggle);
        var binding = BindLayerControl(toggle, scope,
            () => toggle.IsOn = LabelChildVisible(key),
            () => LabelChildEnabled(key));
        toggle.Toggled += async (_, _) =>
        {
            if (IsCurrent(binding) && !binding.Syncing && toggle.IsEnabled)
                await QueueLabelChildAsync(key, toggle.IsOn);
        };
    }

    private static StackPanel LayerSection(StackPanel panel, string title, bool expanded = true)
    {
        var body = new StackPanel { Spacing = 10, HorizontalAlignment = HorizontalAlignment.Stretch };
        panel.Children.Add(WorkspaceSection.Create(title, body, expanded));
        return body;
    }

    private void ShowLayerOptions(string layer)
    {
        var panel = SettingsPanel;
        ClearLayerPanel(panel);
        panel.Children.Add(new TextBlock { Text = LayerTitle(layer), FontSize = 18,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        AddLayerVisibility(panel, panel, layer);
        if (layer == "road")
        {
            var options = LayerSection(panel, UiLanguage.Text("MainWindow_Layers_ShowLayerSettings_0155C1B620"));
            AddLabelChild(options, panel, "road_text");
            AddViewPreference(options, "road.accurate_intersections", layer);
        }
        else if (layer == "watermark") AddViewPreference(panel, "watermark.text", layer);
        if (layer is "building" or "road" or "railway")
        {
            var prefix = layer switch { "building" => "buildings.", "road" => "roads.", _ => "railway." };
            foreach (var group in _snapshot.GetProperty("styleCategories").EnumerateObject().Where(g => g.Name.StartsWith(prefix)))
            {
                var button = new Button { Content = group.Value.GetProperty("label").GetString(),
                    HorizontalAlignment = HorizontalAlignment.Stretch, HorizontalContentAlignment = HorizontalAlignment.Left };
                button.Click += (_, _) => SelectInspectorCategory(group.Name);
                panel.Children.Add(button);
            }
        }
    }

    private void AddViewPreference(StackPanel parent, string key, string layer)
    {
        var field = _snapshot.GetProperty("fieldSchema").GetProperty(key);
        JsonElement Value() => _snapshot.GetProperty("fields").GetProperty(key);
        LayerBinding? binding = null;
        var row = new ThemeFieldRow(field, Value(), key, field.GetProperty("label").GetString()!,
            () => binding is not null && IsCurrent(binding) && !binding.Syncing,
            value => CommitLayerBindingAsync(binding!, async () =>
            {
                await _engine.RequestAsync("setField", new { key, value });
                await RefreshLivePreviewAsync(backgroundRoadUpdate: layer == "road");
            }));
        parent.Children.Add(row);
        binding = BindLayerControl(row, SettingsPanel, () => row.Read(Value()), () => LayerVisible(layer));
    }

    private void ShowLayerStylePage(string layer)
        => SelectInspectorCategory(layer switch { "road" => "roads", "building" => "buildings", "label" => "labels",
            "poi" => "poi_icons", "metro" => "transports", _ => layer });

}
