// 管理主题编辑器的状态与操作。
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Automation;
using Windows.Storage.Pickers;

namespace CSLModernMapWinUI;

internal sealed partial class ThemeEditorDialog : IDisposable
{
    private readonly (string Key, string Label)[] LabelTypes =
        [("road", UiLanguage.Text("ThemeEditorDialog_LabelTypes_A44C7BA211")), ("district", UiLanguage.Text("ThemeEditorDialog_LabelTypes_4F56683E73")), ("building", UiLanguage.Text("ThemeEditorDialog_LabelTypes_5B46860A8E")), ("park", UiLanguage.Text("ThemeEditorDialog_LabelTypes_E852DCA995")), ("stop", UiLanguage.Text("ThemeEditorDialog_LabelTypes_A59FE62777"))];
    private readonly Dictionary<string, string> SectionNames = new()
    {
        ["__basic__"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_72F87EFABB"), ["canvas"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_3906276FD1"), ["terrain"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_51695AD45A"), ["water"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_207E6D1CF5"),
        ["forest"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_3FDE320BE3"), ["built_area"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_433091EABE"),
        ["zone"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_8592878D7E"), ["land_use"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_D84EBADC9F"), ["district"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_0983E2CCDD"),
        ["roads"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_A44C7BA211"), ["buildings"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_5B46860A8E"), ["procedural_objects"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_87FC97C6B8"),
        ["railway"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_97492A0E5D"), ["traffic"] = RibbonIcons.LayerTitle("traffic"), ["transports"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_1AB216CC0D"), ["poi_icons"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_9FC7D0CF1D"),
        ["labels"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_655D4E9C75"), ["watermark"] = UiLanguage.Text("ThemeEditorDialog_SectionNames_AA9F217C81"),
    };
    private readonly MainWindow _owner;
    private readonly EngineClient _engine;
    private readonly EditorWindow? _window;
    private readonly XamlRoot _hostRoot;
    private readonly Func<Task>? _workingThemeChanged;
    private bool IsEmbedded => _workingThemeChanged is not null;
    private JsonElement _metadata;
    private JsonObject _working;
    private string _theme;
    private JsonObject _saved;
    private string? _baseTheme;
    private bool _isNew, _isBuiltin;
    private string? _settingsRevision;
    private int _documentEpoch;
    private TaskCompletionSource? _currentAction;
    private bool _invalidated, _building, _busy, _flushingPreviewInputs;
    private string _section = "__basic__", _labelType = "road", _selectedRoad = "highway";
    private bool _canUndo, _canRedo, _needsPreview, _writeRejected;
    private readonly Stack<string> _undoStack = new(), _redoStack = new();
    private readonly Dictionary<string, Action> _checks = new();
    private readonly HashSet<string> _errors = new();
    private readonly List<Action> _sampleUpdates = new();
    private readonly Dictionary<string, bool> _expanded = new();
    private readonly StackPanel _fieldsPanel = new() { Spacing = 12, Padding = new Thickness(18, 16, 18, 18) };
    private readonly TextBox _search = new() { PlaceholderText = UiLanguage.Text("ThemeEditorDialog__search_2874151BD3"), FontSize = 12 };
    private readonly TextBlock _status = new() { TextWrapping = TextWrapping.Wrap, FontSize = 12 };
    private readonly TextBlock _previewStatus = new() { TextWrapping = TextWrapping.Wrap, FontSize = 12 };
    private readonly Image _preview = new() { Stretch = Stretch.Uniform, HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Stretch };
    private readonly StackPanel _samplePanel = new() { Spacing = 8 };
    private readonly Button _undo = new() { Content = CommandIcon(Symbol.Undo) }, _redo = new() { Content = CommandIcon(Symbol.Redo) };
    private readonly Button _restore = new() { Content = UiLanguage.Text("ThemeEditorDialog__restore_AC9EA45E9D") };
    private Button? _applyButton;
    private CancellationTokenSource? _previewDelay, _sampleCancellation;
    private string? _previewRequestId;
    private string _operationStatus = "";
    private int _sampleRevision;

    public ThemeEditorDialog(MainWindow owner, EngineClient engine, XamlRoot root, JsonElement draft)
        : this(owner, engine, root, draft, null) { }

    private ThemeEditorDialog(MainWindow owner, EngineClient engine, XamlRoot root, JsonElement draft,
        Func<Task>? workingThemeChanged)
    {
        _owner = owner; _engine = engine; _hostRoot = root; _workingThemeChanged = workingThemeChanged; _metadata = draft.Clone();
        _documentEpoch = draft.GetProperty("documentEpoch").GetInt32();
        _settingsRevision = draft.TryGetProperty("settingsRevision", out var revision) ? revision.GetString() : null;
        _theme = draft.GetProperty("theme").GetString()!;
        _baseTheme = draft.GetProperty("baseTheme").GetString();
        _isNew = draft.GetProperty("isNew").GetBoolean();
        _isBuiltin = draft.GetProperty("isBuiltin").GetBoolean();
        _working = JsonNode.Parse(draft.GetProperty("data").GetRawText())!.AsObject();
        _saved = JsonNode.Parse(draft.GetProperty("savedData").GetRawText())!.AsObject();
        ReadHistory(draft);
        if (!IsEmbedded) _window = new EditorWindow(UiLanguage.Text("ThemeEditorDialog_View_74F45217E6"), "palette", 1120, 740, owner: owner);
        BuildWorkbench();
        if (_window is not null) _window.CanCloseAsync = ConfirmCloseAsync;
        UpdateThemeChoices(); RebuildNavigation(); RebuildFields(); UpdateHistoryButtons(); UpdateStatus();
    }

    public void Activate() => _window?.Activate();
    public void FocusSection(string section, bool reveal = false) => SelectSection(section, reveal);
    public Task<bool> RequestCloseAsync() => _window is not null ? _window.RequestCloseAsync() : ConfirmLeaveAsync();
    public async Task<bool> ShowAsync()
    {
        if (_window is null) throw new InvalidOperationException("Attach the embedded editor content to its owner.");
        SchedulePreview(immediate: true);
        await _window.ShowAsync();
        _invalidated = true;
        _noticeTimer.Stop(); CancelPreview(); _sampleCancellation?.Cancel();
        try { await _engine.RequestAsync("cancelThemePreview"); }
        catch (InvalidOperationException error) { StartupTrace.Write("Theme preview close: " + error.Message); }
        return _needsPreview;
    }
    public void Invalidate()
    {
        if (_invalidated) return;
        _invalidated = true; _noticeTimer.Stop(); CancelPreview(); _sampleCancellation?.Cancel(); _window?.ForceClose();
        SetBusy(_busy);
    }
    private async Task<bool> ConfirmCloseAsync()
    {
        if (_invalidated) return true;
        if (IsEmbedded) return await FlushForExportAsync();
        while (_currentAction is { } action) await action.Task;
        return true;
    }

    private bool FlushInputs()
    {
        foreach (var check in _checks.Values.ToArray()) check();
        _pendingInput = false;
        UpdateStatus();
        return _errors.Count == 0;
    }
    private void SelectSection(string key, bool reveal = false)
    {
        if (_invalidated || _busy || _building || (!reveal && key == CurrentStylePath)) return;
        if (!SelectPath(key, objectPick: false, clearSearch: reveal)) return;
        if (reveal) _fieldsScroll.ChangeView(null, 0, null, true);
        SchedulePreview();
    }
    private void Change(string[] path, JsonNode? updated) => ChangeValue(path, updated, recordHistory: true);

    private void ChangeValue(string[] path, JsonNode? updated, bool recordHistory)
    {
        if (_invalidated || _building) return;
        var before = !IsEmbedded && recordHistory ? Snapshot() : null;
        JsonNode parent = _working;
        foreach (var part in path.SkipLast(1))
        {
            if (parent is JsonObject obj && obj[part] is null) obj[part] = new JsonObject();
            parent = parent is JsonArray array ? array[int.Parse(part)]! : parent[part]!;
        }
        var key = path[^1];
        var old = parent is JsonArray values ? values[int.Parse(key)] : parent[key];
        if (JsonNode.DeepEquals(old, updated)) return;
        if (before is not null) RecordLocalHistory(before);
        if (parent is JsonArray list) list[int.Parse(key)] = updated?.DeepClone();
        else parent[key] = updated?.DeepClone();
        _inputRecoveryNotice = null;
        _operationStatus = "";
        UpdateHistoryButtons(); UpdateStatus(); UpdateSamples(); SchedulePreview();
    }
    private void ReadHistory(JsonElement draft)
    {
        _canUndo = draft.GetProperty("canUndo").GetBoolean();
        _canRedo = draft.GetProperty("canRedo").GetBoolean();
    }

    private void RecordLocalHistory(string before)
    {
        if (IsEmbedded) return;
        _undoStack.Push(before);
        _redoStack.Clear();
    }

    private void RestoreLocalHistory(bool redo)
    {
        if (_invalidated || _busy || !FlushInputs()) return;
        var source = redo ? _redoStack : _undoStack;
        var target = redo ? _undoStack : _redoStack;
        if (source.Count == 0) return;
        target.Push(Snapshot());
        _working = JsonNode.Parse(source.Pop())!.AsObject();
        _operationStatus = "";
        RebuildNavigation(); RebuildFields(); UpdateHistoryButtons(); UpdateStatus(); UpdateSamples(); SchedulePreview();
    }

    private async Task RestoreHistoryAsync(bool redo)
    {
        if (!IsEmbedded) { RestoreLocalHistory(redo); return; }
        if (!redo && _writeRejected && !_busy && !_invalidated && FlushInputs())
        {
            SetBusy(true);
            try { LoadDraft(await _engine.RequestAsync("getThemeDraft")); }
            catch (InvalidOperationException error) { Notice(error.Message); }
            finally { SetBusy(false); }
            return;
        }
        if (!await FlushForExportAsync() || !(redo ? _canRedo : _canUndo)) return;
        SetBusy(true);
        try
        {
            var draft = await _engine.RequestAsync(redo ? "redoEdit" : "undoEdit",
                new { documentEpoch = _documentEpoch, settingsRevision = _settingsRevision });
            if (_invalidated) return;
            LoadDraft(draft);
            await NotifyThemeChangedAsync();
        }
        catch (InvalidOperationException error) { Notice(error.Message); }
        finally { SetBusy(false); }
    }
    private async Task RestoreSectionAsync()
    {
        if (!await FlushForExportAsync()) return;
        var defaults = JsonNode.Parse(_metadata.GetProperty("defaults").GetRawText())!.AsObject();
        var before = Snapshot();
        void Restore(JsonObject current, JsonObject baseline, string[] path, bool force = false)
        {
            foreach (var (key, value) in current.ToArray())
            {
                var child = path.Append(key).ToArray();
                if (!InFocusedStyle(child)) continue;
                if (Hidden(child) || value is null) continue;
                if (value is JsonObject obj && true)
                {
                    Restore(obj, baseline[key] as JsonObject ?? new JsonObject(), child, force || MatchesField(child));
                    continue;
                }
                if (value is JsonArray array && baseline[key] is JsonArray originalArray)
                {
                    if (force || MatchesField(child))
                    {
                        var restored = new JsonArray();
                        for (var index = 0; index < originalArray.Count; index++)
                        {
                            if (index < array.Count && array[index] is JsonObject item && originalArray[index] is JsonObject originalItem)
                            {
                                var copy = (JsonObject)item.DeepClone();
                                Restore(copy, originalItem, child.Append(index.ToString()).ToArray(), true);
                                restored.Add(copy);
                            }
                            else restored.Add(originalArray[index]?.DeepClone());
                        }
                        current[key] = restored;
                        continue;
                    }
                    for (var index = 0; index < Math.Min(array.Count, originalArray.Count); index++)
                    {
                        var itemPath = child.Append(index.ToString()).ToArray();
                        if (array[index] is JsonObject item && originalArray[index] is JsonObject originalItem)
                            Restore(item, originalItem, itemPath);
                        else if (array[index] is { } itemValue && Matches(itemValue, itemPath)) array[index] = originalArray[index]?.DeepClone();
                    }
                    continue;
                }
                if (!force && !Matches(value, child)) continue;
                if (baseline.TryGetPropertyValue(key, out var original)) current[key] = original?.DeepClone();
            }
        }
        if (FocusedCategory is { } category)
        {
            foreach (var field in category.GetProperty("fields").EnumerateObject())
            {
                var path = field.Value.GetProperty("path").GetString()!.Split('.');
                if (FieldQuery.Length == 0 || MatchesField(path))
                    ChangeValue(path, JsonNode.Parse(field.Value.GetProperty("resetValue").GetRawText()), recordHistory: false);
            }
        }
        else if (_section == "__basic__")
        {
            foreach (var key in new[] { "name", "description" })
                if (_working[key] is { } value && Matches(value, [key]))
                {
                    if (defaults.TryGetPropertyValue(key, out var original)) _working[key] = original?.DeepClone();
                    else _working.Remove(key);
                }
        }
        else if (_working[_section] is JsonObject section) Restore(section, defaults[_section] as JsonObject ?? new JsonObject(), [_section]);
        if (before == Snapshot()) return;
        RecordLocalHistory(before);
        _operationStatus = "";
        RebuildFields(); UpdateHistoryButtons(); UpdateStatus(); SchedulePreview();
    }
    private async Task ReplaceDraftAsync(string json)
    {
        var parsed = JsonNode.Parse(json) as JsonObject ?? throw new JsonException(UiLanguage.Text("ThemeEditorDialog_ReplaceDraftAsync_F1DC302FE8"));
        var result = await _engine.RequestAsync("describeThemeDraft", new { data = parsed });
        if (_invalidated) return;
        var next = JsonNode.Parse(result.GetProperty("data").GetRawText())!.AsObject();
        if (JsonNode.DeepEquals(next, _working)) return;
        RecordLocalHistory(Snapshot());
        _working = next;
        var metadata = JsonNode.Parse(_metadata.GetRawText())!.AsObject();
        metadata["styleCategories"] = JsonNode.Parse(result.GetProperty("styleCategories").GetRawText());
        metadata["fields"] = JsonNode.Parse(result.GetProperty("fields").GetRawText());
        metadata["fonts"] = JsonNode.Parse(result.GetProperty("fonts").GetRawText());
        _metadata = JsonSerializer.SerializeToElement(metadata);
        _operationStatus = "";
        RebuildNavigation(); RebuildFields(); UpdateHistoryButtons(); UpdateStatus(); SchedulePreview();
    }
    private string Snapshot() => _working.ToJsonString();
    private bool HasChanges => _isNew || !JsonNode.DeepEquals(_working, _saved);
    private void UpdateHistoryButtons()
    { _undo.IsEnabled = CanUndo; _redo.IsEnabled = CanRedo; _restore.IsEnabled = !_invalidated && !_busy; }
    private void UpdateStatus()
    {
        _status.Text = _errors.Count > 0 ? UiLanguage.Text("ThemeEditorDialog_UpdateStatus_94B3E39B5C") : _operationStatus;
        _status.Visibility = _status.Text.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        _dirtyMark.Text = HasUnsavedChanges ? "●" : "";
        if (_applyButton is not null) _applyButton.IsEnabled = !_invalidated && !_busy;
        foreach (var button in _commands.Children.OfType<Button>())
            if (Microsoft.UI.Xaml.Automation.AutomationProperties.GetAutomationId(button) == "theme.delete") button.IsEnabled = CanDelete;
        if (IsEmbedded) UpdateNavigationDirtyMarks();
        StateChanged?.Invoke(this, EventArgs.Empty);
    }
    private string SectionLabel(string key) => SectionNames.GetValueOrDefault(key, key);
    private static Brush BrushFor(string value) => new SolidColorBrush(AppearanceControls.ParseColor(value));
    private static void Name(DependencyObject control, string name, string? id = null)
    { AutomationProperties.SetName(control, name); if (id is not null) AutomationProperties.SetAutomationId(control, id); }
}
