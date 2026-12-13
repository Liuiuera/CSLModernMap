// 管理交通功能区的控件与命令。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;
using RibbonSpace.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private readonly List<(bool Metro, ContextRibbonToggle Toggle)> _contextToggles = new();
    private readonly List<(bool Metro, CheckBox Toggle, Func<bool> Read)> _contextPanelToggles = new();
    private bool _syncingContextPanel;
    private readonly List<(bool Metro, TextBlock Text)> _lineSummaryControls = new();
    private Task _contextWriteTail = Task.CompletedTask;
    private sealed record ContextEdit(string key, object? value, string? child);
    private readonly List<ContextEdit> _pendingContextWrites = new();
    private CancellationTokenSource? _contextWriteDelay;
    private bool ContextWritesPending => _pendingContextWrites.Count != 0;

    private JsonElement ContextOptions(bool metro)
    {
        var options = _snapshot.GetProperty(metro ? "metroOptions" : _context == "map" ? "mapTransitOptions" : "transitOptions");
        if (!ContextWritesPending || metro != (_context == "metro")) return options;
        var result = JsonNode.Parse(options.GetRawText())!.AsObject();
        foreach (var edit in _pendingContextWrites)
        {
            if (edit.key == "reset") continue;
            if (edit.child is null) result[edit.key] = JsonSerializer.SerializeToNode(edit.value);
            else result[edit.key]![edit.child] = JsonSerializer.SerializeToNode(edit.value);
        }
        return JsonSerializer.SerializeToElement(result);
    }

    private bool ReadContextToggle(bool metro, string key, string? child = null) =>
        child is null ? ContextOptions(metro).GetProperty(key).GetBoolean()
            : ContextOptions(metro).GetProperty(key).GetProperty(child).GetBoolean();

    private readonly List<(string Context, ContextRibbonToggle Toggle)> _lineLabelToggles = new();

    private void AddLineLabelToggle(RibbonGroup group, string context)
    {
        var map = context == "map";
        bool Read() => _snapshot.ValueKind == JsonValueKind.Object &&
            (context == _context ? ContextOptions(false) : _snapshot.GetProperty(map ? "mapTransitOptions" : "transitOptions"))
                .GetProperty("line_label_enabled").GetBoolean();
        var label = UiLanguage.Text("MainWindow_PublicTransitSettings_ShowPublicTransitSettings_2035432E8A");
        var toggle = new ContextRibbonToggle(label, RibbonIcons.Create("label.transit_icon"), Read,
            value => QueueContextWriteAsync("line_label_enabled", value), SetError);
        AutomationProperties.SetAutomationId(toggle.Button, context + ".line_labels");
        group.Items.Add(toggle.Button);
        _lineLabelToggles.Add((context, toggle));
        RegisterRibbonColors(toggle.Button, toggle.Button.Icon, "PRIMARY", selected: Read);
    }

    private Task BuildTransitRibbonAsync()
    {
        var tab = _transitTab!;
        var groups = new Dictionary<string, RibbonGroup>();
        RibbonGroup GetGroup(string title)
        {
            if (!groups.TryGetValue(title, out var group)) groups[title] = group = Group(tab, title);
            return group;
        }
        void Add(string group, string title, string key)
        {
            bool Read() => ReadContextToggle(false, key);
            var binding = new ContextRibbonToggle(title, RibbonIcons.Context(title), Read,
                value => QueueContextWriteAsync(key, value), SetError);
            GetGroup(group).Items.Add(binding.Button);
            _contextToggles.Add((false, binding));
            RegisterRibbonColors(binding.Button, binding.Button.Icon, "PRIMARY", selected: Read);
        }
        Add(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_1AB216CC0D"), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_7EE5D33BF1"), "stations");
        AddButton(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_1AB216CC0D")), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_CF2382056B"), ShowTransitStationSettingsAsync, "view.transit.station_settings");
        Add(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_1AB216CC0D"), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_ED178EDA0E"), "merge_enabled");
        AddButton(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_1AB216CC0D")), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_26A0369483"), ShowTransitLinesAsync, "view.transit.lines");
        AddButton(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_C8FFBDF157")), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_8FB38E6289"), ShowTransitLineSettingsAsync, "view.transit.line_color");
        GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_C8FFBDF157")).IsGroupVisible = false;
        AddButton(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_ED31FBB483")), UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_6EDFD8773A"), CompilePreviewAsync, "map.refresh_preview");
        AddLineLabelToggle(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_1AB216CC0D")), "transit");
        AddButton(GetGroup(UiLanguage.Text("MainWindow_TransitRibbon_BuildTransitRibbonAsync_ED31FBB483")),
            UiLanguage.Text("Artwork_Enter"), CreateCityArtworkAsync, "map.edit_city", true);
        MoveContextRibbonActionsLast(false);
        RefreshContextRibbon();
        UpdateCommandStates();
        ApplyRibbonColors();
        return Task.CompletedTask;
    }

    private void MoveContextRibbonActionsLast(bool metro)
    {
        var tab = metro ? _metroTab! : _transitTab!;
        var output = metro ? _metroOutputGroup! : _transitOutputGroup!;
        var close = metro ? _metroCloseGroup! : _transitCloseGroup!;
        tab.Groups.Remove(output); tab.Groups.Remove(close);
        tab.Groups.Add(output); tab.Groups.Add(close);
    }

    private void RefreshContextRibbon()
    {
        if (_snapshot.ValueKind != JsonValueKind.Object) return;
        foreach (var (context, toggle) in _lineLabelToggles)
            toggle.Refresh(!_closing && _documentEnabled && (!_cityArtwork || IsTransitDraft) && context == _context);
        foreach (var (metro, toggle) in _contextToggles)
            toggle.Refresh(!_closing && _documentEnabled && _context == (metro ? "metro" : "transit"));
        _syncingContextPanel = true;
        try
        {
            foreach (var (metro, toggle, read) in _contextPanelToggles)
            {
                toggle.IsEnabled = !_closing && _documentEnabled && (_context == "metro") == metro;
                toggle.IsChecked = read();
            }
        }
        finally { _syncingContextPanel = false; }
        foreach (var (metro, label) in _lineSummaryControls) label.Text = LineSelectionText(metro);
        _refreshPublicTransitSettings?.Invoke();
        _refreshMetroSettings?.Invoke();
    }

    private string LineSelectionText(bool metro)
    {
        var summary = _snapshot.GetProperty("lineSelection").GetProperty(metro ? "metro" : _context == "map" ? "map" : "transit");
        var labels = TransitTypeLabels();
        var types = string.Join("、", summary.GetProperty("types").EnumerateArray().Select(item => labels.GetValueOrDefault(item.GetString()!, item.GetString()!)));
        return string.Format(UiLanguage.Text("MainWindow_TransitRibbon_LineSelectionText_07BC73C987"), summary.GetProperty("selected").GetInt32(),
            summary.GetProperty("total").GetInt32(), types.Length > 0 ? types : UiLanguage.Text("MainWindow_TransitRibbon_LineSelectionText_8609728302"));
    }

    private void AddLineSelectionSummary(StackPanel panel, bool metro)
    {
        var label = new TextBlock { Text = LineSelectionText(metro), TextWrapping = TextWrapping.Wrap };
        panel.Children.Add(label); _lineSummaryControls.Add((metro, label));
    }

    private Task SetTransitTypeAsync(string type, bool enabled)
    {
        var types = ContextOptions(_context == "metro").GetProperty("types").EnumerateArray()
            .Select(item => item.GetString()!).ToHashSet();
        if (enabled) types.Add(type); else types.Remove(type);
        return QueueContextWriteAsync("types", types.ToArray());
    }

    private async Task QueueContextWriteAsync(string key, object? value, string? child = null, bool immediate = false)
    {
        if (_closing || !_documentEnabled) return;
        _pendingContextWrites.RemoveAll(edit => edit.key == key && edit.child == child);
        _pendingContextWrites.Add(new(key, value, child));
        if (_context == "map" && key is "types" or "line_ids" && !_cityArtwork && !_compatibilityPreview)
            SendViewer(new { type = "setContextMode", mode = "map", options = ContextOptions(false), sceneId = _sceneId, revision = _revision });

        _contextWriteDelay?.Cancel();
        if (immediate)
        {
            _contextWriteDelay = null;
            await RunAsync(StartContextBatch);
            return;
        }
        using var delay = _contextWriteDelay = new CancellationTokenSource();
        try { await Task.Delay(300, delay.Token); }
        catch (OperationCanceledException) when (delay.IsCancellationRequested) { return; }
        _contextWriteDelay = null;
        await RunAsync(StartContextBatch);
    }

    private Task StartContextBatch()
    {
        var previous = _contextWriteTail;
        async Task Write()
        {
            // 防抖只取消等待时间；已经提交的写入按顺序完成。
            await previous.ConfigureAwait(ConfigureAwaitOptions.ContinueOnCapturedContext | ConfigureAwaitOptions.SuppressThrowing);
            var edits = _pendingContextWrites.ToArray();
            if (edits.Length == 0 || _closing) return;
            var generation = _documentGeneration;
            var context = _context;
            var draft = IsTransitDraft;
            bool Current() => !_closing && generation == _documentGeneration && context == _context;
            JsonElement snapshot;
            Exception? writeError = null;
            try
            {
                snapshot = await _engine.RequestAsync("setTransitSettings", new {
                    context, draft, documentEpoch = _engineDocumentEpoch, edits
                });
            }
            catch (Exception error) when (error is not OperationCanceledException)
            {
                writeError = error;
                // A failed response may follow a partial write. Read back what actually took effect.
                snapshot = await _engine.RequestAsync("getSnapshot");
            }
            finally
            {
                // Only retire this batch. A newer edit to the same field must remain queued.
                _pendingContextWrites.RemoveAll(edit => edits.Any(sent => ReferenceEquals(sent, edit)));
            }
            if (!Current()) return;
            await ApplySnapshotAsync(snapshot);
            if (!Current()) return;
            if (!_leavingContextWrites)
            {
                if (context == "metro") MarkMetroGenerationChanged();
                else if (draft) await RefreshCityArtworkAsync(debounce: false);
                else await RefreshLivePreviewAsync();
                if (Current() && context != "metro") ApplyContext();
            }
            if (!Current()) return;
            if (writeError is not null)
            {
                StartupTrace.Write("Transit settings recovered: " + writeError);
                ShowNotice(UiLanguage.Text("TransitSettings_WriteRecovered"));
            }
            else if (snapshot.TryGetProperty("contextWriteWarnings", out var warnings) && warnings.GetArrayLength() > 0)
            {
                StartupTrace.Write("Transit settings restored: " + warnings.GetRawText());
                ShowNotice(string.Format(UiLanguage.Text("TransitSettings_InvalidRestored"),
                    string.Join(", ", warnings.EnumerateArray().Select(item => item.GetProperty("label").GetString()).Distinct())));
            }
        }
        return _contextWriteTail = Write();
    }

    private bool _leavingContextWrites;
    private async Task FlushContextWritesAsync(bool leaving = false)
    {
        if (leaving) _leavingContextWrites = true;
        try
        {
            await FlushLayerWritesAsync();
            do
            {
                if (_contextWriteDelay is not null)
                {
                    _contextWriteDelay.Cancel();
                    _contextWriteDelay = null;
                    _ = StartContextBatch();
                }
                else if (ContextWritesPending && _contextWriteTail.IsCompletedSuccessfully)
                    _ = StartContextBatch();
                var write = _contextWriteTail;
                try { await write; }
                catch
                {
                    if (write == _contextWriteTail) _contextWriteTail = Task.CompletedTask;
                    throw;
                }
            } while (ContextWritesPending || !_contextWriteTail.IsCompleted);
        }
        finally { if (leaving) _leavingContextWrites = false; }
    }

    private async Task ShowContextParametersAsync(bool metro, bool refresh = true)
    {
        var generation = _documentGeneration;
        var context = _context;
        bool Current() => !_closing && generation == _documentGeneration && context == _context && CurrentDocumentAvailable;
        if (refresh) await RefreshSnapshotAsync();
        if (!Current()) return;
        var schema = await _engine.RequestAsync("getTransitSchema", new { metro, map = context == "map" });
        if (!Current()) return;
        ClearLayerPanel(SettingsPanel);
        _contextPanelToggles.Clear();
        _lineSummaryControls.Clear();
        if (metro)
        {
            ShowMetroSettings(schema);
            return;
        }
        ShowPublicTransitSettings(schema);
    }

    private async Task ShowTransitLineSettingsAsync()
    {
        _publicTransitSettingsPage = "lines";
        await ShowTransitSettingsAsync();
        _selectPublicTransitPage?.Invoke("lines");
    }

    private void AddTransitTypes(StackPanel section, bool metro, Func<bool> current)
    {
        var types = _snapshot.GetProperty("transitTypes").EnumerateArray().ToArray();
        for (var i = 0; i < types.Length; i += 2)
        {
            var row = new Grid();
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            for (var column = 0; column < 2 && i + column < types.Length; column++)
            {
                var key = types[i + column].GetProperty("key").GetString()!;
                bool Read() => ContextOptions(metro).GetProperty("types").EnumerateArray().Any(type => type.GetString() == key);
                var title = types[i + column].GetProperty("label").GetString()!;
                var content = new Grid { ColumnSpacing = 6 };
                content.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                content.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                var icon = RibbonIcons.Named(key switch
                {
                    "Bus" or "Trolleybus" => "bus",
                    "Metro" or "Train" or "Monorail" or "Tram" => "train",
                    "CableCar" => "aerial-lift", "Ship" or "Ferry" => "ship",
                    "Airplane" => "plane", "Helicopter" => "helicopter", "Blimp" => "zeppelin",
                    _ => throw new InvalidDataException("Unknown transit type: " + key),
                });
                icon.Width = icon.Height = 16;
                if (icon is FontIcon fontIcon) fontIcon.FontSize = 16;
                content.Children.Add(icon);
                var label = new TextBlock { Text = title, TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
                Grid.SetColumn(label, 1); content.Children.Add(label);
                var box = new CheckBox { Content = content, IsChecked = Read(), MinWidth = 0,
                    HorizontalContentAlignment = HorizontalAlignment.Stretch, HorizontalAlignment = HorizontalAlignment.Stretch };
                AutomationProperties.SetName(box, title);
                AutomationProperties.SetAutomationId(box, (metro ? "metro" : "transit") + "-type-" + key);
                _contextPanelToggles.Add((metro, box, Read));
                box.Checked += Changed;
                box.Unchecked += Changed;
                async void Changed(object sender, RoutedEventArgs args)
                {
                    if (_syncingContextPanel || !current()) return;
                    var enabled = box.IsChecked == true;
                    await SetTransitTypeAsync(key, enabled);
                }
                Grid.SetColumn(box, column);
                row.Children.Add(box);
            }
            section.Children.Add(row);
        }
    }
}
