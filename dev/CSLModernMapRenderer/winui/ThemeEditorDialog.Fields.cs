// 构建主题编辑器的字段控件。
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

internal sealed partial class ThemeEditorDialog
{
    private readonly List<Action> _responsiveUpdates = new();
    private int _fieldGeneration;
    private double _elementScale = 1;
    private string? _inputRecoveryNotice;
    private void NoticeInputRecovery(string message)
    {
        _inputRecoveryNotice = message;
        Notice(message);
    }
    internal void SetElementScale(double value)
    {
        if (_elementScale == value) return;
        _elementScale = value;
        UpdateSamples();
    }
    private JsonElement? Field(string[] path)
    {
        if (_metadata.GetProperty("fields").TryGetProperty(string.Join('.', path), out var field)) return field;
        var wildcard = string.Join('.', path.Select(part => int.TryParse(part, out _) ? "*" : part));
        if (_metadata.GetProperty("fields").TryGetProperty(wildcard, out field)) return field;
        return null;
    }
    private string Label(string[] path)
    {
        return Field(path) is { } field ? field.GetProperty("label").GetString()! : path[^1].Replace('_', ' ');
    }
    private bool Hidden(string[] path)
    {
        if (path is ["poi_icons", "grid_size"]) return true;
        if (path.Length > 1 && path[0] == "terrain" && path[1] == "ground") return true;
        if (Field(path) is { } field && field.TryGetProperty("hidden", out var hidden) && hidden.GetBoolean()) return true;
        if (path[0] == "canvas" && path[^1] is "width" or "height") return true;
        if (path[0] == "buildings" && path.Length > 1 && path[1] is "residential" or "commercial" or "industrial" or "office" or "shadow") return true;
        return path.Length > 2 && path[0] == "terrain" && path[1] == "hillshade" && path[^1] is "mode" or "facet_size_meters" or "facet_jitter";
    }
    private bool MatchesField(string[] path)
    {
        if (Hidden(path)) return false;
        var query = FieldQuery;
        if (query.Length == 0 || SectionLabel(path[0]).Contains(query, StringComparison.OrdinalIgnoreCase)) return true;
        if (path[0] == _section && FocusedCategory is { } group && group.GetProperty("label").GetString()!.Contains(query, StringComparison.OrdinalIgnoreCase)) return true;
        return string.Join('.', path).Contains(query, StringComparison.OrdinalIgnoreCase) || Label(path).Contains(query, StringComparison.OrdinalIgnoreCase);
    }
    private bool Matches(JsonNode node, string[] path)
    {
        if (Hidden(path)) return false;
        if (MatchesField(path)) return true;
        var query = FieldQuery;
        if (node is JsonObject obj) return obj.Any(pair => pair.Value is { } value && Matches(value, path.Append(pair.Key).ToArray()));
        if (node is JsonArray array) return array.Select((value, index) => (value, index)).Any(item => item.value is { } value && Matches(value, path.Append(item.index.ToString()).ToArray()));
        return node.ToJsonString().Contains(query, StringComparison.OrdinalIgnoreCase);
    }
    private bool SectionMatches(string key) => key == "__basic__"
        ? new[] { "name", "description" }.Any(name => _working[name] is { } value && Matches(value, [name])) || SectionLabel(key).Contains(FieldQuery, StringComparison.OrdinalIgnoreCase)
        : _working[key] is { } node && (Matches(node, [key]) || Categories.EnumerateObject().Any(group =>
            group.Name.StartsWith(key + ".") && group.Value.GetProperty("label").GetString()!.Contains(FieldQuery, StringComparison.OrdinalIgnoreCase)));
    private void RebuildFields()
    {
        _fieldGeneration++;
        _building = true; _sampleCancellation?.Cancel(); _sampleRevision++;
        _textSample = null; _textSampleStatus = null;
        _checks.Clear(); _errors.Clear(); _sampleUpdates.Clear(); _responsiveUpdates.Clear(); _fieldsPanel.Children.Clear();
        try
        {
            if (!SectionMatches(_section))
            {
                _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_9CB6C68C5F"), FontSize = 20 });
                var clear = new Button { Content = UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_EE32F25F70") }; clear.Click += (_, _) => _search.Text = "";
                _fieldsPanel.Children.Add(clear); return;
            }
            _sectionTitle.Text = SectionLabel(_section);
            if (IsEmbedded && _section == "roads" && _roadLevel is null) _sectionTitle.Text = UiLanguage.Text("ThemeEditor_AllRoads");
            if (FocusedCategory is { } focused) _sectionTitle.Text = focused.GetProperty("label").GetString();
            _fieldsPanel.Children.Add(_pageHeader);
            if (_section is "__basic__" or "roads")
                _fieldsPanel.Children.Add(new TextBlock { Text = PageDescription(), TextWrapping = TextWrapping.Wrap,
                    FontSize = 12, Opacity = .8 });
            if (IsEmbedded) _fieldsPanel.Children.Add(_sampleSurface);
            ToolTipService.SetToolTip(_restore, FieldQuery.Length == 0 ? UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_AFF535F598") : UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_04016999A1"));
            _restore.Content = FieldQuery.Length == 0 ? UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_AC9EA45E9D") : UiLanguage.Text("ThemeEditorDialog_Fields_RebuildFields_3B5E729BF4");
            if (FocusedCategory is { } category) BuildCategoryPage(category);
            else if (_focusPath is not null && Node(_focusPath.Split('.')) is { } objectGroup)
            {
                var path = _focusPath.Split('.');
                if (path is ["transports", "types", var type] && Field(["transports", "enabled"]) is { } modes)
                {
                    var match = modes.GetProperty("choices").EnumerateArray()
                        .FirstOrDefault(item => item.GetProperty("value").GetString() == type);
                    if (match.ValueKind == JsonValueKind.Object)
                        _sectionTitle.Text = UiLanguage.Format("ObjectInspector_LineStyle", match.GetProperty("label").GetString());
                }
                else if (path is ["transports", "station"])
                    _sectionTitle.Text = UiLanguage.Text("ObjectInspector_StationStyle");
                BuildNode(objectGroup, path, _fieldsPanel);
            }
            else if (_section == "__basic__") BuildBasicPage();
            else if (IsEmbedded && _section == "roads") BuildFocusedRoadsPage();
            else if (FieldQuery.Length > 0 && !SectionLabel(_section).Contains(FieldQuery, StringComparison.OrdinalIgnoreCase))
                BuildNode(_working[_section]!, [_section], _fieldsPanel);
            else if (_section == "roads") BuildRoadsPage();
            else if (_section == "buildings") BuildBuildingsPage();
            else if (_section == "terrain") BuildTerrainPage();
            else if (_section == "labels") BuildLabelsPage();
            else BuildOtherPage();
        }
        finally
        {
            if (IsEmbedded) _fieldsPanel.Children.Add(_restore);
            BuildSamples(); _building = false; UpdateStatus(); UpdateSamples();
        }
    }
    private string PageDescription() => _section switch
    {
        "roads" => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_5986B685A1"),
        "terrain" => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_388AAAEA79"),
        "labels" => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_3F6F438320"),
        "__basic__" => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_7245F659EA"),
        "railway" => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_E4131EFDCA"),

        _ => UiLanguage.Text("ThemeEditorDialog_Fields_PageDescription_8714276423"),
    };
    private void BuildNode(JsonNode node, string[] path, StackPanel panel)
    {
        if (!Matches(node, path)) return;
        if (node is JsonObject obj)
        {
            foreach (var (key, child) in obj)
            {
                if (child is null || Hidden(path.Append(key).ToArray())) continue;
                var childPath = path.Append(key).ToArray();
                if (!Matches(child, childPath)) continue;
                if (child is JsonObject inner)
                {
                    var contents = new StackPanel { Spacing = 10 };
                    BuildNode(inner, childPath, contents); AddGroup(Label(childPath), contents, panel, string.Join('.', childPath));
                }
                else panel.Children.Add(MakeField(child, childPath));
            }
        }
        else panel.Children.Add(MakeField(node, path));
    }
    private void AddGroup(string title, StackPanel contents, StackPanel panel, string key)
    {
        if (contents.Children.Count == 0) return;
        var expanded = FieldQuery.Length > 0 || _expanded.GetValueOrDefault(key, false);
        var expander = WorkspaceSection.Create(title, contents, expanded: expanded);
        expander.Expanding += (_, _) => _expanded[key] = true;
        expander.Collapsed += (_, _) => _expanded[key] = false;
        panel.Children.Add(expander);
    }
    private FrameworkElement MakeField(JsonNode node, string[] path, string? title = null, bool showLabel = true, bool slider = false, JsonElement? metadata = null, bool showScope = true)
    {
        var label = title ?? metadata?.GetProperty("label").GetString() ?? Label(path); var key = string.Join('.', path); var field = metadata ?? Field(path);
        var kind = field is { } info && info.TryGetProperty("kind", out var k) ? k.GetString() : null;
        var panel = new StackPanel { Spacing = 4, HorizontalAlignment = HorizontalAlignment.Stretch };
        var error = (TextBlock)Microsoft.UI.Xaml.Markup.XamlReader.Load("<TextBlock xmlns=\"http://schemas.microsoft.com/winfx/2006/xaml/presentation\" FontSize=\"12\" TextWrapping=\"Wrap\" Visibility=\"Collapsed\" Foreground=\"{ThemeResource SystemFillColorCriticalBrush}\" />");
        void Error(string? message)
        { error.Text = message ?? ""; error.Visibility = message is null ? Visibility.Collapsed : Visibility.Visible;
            if (message is null) _errors.Remove(key); else _errors.Add(key); UpdateStatus(); }
        if (showLabel && node is JsonObject or JsonArray) panel.Children.Add(new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap });
        if (node is JsonObject objectValue)
            BuildNode(objectValue, path, panel);
        else if (node is JsonArray array)
        {
            if (kind == "ramp" || path[^1] is "elevation_colors" or "mountain_colors") BuildRamp(array, path, panel);
            else if (kind == "types" || key == "transports.enabled") BuildTypes(array, path, panel);
            else if (array.All(value => value is JsonValue) || array.Count == 0) BuildList(array, path, panel, kind);
            else
            {
                var input = new TextBox { Text = array.ToJsonString(new JsonSerializerOptions { WriteIndented = true }), AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, MinHeight = 100 };
                var generation = _fieldGeneration;
                var restoring = false;
                Name(input, label + UiLanguage.Text("ThemeEditorDialog_Fields_MakeField_E381B63F7F"), key);
                void Commit()
                {
                    if (_invalidated || _building || generation != _fieldGeneration) return;
                    try
                    {
                        if (JsonNode.Parse(input.Text) is not JsonArray next)
                            throw new JsonException(UiLanguage.Text("ThemeEditorDialog_Fields_MakeField_870D5FE5D4"));
                        Error(null);
                        Change(path, next);
                        if (!IsEmbedded) { _pendingInput = false; UpdateStatus(); }
                    }
                    catch (JsonException exception)
                    {
                        if (IsEmbedded) { Error(exception.Message); return; }
                        restoring = true;
                        try { input.Text = Node(path)!.ToJsonString(new JsonSerializerOptions { WriteIndented = true }); }
                        finally { restoring = false; }
                        Error(null);
                        _pendingInput = false;
                        NoticeInputRecovery(UiLanguage.Format("ThemeEditor_InputRestoredPrevious", label));
                        SchedulePreview();
                    }
                }
                input.LostFocus += (_, _) => Commit(); _checks[key] = Commit; panel.Children.Add(input);
                input.TextChanged += (_, _) => { if (!restoring) InvalidateInputPreview(); };
            }
        }
        else
        {
            var value = JsonSerializer.SerializeToElement(node);
            var generation = _fieldGeneration;
            var definition = field ?? throw new InvalidOperationException($"Missing theme field metadata: {key}");
            var row = new ThemeFieldRow(definition, value, key, label,
                () => !_invalidated && !_building && generation == _fieldGeneration,
                updated => { Change(path, JsonNode.Parse(updated.GetRawText())); return Task.CompletedTask; },
                showLabel, fonts: _metadata.GetProperty("fonts"), inputChanged: InvalidateInputPreview, validation: message =>
                {
                    if (message is null) _errors.Remove(key); else _errors.Add(key);
                    UpdateStatus();
                }, slider: slider, confirmColor: IsEmbedded ? PersistThemeAsync : null, showScope: showScope,
                recoverInvalidInput: IsEmbedded ? null : restored =>
                {
                    NoticeInputRecovery(UiLanguage.Format("ThemeEditor_InputRestored", label, restored.ToString()));
                    SchedulePreview();
                }, inputCommitted: IsEmbedded ? null : () => { _pendingInput = false; UpdateStatus(); });
            panel.Children.Add(row); _checks[key] = row.Flush;
            if (definition.TryGetProperty("pixelLength", out var pixel) && pixel.GetBoolean())
            {
                var actual = new TextBlock { FontSize = 12, TextWrapping = TextWrapping.Wrap };
                void UpdateActual() => actual.Text = UiLanguage.Format("Pixel_Actual", (Numeric(Node(path) ?? node) * _elementScale).ToString("F2"));
                _sampleUpdates.Add(UpdateActual); UpdateActual(); panel.Children.Add(actual);
            }
            if (showLabel && definition.TryGetProperty("hint", out var hint) && !string.IsNullOrEmpty(hint.GetString()))
                panel.Children.Add(new TextBlock { Text = hint.GetString(), FontSize = 12, Opacity = .7, TextWrapping = TextWrapping.Wrap });
        }
        if (key == "satellite.quality" && field is { } qualityField)
            panel.Children.Add(new TextBlock { Text = qualityField.GetProperty("description").GetString(),
                FontSize = 12, Opacity = .7, TextWrapping = TextWrapping.Wrap });
        panel.Children.Add(error); return panel;
    }
    private FrameworkElement PairRow(FrameworkElement first, FrameworkElement second)
    {
        var grid = new Grid { ColumnSpacing = 12, RowSpacing = 8 };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.Children.Add(first); grid.Children.Add(second); Grid.SetColumn(second, 1);
        void Layout()
        {
            var narrow = grid.ActualWidth is > 0 and < 330;
            grid.RowDefinitions.Clear(); grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            if (narrow) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            Grid.SetColumnSpan(first, narrow ? 2 : 1); Grid.SetColumnSpan(second, narrow ? 2 : 1);
            Grid.SetColumn(second, narrow ? 0 : 1); Grid.SetRow(second, narrow ? 1 : 0);
        }
        grid.SizeChanged += (_, _) => Layout(); _responsiveUpdates.Add(Layout); return grid;
    }
    private void BuildTypes(JsonArray array, string[] path, StackPanel panel)
    {
        var choices = Field(path)!.Value.GetProperty("choices");
        var values = array.Select(node => node!.ToJsonString()).ToArray();
        var entries = new List<(CheckBox Check, string Raw)>();
        foreach (var option in choices.EnumerateArray()) Add(option.GetProperty("label").GetString()!, option.GetProperty("value").GetRawText());
        foreach (var value in values.Where(raw => entries.All(entry => entry.Raw != raw))) Add(JsonNode.Parse(value)!.ToString() + UiLanguage.Text("ThemeEditorDialog_Fields_BuildTypes_F2CF29F7F4"), value);
        void Add(string name, string raw)
        {
            var check = new CheckBox { Content = name, IsChecked = values.Contains(raw), FontSize = 14 }; Name(check, name, string.Join('.', path) + "." + JsonNode.Parse(raw));
            entries.Add((check, raw)); panel.Children.Add(check);
            check.Click += (_, _) =>
            {
                var selected = entries.Where(entry => entry.Check.IsChecked == true).Select(entry => entry.Raw).ToHashSet();
                var next = new JsonArray();
                foreach (var current in values.Where(selected.Contains)) next.Add(JsonNode.Parse(current));
                foreach (var current in entries.Select(entry => entry.Raw).Where(raw => selected.Contains(raw) && !values.Contains(raw))) next.Add(JsonNode.Parse(current));
                Change(path, next);
            };
        }
    }
    private void BuildList(JsonArray array, string[] path, StackPanel panel, string? kind)
    {
        for (var i = 0; i < array.Count; i++)
        {
            var index = i; var item = array[i]!;
            var row = new Grid { ColumnSpacing = 8 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            row.Children.Add(MakeField(item, path.Append(i.ToString()).ToArray(), Label(path) + " " + (i + 1), showLabel: false));
            var remove = new Button { Content = "×", Width = 32, Padding = new Thickness(0) }; Name(remove, UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_2F9DAA8289") + Label(path) + " " + (i + 1));
            AutomationProperties.SetAutomationId(remove, string.Join('.', path) + ".remove." + i);
            remove.Click += (_, _) => { if (!FlushInputs()) return; var next = (JsonArray)Node(path)!.DeepClone(); next.RemoveAt(index); Change(path, next); RebuildFields(); };
            Grid.SetColumn(remove, 1); row.Children.Add(remove); panel.Children.Add(row);
        }
        var add = new Button { Content = UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_45CF7C95BF") + Label(path) };
        Name(add, UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_7A8A11EAD5") + Label(path), string.Join('.', path) + ".add");
        add.Click += async (_, _) =>
        {
            if (!FlushInputs()) return;
            var input = new TextBox { Header = kind == "numbers" ? UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_C5500A58E0") : UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_CDA1D55C52") };
            var message = new TextBlock { TextWrapping = TextWrapping.Wrap }; var body = new StackPanel { Spacing = 8 };
            var generation = _fieldGeneration;
            JsonNode? added = null;
            var color = kind == "colors" ? NewColorInput(path, value => added = JsonValue.Create(value)) : null;
            body.Children.Add((UIElement?)color ?? input); body.Children.Add(message);
            var dialog = new ContentDialog { XamlRoot = DialogRoot, Title = UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_7A8A11EAD5") + Label(path), Content = body, PrimaryButtonText = UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_7A8A11EAD5"), CloseButtonText = UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_2CD0F3BE87") };
            dialog.PrimaryButtonClick += (_, args) =>
            {
                if (color is not null) { color.Flush(); args.Cancel = !color.IsValid; }
                else if (kind == "numbers")
                { if (!double.TryParse(input.Text, out var n) || !double.IsFinite(n)) { message.Text = UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_D1E6C6F018"); args.Cancel = true; } else added = JsonValue.Create(n); }
                else added = JsonValue.Create(input.Text);
            };
            if (await dialog.ShowAsync() == ContentDialogResult.Primary && added is not null && generation == _fieldGeneration && !_invalidated)
            { var next = (JsonArray)Node(path)!.DeepClone(); next.Add(added); Change(path, next); RebuildFields(); }
        };
        panel.Children.Add(add);
    }
    private ThemeFieldRow NewColorInput(string[] path, Action<string> set)
    {
        var generation = _fieldGeneration;
        return new ThemeFieldRow(JsonSerializer.SerializeToElement(new { kind = "color" }),
            JsonSerializer.SerializeToElement(""), string.Join('.', path) + ".add.color",
            UiLanguage.Text("ThemeEditorDialog_Fields_BuildList_AA2CA3DEE7"),
            () => !_invalidated && generation == _fieldGeneration,
            value => { set(value.GetString()!); return Task.CompletedTask; });
    }

    private JsonNode? Node(string[] path)
    { JsonNode? value = _working; foreach (var part in path) value = value is JsonArray array ? array[int.Parse(part)] : value?[part]; return value; }
    private void InvalidateInputPreview()
    {
        if (_building || _flushingPreviewInputs || _flushingEmbeddedPreview) return;
        _pendingInput = true;
        CancelPreview(); _sampleCancellation?.Cancel(); _sampleRevision++;
        _previewStatus.Text = UiLanguage.Text("ThemeEditorDialog_Fields_InvalidateInputPreview_F0E4729FC1");
        SchedulePreview();
        UpdateStatus();
    }
}
