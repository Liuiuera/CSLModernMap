// 将同一主题工作副本和字段控件提供给主窗口。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

internal sealed partial class ThemeEditorDialog
{
    private string? _focusPath;
    private JsonElement Categories => _metadata.GetProperty("styleCategories");
    private JsonElement? FocusedCategory => _focusPath is not null && Categories.TryGetProperty(_focusPath, out var group) ? group : null;

    private readonly SemaphoreSlim _themeWriteGate = new(1, 1);
    private readonly ContentControl _embeddedProperties = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch };
    private string? _roadLevel;
    private bool _pendingInput, _flushingEmbeddedPreview;
    private XamlRoot DialogRoot => _window?.Root.XamlRoot ?? _hostRoot;
    private Window PickerOwner => _window is not null ? _window : _owner;

    public static ThemeEditorDialog CreateEmbedded(MainWindow owner, EngineClient engine, XamlRoot root,
        JsonElement draft, Func<Task> workingThemeChanged)
    {
        ArgumentNullException.ThrowIfNull(workingThemeChanged);
        return new ThemeEditorDialog(owner, engine, root, draft, workingThemeChanged);
    }

    public FrameworkElement NavigationContent => _navigationArea;
    public FrameworkElement PropertiesContent => IsEmbedded ? _embeddedProperties : _fieldsPanel;
    public ComboBox ThemeSelector => _themeChoice;
    public string SelectedThemeId => _isNew ? "user_draft" : _theme;
    internal string WorkingThemeId => _theme;
    public IEnumerable<(string Id, string Name, string? Preview)> ThemeGalleryChoices
    {
        get
        {
            foreach (var theme in _metadata.GetProperty("themes").EnumerateArray())
                yield return (theme.GetProperty("id").GetString()!, theme.GetProperty("name").GetString()!, theme.GetProperty("preview").GetString());
            if (_isNew) yield return (SelectedThemeId, _working["name"]!.GetValue<string>(), _baseTheme);
        }
    }
    public event EventHandler? StateChanged;
    public event EventHandler? CategorySelected;
    private bool _objectStyle, _buildingNavigation;
    private string FieldQuery => _objectStyle && !_buildingNavigation ? "" : _search.Text.Trim();
    public string CurrentStylePath => _focusPath ?? (_section == "roads" && _roadLevel is not null ? "roads." + _roadLevel :
        _section == "labels" ? "labels." + _labelType : _section);
    public event EventHandler? CloseupRequested;
    public bool CanUndo => !_invalidated && !_busy && (IsEmbedded ? _canUndo || HasChanges : _undoStack.Count > 0);
    public bool CanRedo => !_invalidated && !_busy && (IsEmbedded ? _canRedo && !HasChanges : _redoStack.Count > 0);
    public bool HasUnsavedChanges => HasChanges || _pendingInput || _errors.Count > 0;
    public bool CanDelete => !_invalidated && !_busy && !_isNew && !_isBuiltin;

    public void UpdateGalleryPreviews(JsonElement themes)
    {
        var metadata = JsonNode.Parse(_metadata.GetRawText())!.AsObject();
        metadata["themes"] = JsonNode.Parse(themes.GetRawText());
        _metadata = JsonSerializer.SerializeToElement(metadata);
    }
    public bool IsBusy => _busy;
    public bool HasValidationErrors => _errors.Count > 0;
    public string StatusText => _status.Text.Length > 0 ? _status.Text : _previewStatus.Text;
    public string CurrentSection => _section;
    public string? CurrentRoadLevel => _roadLevel;
    public string CurrentLabelType => _labelType;

    // data 与身份取自当前工作副本，不能把首次打开时的元数据当成最新草稿。
    public JsonElement WorkingThemeMetadata
    {
        get
        {
            var metadata = JsonNode.Parse(_metadata.GetRawText())!.AsObject();
            metadata["data"] = _working.DeepClone();
            metadata["savedData"] = JsonNode.Parse(_saved);
            metadata["theme"] = _theme; metadata["baseTheme"] = _baseTheme;
            metadata["isNew"] = _isNew; metadata["isBuiltin"] = _isBuiltin;
            metadata["documentEpoch"] = _documentEpoch; metadata["settingsRevision"] = _settingsRevision;
            metadata["hasUnsavedChanges"] = HasUnsavedChanges;
            return JsonSerializer.SerializeToElement(metadata);
        }
    }

    public bool Flush() => !_invalidated && FlushInputs();
    public Task<bool> ConfirmLeaveAsync() => ConfirmCloseAsync();
    public Task CopyAsync() => CopyThemeAsync();
    public Task NewAsync() => NewThemeAsync();
    public Task RenameAsync() => RenameThemeAsync();
    public Task ImportAsync() => ImportThemeAsync();
    public Task ExportAsync() => ExportThemeAsync();
    public Task<bool> SelectThemeByIdAsync(string themeId) => LoadThemeAsync(themeId);
    public void Dispose() => Invalidate();
    public Task Undo() => RestoreHistoryAsync(false);
    public Task Redo() => RestoreHistoryAsync(true);

    public void FocusStyle(string stylePath) => SelectCategoryPath(stylePath);

    public bool SelectCategoryPath(string stylePath) => SelectPath(stylePath, objectPick: false);

    public bool FocusObjectStyle(string stylePath) => SelectPath(stylePath, objectPick: true);

    private bool SelectPath(string stylePath, bool objectPick, bool clearSearch = true)
    {
        var parts = stylePath.Split('.');
        return SelectStyle(parts[0], parts[0] == "roads" && parts.Length > 1 ? parts[1] : null,
            parts[0] == "labels" && parts.Length > 1 ? parts[1] : null, clearSearch && !objectPick, objectPick,
            parts.Length > 1 && parts[0] != "labels" && stylePath != "roads.all" ? stylePath : null);
    }

    public async Task<bool> FlushForExportAsync()
    {
        if (_invalidated || _busy) return false;
        _flushingPreviewInputs = true;
        try { if (!FlushInputs()) return false; }
        finally { _flushingPreviewInputs = false; }
        if (!IsEmbedded) return true;
        if (!HasChanges && !_needsPreview && _themeWriteGate.CurrentCount != 0) return true;
        _flushingEmbeddedPreview = true; SetBusy(true);
        try { return await PersistThemeAsync(); }
        finally { _flushingEmbeddedPreview = false; SetBusy(false); }
    }

    internal async Task SynchronizeThemeAsync(string revision)
    {
        if (_invalidated || _busy || _themeWriteGate.CurrentCount == 0 || revision == _settingsRevision) return;
        var previous = _settingsRevision;
        var draft = await _engine.RequestAsync("getThemeDraft", new { documentEpoch = _documentEpoch });
        if (_invalidated || _busy || _themeWriteGate.CurrentCount == 0 || HasUnsavedChanges || previous != _settingsRevision ||
            revision != draft.GetProperty("settingsRevision").GetString()) return;
        LoadDraft(draft);
    }

    public bool FocusStyle(string section, string? roadLevel = null, string? labelType = null)
        => SelectStyle(section, roadLevel, labelType, clearSearch: true);

    private bool SelectStyle(string section, string? roadLevel, string? labelType, bool clearSearch, bool objectPick = false, string? focusPath = null)
    {
        if (_invalidated || _busy || _building || !FlushInputs()) { UpdateNavigationSelection(); return false; }
        if (section != "__basic__" && _working[section] is not JsonObject) return false;
        if (roadLevel == "all") roadLevel = null;
        if (section == "roads" && roadLevel is not null) focusPath = "roads." + roadLevel;
        if (focusPath is not null && !Categories.TryGetProperty(focusPath, out _) && Node(focusPath.Split('.')) is not JsonObject)
            focusPath = null;
        if (section == "labels" && labelType is not null && _working["labels"]?[labelType] is not JsonObject) return false;
        _focusPath = focusPath;
        _section = section; _roadLevel = section == "roads" ? roadLevel : null;
        if (roadLevel is not null) _selectedRoad = roadLevel;
        if (labelType is not null) _labelType = labelType;
        _objectStyle = objectPick;
        if (objectPick)
        {
            // 保留左树的搜索、展开和滚动位置，让下一次主动选中同一项也能触发选择。
            _building = true;
            _navigation.SelectedItem = null;
            _building = false;
        }
        else if (clearSearch && _search.Text.Length > 0)
        {
            _building = true;
            _search.Text = "";
            _building = false;
            RebuildNavigation();
        }
        else UpdateNavigationSelection();
        RebuildFields();
        if (!objectPick) CategorySelected?.Invoke(this, EventArgs.Empty);
        return true;
    }

    private void BuildEmbeddedWorkbench()
    {
        _commands = new Grid();
        _embeddedProperties.Content = _fieldsPanel;
        Name(_themeChoice, UiLanguage.Text("ThemeEditor_Select"), "theme.choice");
        _themeChoice.SelectionChanged += async (_, _) => await SelectThemeAsync();
        _navigationArea.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        _navigationArea.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        _search.Margin = new Thickness(12, 14, 12, 4);
        Name(_search, UiLanguage.Text("ThemeEditorDialog_Layout_BuildWorkbench_2874151BD3"), "theme.search");
        _navigationArea.Children.Add(_search);
        _search.TextChanged += (_, _) =>
        {
            if (_invalidated || _building || !FlushInputs()) return;
            RebuildNavigation(); RebuildFields();
        };
        _navigation.OpenPaneLength = 224;
        _navigation.SizeChanged += (_, _) => _navigation.OpenPaneLength = _navigation.ActualWidth;
        Name(_navigation, UiLanguage.Text("ThemeEditorDialog_Layout_BuildWorkbench_A3041FFF31"), "theme.navigation");
        _navigation.SelectionChanged += (_, args) =>
        {
            if (_building) return;
            if (args.SelectedItem is NavigationViewItem { Tag: string path } && SelectPath(path, objectPick: false, clearSearch: false))
                CloseupRequested?.Invoke(this, EventArgs.Empty);
        };
        Grid.SetRow(_navigation, 1); _navigationArea.Children.Add(_navigation);
        _pageHeader.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        _pageHeader.Children.Add(_sectionTitle);
        _sectionTitle.FontSize = 18;
        Name(_restore, UiLanguage.Text("ThemeEditorDialog_Layout_BuildWorkbench_AC9EA45E9D"), "theme.restore");
        _restore.Click += async (_, _) => await RestoreSectionAsync();
        _sampleSurface = Surface(_samplePanel, "LayerFillColorDefaultBrush", new Thickness(12));
        _sampleSurface.CornerRadius = new CornerRadius(5);
        _navigationArea.Loaded += (_, _) => SchedulePreview();
    }

    private bool InFocusedStyle(string[] path)
    {
        if (_section == "labels" && path.Length > 1 && _working["labels"]?[path[1]] is JsonObject)
            return path[1] == _labelType;
        if (_focusPath is not null)
        {
            var prefix = string.Join('.', path);
            return prefix == _focusPath || _focusPath.StartsWith(prefix + ".") || prefix.StartsWith(_focusPath + ".");
        }
        if (!IsEmbedded || path.Length < 2 || path[0] != "roads") return true;
        return _roadLevel is null ? !IsCategoryRoadGroup(path[1]) : path[1] == _roadLevel;
    }

    private void UpdateNavigationDirtyMarks()
    {
        var saved = JsonNode.Parse(_saved)!.AsObject();
        foreach (var (key, item) in _navItems)
        {
            var parts = key.Split('.');
            bool changed;
            if (key == "__basic__")
                changed = _working.Where(pair => pair.Value is not JsonObject)
                    .Any(pair => !JsonNode.DeepEquals(pair.Value, saved[pair.Key]));
            else if (key == "roads.all")
                changed = _working["roads"]!.AsObject().Where(pair => !IsCategoryRoadGroup(pair.Key))
                    .Any(pair => !JsonNode.DeepEquals(pair.Value, saved["roads"]?[pair.Key]));
            else if (Categories.TryGetProperty(key, out var category))
                changed = category.GetProperty("fields").EnumerateObject().Any(f =>
                {
                    var path = f.Value.GetProperty("path").GetString()!.Split('.');
                    JsonNode? original = saved;
                    foreach (var part in path) original = original?[part];
                    return !JsonNode.DeepEquals(Node(path), original);
                });
            else if (parts.Length == 2)
                changed = !JsonNode.DeepEquals(_working[parts[0]]?[parts[1]], saved[parts[0]]?[parts[1]]);
            else changed = !JsonNode.DeepEquals(_working[key], saved[key]);
            var title = Microsoft.UI.Xaml.Automation.AutomationProperties.GetName(item);
            item.Content = title + (changed ? " ●" : "");
            var hint = changed ? title + " · " + UiLanguage.Text("CityEditor_Unsaved") : title;
            if (parts[0] is not ("__basic__" or "canvas" or "watermark"))
                hint += "\n" + UiLanguage.Text("Sidebar_Locate");
            ToolTipService.SetToolTip(item, hint);
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(item, hint);
        }
    }

    private bool IsCategoryRoadGroup(string key) => Categories.EnumerateObject()
        .Where(g => g.Name.StartsWith("roads.")).Any(g => g.Value.GetProperty("fields").EnumerateObject()
            .Any(f => f.Value.GetProperty("path").GetString()!.StartsWith("roads." + key + ".")));

    private void BuildCategoryPage(JsonElement category)
    {
        var back = new Button { Content = _section == "roads" ? UiLanguage.Text("ThemeEditor_AllRoads") : SectionLabel(_section),
            Style = (Style)Application.Current.Resources["SubtleButtonStyle"] };
        back.Click += (_, _) => SelectCategoryPath(_section);
        _fieldsPanel.Children.Add(back);
        if (_section == "buildings") _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("BuildingCategory_Help"),
            FontSize = 12, TextWrapping = TextWrapping.Wrap });
        var fields = category.GetProperty("fields").EnumerateObject();
        var commonScope = ThemeFieldRow.CommonScope(fields.Select(entry => entry.Value));
        if (commonScope is not null && commonScope != category.GetProperty("label").GetString())
            _fieldsPanel.Children.Add(new TextBlock { Text = commonScope, TextWrapping = TextWrapping.Wrap, FontSize = 12, Opacity = .72 });
        foreach (var field in fields)
        {
            var meta = field.Value;
            var path = meta.GetProperty("path").GetString()!.Split('.');
            var value = Node(path) ?? JsonNode.Parse(meta.GetProperty("value").GetRawText())!;
            if (Matches(value, path)) _fieldsPanel.Children.Add(MakeField(value, path, metadata: meta, showScope: commonScope is null));
        }
    }

    private void BuildFocusedRoadsPage()
    {
        var roads = _working["roads"]!.AsObject();
        foreach (var (key, value) in roads)
        {
            if (value is null || IsCategoryRoadGroup(key) || !Matches(value, ["roads", key])) continue;
            if (key is "opacity") _fieldsPanel.Children.Add(SliderField(value, ["roads", key], Label(["roads", key])));
            else BuildNode(value, ["roads", key], _fieldsPanel);
        }
    }

}
