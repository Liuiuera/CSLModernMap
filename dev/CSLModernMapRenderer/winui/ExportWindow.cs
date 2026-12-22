// 管理地图导出窗口的选项和执行流程。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;
using Windows.ApplicationModel.DataTransfer;
using Windows.Storage;
using Windows.Storage.Streams;

namespace CSLModernMapWinUI;

internal sealed partial class ExportWindow : UserControl
{
    private readonly EditorWindow _window;
    private readonly EngineClient _engine;
    private readonly Func<Task>? _rotationChanged;
    private readonly JsonElement _formatCapabilities;
    private readonly string _context;
    private readonly string _cityName;
    private readonly int? _growthStage;
    private string _outputDirectory;
    private readonly JsonElement? _initialRegion;
    private JsonElement? _region;
    private readonly double[]? _cityBounds;
    private readonly string? _rangeSource;
    private readonly ElementScaleInput? _elementScale;
    private readonly PoiProfileEditorPanel? _places;
    private bool _savingSettings, _applyingOptions;
    private bool _busy, _choosing, _engineFailed;
    private string? _requestId;
    private string? _activeFormat, _activeTarget;
    private readonly int _documentEpoch;
    private double _savedSize;
    private Task _outputSaveTail = Task.CompletedTask;
    private JsonElement? _draftState;
    private readonly Func<int, JsonObject, Task<JsonElement>>? _setDraftPolicy;
    internal bool GoToDraft { get; private set; }
    internal bool IsDraftExportBusy => _draftState.HasValue && _busy;
    internal event Action? BusyChanged;
    internal bool IsBusy => _busy;
    internal Window OwnerWindow => _window;

    public ExportWindow(EngineClient engine, JsonElement profile, object? region, string? format,
        Window? owner = null,
        Func<string, string, RmpExportOptions, Task>? exportRmp = null, Func<Task>? rotationChanged = null,
        JsonElement? draftState = null, Func<int, JsonObject, Task<JsonElement>>? setDraftPolicy = null, int? growthStage = null,
        GrowthPlayback? growthPlayback = null)
    {
        InitializeComponent();
        _growthStage = growthStage;
        var windowTitle = UiLanguage.Text("ExportWindow_View_456F962F93");
        if (growthStage.HasValue) windowTitle += $" · {UiLanguage.Text("Growth_Title")}";
        _context = profile.GetProperty("context").GetString()!;
        var metro = _context == "metro";
        _window = new(windowTitle, "file-export", metro ? 660 : 940,
            metro ? (exportRmp is null ? 300 : 500) : draftState.HasValue ? 560 : 760,
            translucent: true, owner: owner, modal: owner is not null) { InputCommitTarget = _start };
        _window.Root.RowSpacing = 0;
        _window.SetBody(this);
        _engine = engine;
        _exportRmp = exportRmp;
        _draftState = draftState;
        _setDraftPolicy = setDraftPolicy;
        _rotationChanged = rotationChanged;
        _formatCapabilities = profile.GetProperty("formatCapabilities");
        _cityName = profile.GetProperty("cityName").GetString() ?? throw new JsonException("Export profile requires cityName.");
        _outputDirectory = profile.GetProperty("outputDir").GetString()!;
        _documentEpoch = (draftState ?? profile).GetProperty("documentEpoch").GetInt32();
        _initialRegion = _region = region is null ? null : JsonSerializer.SerializeToElement(region);
        ConfigureFormats(profile, format);

        _imageTitle.Text = UiLanguage.Text("ExportWindow_View_349F3DEF65");
        _rangeTitle.Text = UiLanguage.Text("ExportWindow_View_000E18C870");
        _resetOutputButton.Content = UiLanguage.Text("ExportWindow_View_54B91E5C45");
        _resetOutputButton.Click += async (_, _) => await ApplySettingsAsync(ResetOutputProfileAsync);
        _fields.Visibility = Visible(!metro);
        if (_exportRmp is not null) BuildRmpExportControls(_image);
        if (!metro)
        {
            var draft = draftState?.GetProperty("config");
            var options = draft ?? profile.GetProperty("output");
            _size.Minimum = draft.HasValue ? 1 : 512;
            _size.Value = _savedSize = options.GetProperty(draft.HasValue ? "longEdge" : "size").GetDouble();
            ConfigureSizes(growthPlayback ?? GrowthPlayback.Default);
            if (draft.HasValue)
            {
                _rotationHelp.Text = UiLanguage.Text("Export_DraftSettingsHelp");
                var go = new Button { Content = UiLanguage.Text("Export_GoToDraft") };
                AutomationProperties.SetAutomationId(go, "export.goToDraft");
                go.Click += async (_, _) => { GoToDraft = true; await _window.RequestCloseAsync(); };
                _secondary.Children.Add(go);
            }
            else
            {
                _cityBounds = options.GetProperty("bounds").Deserialize<double[]>()!;
                _rangeSource = options.GetProperty("rangeSource").GetString();
                ConfigureOutput(options);
                ConfigureRange();
                _elementScale = new ElementScaleInput(_size, options.TryGetProperty("elementScale", out var scale)
                    ? scale.GetDouble() : _size.Value / 4096);
                _elementScale.Input.Header = UiLanguage.Text("CityEditor_ElementSize") + " (%)";
                _image.Children.Add(_elementScale);
                _elementScale.Input.LostFocus += async (_, _) =>
                {
                    if (_elementScale.IsValid) await CommitOutputOptionAsync("elementScale", _elementScale.ElementScale);
                };
            }
            _places = new PoiProfileEditorPanel(true, (draft ?? profile).GetProperty("poiProfile"));
            _placesTitle.Text = UiLanguage.Text("Poi_PlaceDisplay");
            _placesScope.Text = UiLanguage.Text(draft.HasValue ? "Poi_DraftScope" : "Poi_PngScope");
            _placesPanel.Children.Add(_places.Content);
            _applyPlaces.Content = UiLanguage.Text("PreviewQuality_Apply");
            _applyPlaces.Click += async (_, _) => await ApplySettingsAsync(SavePoiPolicyAsync);
        }

        _start.Content = UiLanguage.Text("ExportWindow_View_76420433F2");
        _start.Click += async (_, _) => await StartExportAsync(null);
        _cancel.Click += async (_, _) =>
        {
            if (_busy) await CancelAsync();
            else await _window.RequestCloseAsync();
        };
        _window.CanCloseAsync = () =>
        {
            if (_busy) SetFeedback(UiLanguage.Text(TargetIsDirectory
                ? "ExportWindow_View_BD768D3131" : "ExportWindow_View_41A0338CF7"));
            return Task.FromResult(!_busy && !_choosing && !_savingSettings);
        };
        InitializeResults();
        _sendPhone.Content = UiLanguage.Text("Phone_Send");
        _sendPhone.Click += async (_, _) =>
        {
            if (_latestResultPath is not { } path || _latestResultFormat != "HTML" || _busy) return;
            try { await new PhoneWindow(_window, _engine, _documentEpoch, path).ShowAsync(); }
            catch (Exception error) { ShowFailure(error); }
        };
        UpdateFormat();
    }

    private void ConfigureOutput(JsonElement options)
    {
        _rotation.Header = UiLanguage.Text("ExportWindow__rotation_144514527B");
        _rotationHelp.Text = UiLanguage.Text("ExportWindow_Preview__rotationHelp_4787583E64");
        _rotation.ItemsSource = new[] { 0, 90, 180, 270 };
        _rotation.SelectedItem = options.GetProperty("rotation").GetInt32();
        _rotation.SelectionChanged += async (_, _) =>
        {
            if (_applyingOptions) return;
            UpdateDimensions();
            await CommitOutputOptionAsync("rotation", _rotation.SelectedItem);
        };
        _htmlQuality.Header = UiLanguage.Text("Export_HtmlQuality");
        foreach (var preset in new[] { "Smooth", "Standard", "Fine" })
            _htmlQuality.Items.Add(new ComboBoxItem { Content = UiLanguage.Text("PreviewQuality_" + preset), Tag = preset.ToLowerInvariant() });
        SelectHtmlQuality(options.TryGetProperty("htmlQuality", out var quality) ? quality.GetString()! : "standard");
        _htmlQuality.SelectionChanged += async (_, _) =>
        {
            if (!_applyingOptions) await CommitOutputOptionAsync("htmlQuality", ((ComboBoxItem)_htmlQuality.SelectedItem).Tag);
        };
    }

    private static Visibility Visible(bool show) => show ? Visibility.Visible : Visibility.Collapsed;
    private string SelectedFormat { get; set; } = null!;
    private bool IsGrowthGif => SelectedFormat == "GIF";
    private int OutputSize => IsGrowthGif ? (int)((ComboBoxItem)_gifSizePreset.SelectedItem).Tag
        : double.IsFinite(_size.Value) ? (int)_size.Value : 0;

    private void SelectHtmlQuality(string value) => _htmlQuality.SelectedItem = _htmlQuality.Items.Cast<ComboBoxItem>()
        .Single(item => (string)item.Tag == value);

    private JsonElement Capability => _formatCapabilities.GetProperty(SelectedFormat);
    private bool ShowsRange => _exportRmp is null && !_draftState.HasValue && Capability.GetProperty("showsRange").GetBoolean();
    private bool ShowsPoiProfile => _exportRmp is null && Capability.GetProperty("showsPoiProfile").GetBoolean();
    private bool TargetIsDirectory => _exportRmp is null && Capability.GetProperty("targetKind").GetString() == "directory";
    private string? OutputProfileTarget => _draftState.HasValue || _exportRmp is not null
        ? null : Capability.GetProperty("outputProfileTarget").GetString();
    private bool ShowsOutputField(string field) => _draftState.HasValue ? field == "size"
        : _exportRmp is null && Capability.GetProperty("outputFields").EnumerateArray().Any(item => item.ValueEquals(field));

    private void UpdateContextCopy()
    {
        var kind = _context is "normal" or "selection" or "random_spot"
            ? _region?.GetProperty("source").GetString() : _context;
        var (title, description) = kind switch
        {
            _ when _draftState.HasValue => ("Artwork_Export", null),
            _ when _growthStage.HasValue => ("Growth_Title", null),
            _ when _exportRmp is not null => ("ExportWindow_UpdateContextCopy_FA5D23884E", "ExportWindow_RmpContent"),
            "metro" => ("ExportWindow_UpdateContextCopy_43C05A6D01", "ExportWindow_UpdateContextCopy_2F52FBFF32"),
            "transit" => ("ExportWindow_UpdateContextCopy_5A85707DE5", "ExportWindow_UpdateContextCopy_A164782976"),
            "selection" or "custom" => ("ExportWindow_UpdateContextCopy_E0961BFB18", "ExportWindow_UpdateContextCopy_3749B13C38"),
            "random_spot" => ("ExportWindow_UpdateContextCopy_485DDBB48A", "ExportWindow_UpdateContextCopy_82BA1293BA"),
            _ => ("ExportWindow_UpdateContextCopy_A5E8039E52", "ExportWindow_UpdateContextCopy_6339D3A748"),
        };
        _contextTitle.Text = (TargetIsDirectory ? SelectedFormat : "") + UiLanguage.Text(title);
        _contextDesc.Visibility = Visible(description is not null);
        if (description is not null) _contextDesc.Text = UiLanguage.Text(description);
    }

    private void UpdateFormat()
    {
        _autoOpen.Content = UiLanguage.Text(SelectedFormat == "HTML" ? "Preview_Html/Content" : "ExportWindow__autoOpen_4986B00E95");
        _pngSection.Visibility = Visible(ShowsPoiProfile);
        _extentSection.Visibility = Visible(ShowsRange);
        _imageSection.Visibility = Visible(!TargetIsDirectory);
        _rotation.Visibility = Visible(ShowsOutputField("rotation"));
        _sizeFields.Visibility = Visible(ShowsOutputField("size"));
        _htmlQuality.Visibility = Visible(ShowsOutputField("htmlQuality"));
        if (_elementScale is not null) _elementScale.Visibility = Visible(ShowsOutputField("elementScale"));
        _resetOutputButton.Visibility = Visible(OutputProfileTarget is not null && !IsGrowthGif);
        _sizePreset.Visibility = Visible(!IsGrowthGif);
        _gifSizePreset.Visibility = Visible(IsGrowthGif);
        if (_gifPlayback is not null) _gifPlayback.Visibility = _gifSizePreset.Visibility;
        if (_exportRmp is not null) UpdateRmpExportControls();
        UpdateDimensions();
        UpdateContextCopy();
        RefreshControlStates();
    }

    private void UpdateResultActions()
    {
        var hasResult = _latestResultPath is not null;
        var hasImage = hasResult && _latestResultFormat == "PNG" && SelectedFormat == "PNG";
        _viewResult.IsEnabled = _openResultFolder.IsEnabled = !_busy && hasResult;
        _copyResult.IsEnabled = !_busy && hasImage;
        _viewResult.Visibility = Visible(hasResult);
        _copyResult.Visibility = Visible(hasImage);
        _openResultFolder.Visibility = Visible(hasResult && _latestResultFormat != "RMG");
        _resultActions.Visibility = Visible(hasResult);
        _sendPhone.Visibility = Visible(hasResult && _latestResultFormat == "HTML");
        _sendPhone.IsEnabled = !_busy && !_engineFailed;
        _viewResult.Content = _latestResultFormat == "RMG" ? UiLanguage.Text("ExportWindow_UpdateResultActions_4A45AD491A") : UiLanguage.Text("ExportWindow_UpdateResultActions_D06BC6EFDD");
    }

    private async Task<string?> ChooseTargetAsync()
    {
        if (TargetIsDirectory)
        {
            var picker = new Microsoft.Windows.Storage.Pickers.FolderPicker(_window.AppWindow.Id);
            return (await picker.PickSingleFolderAsync())?.Path;
        }
        var format = SelectedFormat;
        var savePicker = new Microsoft.Windows.Storage.Pickers.FileSavePicker(_window.AppWindow.Id)
        {
            SuggestedFolder = _outputDirectory,
            SuggestedFileName = Path.GetFileNameWithoutExtension(SuggestedFileNameFor(
                _growthStage is { } stage && format == "PNG" ? $"{_cityName}-{stage}%" : _cityName, _context, format, DateTime.Now)),
            DefaultFileExtension = FileExtension(format),
        };
        savePicker.FileTypeChoices.Add(format, new List<string> { FileExtension(format) });
        return (await savePicker.PickSaveFileAsync())?.Path;
    }

    private static string FileExtension(string format) => format switch
    {
        "PNG" => ".png",
        "GIF" => ".gif",
        "HTML" => ".html",
        "SVG" => ".svg",
        "RMP" => ".rmp.json",
        _ => throw new ArgumentOutOfRangeException(nameof(format), format, UiLanguage.Text("ExportWindow_FileExtension_32CAD75E83")),
    };

    internal static string SuggestedFileNameFor(string cityName, string context, string format, DateTime time)
    {
        var invalid = Path.GetInvalidFileNameChars();
        var city = new string(cityName.Select(ch => invalid.Contains(ch) ? '_' : ch).ToArray()).TrimEnd(' ', '.');
        var view = context switch { "transit" => UiLanguage.Text("ExportWindow_SuggestedFileNameFor_5A85707DE5"), "metro" => UiLanguage.Text("ExportWindow_SuggestedFileNameFor_FA5D23884E"), _ => UiLanguage.Text("ExportWindow_SuggestedFileNameFor_41AB2E0ECB") };
        return $"{city}_{view}_{time:yyyyMMdd-HHmmss}{FileExtension(format)}";
    }

    private async Task ApplySettingsAsync(Func<Task> apply)
    {
        _savingSettings = true;
        RefreshControlStates();
        try { await apply(); }
        catch (Exception error) { ShowFailure(error); }
        finally { _savingSettings = false; RefreshControlStates(); }
    }

    private async Task ResetOutputProfileAsync()
    {
        var target = OutputProfileTarget;
        var keys = Capability.GetProperty("outputFields").Deserialize<string[]>()!;
        await _outputSaveTail;
        var result = await _engine.RequestAsync("resetProfileFields", new { kind = "output", target, keys, documentEpoch = _documentEpoch });
        var profile = result.GetProperty("profile");
        _applyingOptions = true;
        try
        {
            foreach (var key in keys)
            {
                var value = profile.GetProperty(key);
                switch (key)
                {
                    case "size": _size.Value = _savedSize = value.GetDouble(); SelectSizePreset(); break;
                    case "elementScale": _elementScale!.Input.Value = value.GetDouble() * 100; break;
                    case "rotation": _rotation.SelectedItem = value.GetInt32(); break;
                    case "htmlQuality": SelectHtmlQuality(value.GetString()!); break;
                }
            }
        }
        finally { _applyingOptions = false; }
        UpdateDimensions();
        SetFeedback(UiLanguage.Text("ExportWindow_ResetOutputProfileAsync_23EE320097"));
        if (keys.Contains("rotation") && _rotationChanged is not null) await _rotationChanged();
    }

    private async Task CommitOutputOptionAsync(string key, object value)
    {
        if (OutputProfileTarget is not { } target || !ShowsOutputField(key)) return;
        var elementScale = key == "size" && _elementScale is { IsValid: true } ? (double?)_elementScale.ElementScale : null;
        var previous = _outputSaveTail;
        async Task SaveAsync()
        {
            await previous;
            await _engine.RequestAsync("setOutputOption", new { profileTarget = target, key, value, elementScale, documentEpoch = _documentEpoch });
        }
        try
        {
            _outputSaveTail = SaveAsync();
            await _outputSaveTail;
            if (key == "rotation" && _rotationChanged is not null) await _rotationChanged();
            SetFeedback("");
        }
        catch (Exception error)
        {
            if (_outputSaveTail.IsFaulted) _outputSaveTail = Task.CompletedTask;
            ShowFailure(error);
        }
    }

    internal void SetSharedRotation(int rotation)
    {
        if (_context == "metro" || _busy || _draftState.HasValue) return;
        _applyingOptions = true;
        try { _rotation.SelectedItem = rotation; }
        finally { _applyingOptions = false; }
        UpdateDimensions();
    }

    public void Activate() => _window.Activate();
    public Task ShowAsync() => _window.ShowAsync();
    public Task<bool> RequestCloseAsync() => _window.RequestCloseAsync();
    public void ForceClose() => _window.ForceClose();

    private void SetBusy(bool busy)
    {
        _busy = busy;
        BusyChanged?.Invoke();
        _progress.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
        if (busy) { _progress.Value = 0; _progress.IsIndeterminate = true; }
        RefreshControlStates();
    }

    private bool CanEditExport => !_busy && !_choosing && !_engineFailed && !_savingSettings;

    private void RefreshExportStart() =>
        _start.IsEnabled = CanEditExport && (!IsGrowthGif || _gifPlayback?.Value is not null);

    private void RefreshControlStates()
    {
        var canEdit = CanEditExport;
        _cancel.Content = _busy ? UiLanguage.Text("ExportWindow_RefreshControlStates_537D17F1C5") : UiLanguage.Text("ExportWindow_RefreshControlStates_2CD0F3BE87");
        _cancel.IsEnabled = _busy ? !_draftState.HasValue && _exportRmp is null && !_engineFailed && !TargetIsDirectory : !_choosing && !_savingSettings;
        RefreshExportStart();
        UpdateResultActions();
        _scroll.IsEnabled = _autoOpen.IsEnabled = canEdit;
        _feedback.ActionButton.IsEnabled = canEdit;
    }

    private async Task CancelAsync()
    {
        if (!_busy || _requestId is not { } exportRequestId) return;
        try
        {
            var result = await _engine.RequestAsync("cancel", new { exportRequestId });
            if (!_busy || _requestId != exportRequestId) return;
            if (result.GetProperty("cancelled").GetBoolean())
            {
                SetBusy(false);
                SetFeedback(UiLanguage.Text("ExportWindow_CancelAsync_A37778F17C"));
            }
            else SetFeedback(result.TryGetProperty("message", out var message)
                ? message.GetString() : UiLanguage.Text("ExportWindow_CancelAsync_BD768D3131"));
        }
        catch (Exception error) { ShowFailure(error); }
    }

    private async Task StartExportAsync(string? target)
    {
        if (!CanEditExport) return;
        UpdateGameRunningNotice();
        _window.CommitFocusedInput();
        _choosing = true;
        RefreshControlStates();
        try
        {
            target ??= await ChooseTargetAsync();
            if (target is null || _engineFailed) return;
            if (_exportRmp is not null)
            {
                await ExportRmpFileAsync(target);
                return;
            }
            if (!IsGrowthGif && ShowsOutputField("size") && !ValidSize)
                throw new ArgumentException(UiLanguage.Text("ExportWindow_StartAsync_71F2754B3A"));
            if (ShowsPoiProfile) await SavePoiPolicyAsync();
            await _outputSaveTail;
            _outputDirectory = TargetIsDirectory ? target : Path.GetDirectoryName(target)!;
            _requestId = Guid.NewGuid().ToString("N");
            _activeFormat = SelectedFormat;
            _activeTarget = target;
            var previousResultPath = _latestResultPath;
            if (previousResultPath is not null && PathsEqual(previousResultPath, target)) _latestResultPath = null;

            SetBusy(true);
            var result = _draftState is { } draft
                ? await _engine.RequestAsync("exportCityArtwork", new { requestId = _requestId, documentEpoch = _documentEpoch,
                    expectedRevision = draft.GetProperty("revision").GetInt32(), target, longEdge = OutputSize })
                : await _engine.RequestAsync("export", ExportRequest(target));
            if (!result.GetProperty("started").GetBoolean())
            {
                _latestResultPath = previousResultPath;
                throw new InvalidOperationException(UiLanguage.Text("ExportWindow_StartAsync_BD768D3131"));
            }
            if (_busy) SetFeedback(UiLanguage.Text("ExportWindow_StartAsync_62731D95BC"));
        }
        catch (Exception error)
        {
            SetBusy(false);
            ShowFailure(error);
        }
        finally
        {
            _choosing = false;
            RefreshControlStates();
        }
    }

    private object ExportRequest(string target)
    {
        var output = new Dictionary<string, object>();
        if (ShowsOutputField("size")) output["size"] = OutputSize;
        if (ShowsOutputField("elementScale"))
        {
            if (!_elementScale!.IsValid) throw new InvalidOperationException(UiLanguage.Text("Pixel_InvalidScale"));
            output["elementScale"] = _elementScale.ElementScale;
        }
        var playback = IsGrowthGif ? _gifPlayback!.Value ?? throw new ArgumentException(UiLanguage.Text("Growth_InvalidPlayback"))
            : (GrowthPlayback?)null;
        return new
        {
            requestId = _requestId, documentEpoch = _documentEpoch, context = _context, format = SelectedFormat,
            target, auto_open = false,
            profileTarget = OutputProfileTarget, output, region = ShowsRange ? _region : null,
            growthStage = _growthStage, growthPlayback = playback is { } gif
                ? new { start = gif.Start, end = gif.End, durationMs = gif.DurationMs } : null,
        };
    }

    private void ShowFailure(Exception error)
    {
        var failure = TaskError.FromException(error, UiLanguage.Text("Failure_Export"), "export");
        SetFeedback(failure.Message, InfoBarSeverity.Error, failure);
    }

    internal void HandleEngineFailure(TaskError failure)
    {
        _choosing = false;
        _engineFailed = true;
        _latestResultPath = null;
        SetBusy(false);
        ShowFailure(failure);
    }

    public async Task HandleEventAsync(string name, JsonElement payload)
    {
        if (!_busy || !PayloadMatchesActiveRequest(payload)) return;
        if (name == "progress")
        {
            _progress.Visibility = Visibility.Visible;
            _progress.IsIndeterminate = false;
            _progress.Value = payload.TryGetProperty("percent", out var percent) ? percent.GetDouble() : _progress.Value;
            SetFeedback(payload.TryGetProperty("message", out var message)
                ? message.GetString() : UiLanguage.Text("ExportWindow_HandleEventAsync_62731D95BC"));
            return;
        }
        if (name == "error")
        {
            SetBusy(false);
            ShowFailure(TaskError.FromPayload(payload));
            return;
        }
        if (name == "exportCancelled")
        {
            SetBusy(false);
            SetFeedback(UiLanguage.Text("ExportWindow_HandleEventAsync_A37778F17C"));
            return;
        }
        var isDirectory = _activeFormat == "RMG";
        if (name != (isDirectory ? "externalExportDone" : "exportDone")) return;
        var path = payload.TryGetProperty(isDirectory ? "directory" : "path", out var result)
            && result.ValueKind == JsonValueKind.String ? result.GetString() : null;
        var valid = isDirectory ? ValidExternalDirectory(path, _activeTarget) : ValidResultPath(path, _activeTarget, _activeFormat);
        if (!valid)
        {
            SetBusy(false);
            SetFeedback(UiLanguage.Text(isDirectory
                ? "ExportWindow_HandleEventAsync_1DDF09A6A1" : "ExportWindow_HandleEventAsync_C92A908F84"), InfoBarSeverity.Error);
            return;
        }
        await CompleteExportAsync(path!, _activeFormat!, payload);
    }

    private async Task CompleteExportAsync(string path, string format, JsonElement? receipt = null)
    {
        _latestResultPath = path;
        _latestResultFormat = format;
        SetBusy(false);
        _progress.IsIndeterminate = false;
        _progress.Value = 100;
        var message = UiLanguage.Text(format == "RMG"
            ? "ExportWindow_HandleEventAsync_E050BB2FC4" : "ExportWindow_HandleEventAsync_76AA0EDA7A") + path;
        if (receipt is { } data && data.TryGetProperty("warnings", out var warnings))
            foreach (var warning in warnings.EnumerateArray()) message += "\n" + warning.GetString();
        SetFeedback(message, InfoBarSeverity.Success);
        if (_autoOpen.IsChecked != true) return;
        if (format is "HTML" or "RMG") await ViewResultAsync();
        else await OpenResultFolderAsync();
    }

    private bool PayloadMatchesActiveRequest(JsonElement payload)
    {
        return payload.TryGetProperty("requestId", out var requestId) && requestId.ValueKind == JsonValueKind.String &&
            requestId.GetString() == _requestId &&
            payload.TryGetProperty("documentEpoch", out var epoch) && epoch.ValueKind == JsonValueKind.Number &&
            epoch.GetInt32() == _documentEpoch &&
            payload.TryGetProperty("context", out var context) && context.GetString() == _context &&
            payload.TryGetProperty("format", out var format) && format.GetString() == _activeFormat &&
            payload.TryGetProperty("target", out var target) && target.GetString() == _activeTarget;
    }

    private static bool ValidResultPath(string? path, string? requestedTarget, string? format)
    {
        if (path is null || requestedTarget is null || format is not ("PNG" or "GIF" or "HTML")) return false;
        try
        {
            var actual = Path.GetFullPath(path);
            var expected = Path.GetFullPath(requestedTarget);
            var expectedDirectory = Path.GetDirectoryName(expected) ?? "";
            var actualDirectory = Path.GetDirectoryName(actual) ?? "";
            var extension = FileExtension(format);
            return string.Equals(expectedDirectory, actualDirectory, StringComparison.OrdinalIgnoreCase) &&
                string.Equals(Path.GetExtension(actual), extension, StringComparison.OrdinalIgnoreCase);
        }
        catch { return false; }
    }

    private static bool ValidExternalDirectory(string? path, string? requestedRoot)
    {
        if (path is null || requestedRoot is null) return false;
        try
        {
            var actual = Path.TrimEndingDirectorySeparator(Path.GetFullPath(path));
            var root = Path.TrimEndingDirectorySeparator(Path.GetFullPath(requestedRoot));
            var prefix = Path.EndsInDirectorySeparator(root) ? root : root + Path.DirectorySeparatorChar;
            return string.Equals(actual, root, StringComparison.OrdinalIgnoreCase) ||
                actual.StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
        }
        catch { return false; }
    }

    private static bool PathsEqual(string first, string second)
    {
        try { return string.Equals(Path.GetFullPath(first), Path.GetFullPath(second), StringComparison.OrdinalIgnoreCase); }
        catch { return string.Equals(first, second, StringComparison.OrdinalIgnoreCase); }
    }

    private async Task ViewResultAsync()
    {
        if (_latestResultPath is null) return;
        if (_latestResultFormat == "HTML") { await OpenHtmlAsync(_latestResultPath); return; }
        try
        {
            if (_latestResultFormat == "RMG")
                await Windows.System.Launcher.LaunchFolderPathAsync(_latestResultPath);
            else
                await Windows.System.Launcher.LaunchFileAsync(await StorageFile.GetFileFromPathAsync(_latestResultPath));
        }
        catch (Exception error) { ShowFailure(error); }
    }

    private async Task OpenHtmlAsync(string path)
    {
        try
        {
            if (!await Windows.System.Launcher.LaunchFileAsync(await StorageFile.GetFileFromPathAsync(path)))
                throw new IOException("No application could open the exported HTML.");
        }
        catch (Exception error)
        {
            var failure = TaskError.FromException(error, UiLanguage.Text("Preview_Html/Content"), "openHtml");
            SetFeedback(UiLanguage.Text("Preview_OpenFailed"), InfoBarSeverity.Warning, failure);
        }
    }

    private async Task CopyResultAsync()
    {
        if (_latestResultPath is null || _latestResultFormat != "PNG") return;
        try
        {
            var file = await StorageFile.GetFileFromPathAsync(_latestResultPath);
            var package = new DataPackage();
            package.SetBitmap(RandomAccessStreamReference.CreateFromFile(file));
            Clipboard.SetContent(package);
            Clipboard.Flush();
            SetFeedback(UiLanguage.Text("ExportWindow_CopyResultAsync_5DD07B5878"));
        }
        catch (Exception error) { ShowFailure(error); }
    }

    private async Task OpenResultFolderAsync()
    {
        if (_latestResultPath is null) return;
        try { await Windows.System.Launcher.LaunchFolderPathAsync(Path.GetDirectoryName(_latestResultPath)!); }
        catch (Exception error) { ShowFailure(error); }
    }
}
