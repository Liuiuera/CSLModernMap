// 导出范围、格式与画布参数。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

internal sealed partial class ExportWindow
{
    private readonly MapRangePreview _rangeCanvas = new(104) { Visibility = Visibility.Collapsed };
    private readonly MapRangeControls _rangeControls = new() { Spacing = 4 };
    private GrowthPlaybackFields? _gifPlayback;
    private string? _latestResultPath, _latestResultFormat;
    private bool _closed;

    private void ConfigureFormats(JsonElement profile, string? requested)
    {
        string[] formats = _draftState.HasValue ? ["PNG"] : _exportRmp is not null ? ["PNG", "SVG"]
            : _context == "metro" ? ["RMG"] : profile.GetProperty("formats").Deserialize<string[]>()!;
        var saved = profile.TryGetProperty("output", out var output) && output.TryGetProperty("format", out var current)
            ? current.GetString() : null;
        foreach (var format in formats)
        {
            var content = new StackPanel { Spacing = 2, Children = { ExportDesign.Text(format, true) } };
            var name = UiLanguage.Text("ExportWindow_Preview_BuildFormatChoices_7A1260E05E") + " · " + format;
            if (FormatDescription(format) is { } description)
            {
                content.Children.Add(ExportDesign.Description(description));
                name += " · " + description;
            }
            var option = new RadioButton { Tag = format, MinWidth = 0, Content = content };
            AutomationProperties.SetName(option, name);
            _format.Items.Add(option);
        }
        _format.Visibility = Visible(formats.Length > 1);
        var initial = Math.Max(0, Array.IndexOf(formats, formats.Contains(requested) ? requested : saved));
        SelectedFormat = formats[initial];
        _format.SelectedIndex = initial;
        _format.SelectionChanged += (_, _) =>
        {
            // RadioButtons 切换时可能先取消旧选项，再选中新项。
            if (_format.SelectedItem is not RadioButton { Tag: string next } || next == SelectedFormat) return;
            SelectedFormat = next;
            UpdateFormat();
        };
    }

    private string? FormatDescription(string format) => format switch
    {
        "SVG" => UiLanguage.Text("ExportWindow_RmpSvgDescription"),
        "PNG" when _growthStage is { } stage => $"{stage}%",
        "GIF" => UiLanguage.Text("Growth_GifDescription"),
        "PNG" => UiLanguage.Text("ExportWindow_Preview_FormatDescription_9962B1348A"),
        "HTML" => UiLanguage.Text("ExportWindow_Preview_FormatDescription_95E163193C"),
        "RMG" => UiLanguage.Text("ExportWindow_Preview_FormatDescription_C04E46FB03"),
        _ => null,
    };

    private void ConfigureRange()
    {
        _rangePanel.Children.Add(_rangeControls);
        _map.Content = _rangeCanvas;
        AutomationProperties.SetName(_map, UiLanguage.Text("ExportWindow_Preview_BuildStatePane_6FB4C5C8E4"));
        _rangeControls.Entry.Visibility = Visible(_initialRegion.HasValue);
        (_initialRegion.HasValue ? _rangeControls.Entry : _rangeControls.Full).IsChecked = true;
        _rangeControls.Choose.Visibility = Visibility.Collapsed;
        _rangeControls.Full.Checked += (_, _) => SelectRegion(null);
        _rangeControls.Entry.Checked += (_, _) => SelectRegion(_initialRegion);
        _rangeControls.Custom.Checked += async (_, _) => await ChooseRangeAsync();
        _rangeControls.Choose.Click += async (_, _) => await ChooseRangeAsync();
        Loaded += async (_, _) => await LoadRangeOverviewAsync();
    }

    private void SelectRegion(JsonElement? region)
    {
        _region = region;
        var choice = !_region.HasValue ? _rangeControls.Full
            : _region.Equals(_initialRegion) ? _rangeControls.Entry : _rangeControls.Custom;
        choice.IsChecked = true;
        _rangeControls.Choose.Visibility = Visible(choice == _rangeControls.Custom);
        UpdateDimensions();
        UpdateContextCopy();
    }

    private double[] EffectiveBounds() => _region?.GetProperty("bounds").Deserialize<double[]>() ?? _cityBounds!;

    // 导出窗口独占当前文档，概览和选择器共用本次生成的定位图。
    private Task<JsonElement>? _rangeProfile;
    private Task<JsonElement> RangeProfileAsync()
    {
        if (_rangeProfile is null || _rangeProfile.IsFaulted || _rangeProfile.IsCanceled)
            _rangeProfile = _engine.RequestAsync("getRangeProfile");
        return _rangeProfile;
    }

    private async Task ChooseRangeAsync()
    {
        if (_busy || _choosing) return;
        _choosing = true;
        RefreshControlStates();
        try
        {
            var range = await RangeProfileAsync();
            if (_closed || _engineFailed || !range.GetProperty("available").GetBoolean()) return;
            var window = new MapRangeWindow(_engine, range, EffectiveBounds(), owner: _window);
            if (await window.ShowAsync() && window.AppliedRegion is { } region) _region = region;
        }
        catch (Exception error) { ShowFailure(error); }
        finally
        {
            SelectRegion(_region);
            _choosing = false;
            RefreshControlStates();
        }
    }

    private async Task LoadRangeOverviewAsync()
    {
        try
        {
            var range = await RangeProfileAsync();
            if (_closed || !range.GetProperty("available").GetBoolean()) return;
            await _rangeCanvas.LoadAsync(range, () => !_closed && !_engineFailed, () => _rangeCanvas.Visibility = Visibility.Visible);
        }
        catch (Exception error) { if (!_closed) ShowFailure(error); }
    }

    private bool ValidSize => double.IsFinite(_size.Value) && _size.Value == Math.Truncate(_size.Value)
        && _size.Value >= _size.Minimum && _size.Value <= _size.Maximum;

    private void ConfigureSizes(GrowthPlayback playback)
    {
        _size.Header = UiLanguage.Text("ExportWindow__size_0FE38504DD");
        _sizeHelp.Text = UiLanguage.Text("ExportWindow_Preview__sizeHelp_A073C771CC");
        _sizePreset.Header = _gifSizePreset.Header = UiLanguage.Text("ExportWindow_Preview__sizePreset_C08C3589C7");
        foreach (var n in new[] { 2048, 4096, 8192 })
            _sizePreset.Items.Add(new ComboBoxItem { Content = $"{n:N0} px", Tag = n });
        _sizePreset.Items.Add(new ComboBoxItem { Content = UiLanguage.Text("ExportWindow_Preview_BuildSizePresets_4EAFA9E925"), Tag = -1 });
        SelectSizePreset();
        _sizePreset.SelectionChanged += async (_, _) =>
        {
            if (_applyingOptions || _sizePreset.SelectedItem is not ComboBoxItem { Tag: int n }) return;
            if (n < 0)
            {
                _size.Visibility = Visibility.Visible;
                _size.DispatcherQueue.TryEnqueue(() => _size.Focus(FocusState.Programmatic));
                return;
            }
            _size.Visibility = Visibility.Collapsed;
            _size.Value = _savedSize = n;
            await CommitOutputOptionAsync("size", n);
        };
        _size.ValueChanged += (_, _) => UpdateDimensions();
        _size.LostFocus += async (_, _) =>
        {
            if (_size.Value == _savedSize) return;
            if (!ValidSize)
            {
                SetFeedback(UiLanguage.Text("ExportWindow_View_9E411D9C27"), InfoBarSeverity.Error);
                _size.Value = _savedSize;
                return;
            }
            _savedSize = _size.Value;
            await CommitOutputOptionAsync("size", (int)_savedSize);
        };
        if (!_formatCapabilities.TryGetProperty("GIF", out var gif)) return;
        var presets = gif.GetProperty("sizePresets").Deserialize<int[]>()!;
        foreach (var size in presets) _gifSizePreset.Items.Add(new ComboBoxItem { Content = $"{size:N0} px", Tag = size });
        _gifSizePreset.SelectedIndex = Array.IndexOf(presets, gif.GetProperty("defaultSize").GetInt32());
        _gifSizePreset.SelectionChanged += (_, _) => UpdateDimensions();
        _gifPlayback = new GrowthPlaybackFields(playback);
        _gifPlayback.Changed += RefreshExportStart;
        _gifPlayback.Children.Add(ExportDesign.Description(UiLanguage.Text("Growth_Limits")));
        _image.Children.Add(_gifPlayback);
    }

    private void SelectSizePreset()
    {
        var items = _sizePreset.Items.Cast<ComboBoxItem>();
        _sizePreset.SelectedItem = items.FirstOrDefault(item => (int)item.Tag == _size.Value) ?? items.Last();
    }

    private void UpdateDimensions()
    {
        if (_context == "metro") return;
        _size.Visibility = Visible(!IsGrowthGif && _sizePreset.SelectedItem is ComboBoxItem { Tag: -1 });
        var pixels = OutputSize;
        (int Width, int Height) dimensions = (0, 0);
        if (_draftState is { } state)
        {
            var config = state.GetProperty("config");
            var edge = config.GetProperty("longEdge").GetInt32();
            var scale = (double)pixels / edge;
            dimensions = ((int)Math.Round(config.GetProperty("width").GetInt32() * scale),
                          (int)Math.Round(config.GetProperty("height").GetInt32() * scale));
            _sizeHelp.Text = $"{UiLanguage.Text("CityEditor_ExportScale")} {edge} → {pixels} px";
        }
        else
        {
            var bounds = EffectiveBounds();
            var rotation = (int)_rotation.SelectedItem;
            var (width, height) = CanvasDimensions.Spans(bounds, rotation);
            if (Math.Max(width, height) > 0 && pixels > 0)
                dimensions = CanvasDimensions.Calculate(bounds, pixels, rotation);
            var source = _region?.GetProperty("source").GetString() ?? _rangeSource;
            var rangeName = source switch
            {
                "selection" => UiLanguage.Text("ExportWindow_UpdateDimensions_149E2A7ED9"),
                "random_spot" => UiLanguage.Text("ExportWindow_UpdateDimensions_B4AD227A3F"),
                "custom" => UiLanguage.Text("ExportWindow_UpdateDimensions_AEFAC3869B"),
                _ => UiLanguage.Text("ExportWindow_UpdateDimensions_653AEA4D67"),
            };
            _rangeControls.Summary.Text = UiLanguage.Format("ExportWindow_UpdateDimensions_49C485EFFB", rangeName, height / 1000, width / 1000);
            _rangeCanvas.Select(bounds);
        }
        _dimensions.Text = dimensions.Width > 0 && dimensions.Height > 0
            ? UiLanguage.Format("ExportWindow_UpdateDimensions_DAC5591541", dimensions.Width, dimensions.Height)
            : UiLanguage.Text("ExportWindow_UpdateDimensions_5C5EC61CE8");
    }

    private async Task SavePoiPolicyAsync()
    {
        _window.CommitFocusedInput();
        if (_places?.Changes() is not { Count: > 0 } changes) return;
        if (_draftState is { } draft)
        {
            var state = await _setDraftPolicy!(draft.GetProperty("revision").GetInt32(), changes);
            _draftState = state;
            _places.Load(state.GetProperty("config").GetProperty("poiProfile"));
            UpdateDimensions();
        }
        else
        {
            var result = await _engine.RequestAsync("setPoiPolicy", new { side = "png",
                view = _context == "transit" ? "transit" : "normal", changes, documentEpoch = _documentEpoch });
            _places.Load(result.GetProperty("profile"));
        }
    }

    private void InitializeResults()
    {
        _gameRunningNotice.Message = UiLanguage.Text("ExportWindow_GameRunningNotice");
        _copyResult.Content = UiLanguage.Text("ExportWindow__copyResult_189B772103");
        _openResultFolder.Content = UiLanguage.Text("ExportWindow__openResultFolder_4A45AD491A");
        _viewResult.Click += async (_, _) => await ViewResultAsync();
        _copyResult.Click += async (_, _) => await CopyResultAsync();
        _openResultFolder.Click += async (_, _) => await OpenResultFolderAsync();
        _window.Activated += (_, args) =>
        {
            if (args.WindowActivationState != WindowActivationState.Deactivated) UpdateGameRunningNotice();
        };
        _feedback.RegisterPropertyChangedCallback(InfoBar.IsOpenProperty, (_, _) =>
            _feedback.Visibility = _feedback.IsOpen ? Visibility.Visible : Visibility.Collapsed);
        _window.Closed += (_, _) => _closed = true;
        var retry = new Button { Content = UiLanguage.Text("ExportWindow_Preview_InitializeResults_0A07FEF6ED"), Visibility = Visibility.Collapsed };
        retry.Click += async (_, _) => await StartExportAsync(null);
        _feedback.ActionButton = retry;
        UpdateGameRunningNotice();
    }

    private void SetFeedback(string? message, InfoBarSeverity severity = InfoBarSeverity.Informational, TaskError? failure = null)
    {
        _feedback.Message = message ?? "";
        _feedback.Severity = severity;
        _feedback.ActionButton.Visibility = severity == InfoBarSeverity.Error ? Visibility.Visible : Visibility.Collapsed;
        _feedback.Content = failure is null ? null : ErrorFeedback.Actions(failure, _window.Root);
        _feedback.IsOpen = !string.IsNullOrEmpty(message);
        if (failure is not null) StartupTrace.Write(failure.Details);
    }

    private void UpdateGameRunningNotice()
    {
        var running = GameProcess.IsRunning();
        _gameRunningNotice.IsOpen = running;
        _gameRunningNotice.Visibility = running ? Visibility.Visible : Visibility.Collapsed;
    }
}
