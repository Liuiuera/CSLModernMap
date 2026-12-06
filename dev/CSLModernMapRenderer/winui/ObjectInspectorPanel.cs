// 显示对象属性并提供样式编辑入口。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace CSLModernMapWinUI;

// 类型化检查器不把配置键变成可编辑文本框。
internal sealed class ObjectInspectorPanel : StackPanel
{
    private JsonElement _model;
    private readonly Func<string, string, object?, string, Task<JsonElement>> _write;
    private readonly Func<bool> _current;
    private readonly Action<string> _openTheme;
    private readonly Dictionary<string, bool> _expanded;
    private readonly List<Control> _editors = new();
    private readonly TextBlock _status = new() { TextWrapping = TextWrapping.Wrap };
    private bool _syncing, _busy, _available = true;
    private int _renderGeneration;
    internal event Action<JsonElement>? ModelChanged;
    internal JsonElement Model => _model;

    internal ObjectInspectorPanel(JsonElement model,
        Func<string, string, object?, string, Task<JsonElement>> write,
        Func<bool> current, Action<string> openTheme,
        Dictionary<string, bool>? expansionState = null)
    {
        _model = model.Clone(); _write = write; _current = current;
        _openTheme = openTheme;
        _expanded = expansionState ?? new();
        Spacing = 8;
        Render();
    }

    private static TextBlock Note(string value) => new()
    { Text = value, TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true };

    private static TextBlock Caption(string value)
    {
        var text = Note(value);
        ExportDesign.Secondary(text);
        return text;
    }

    private void Status(string message)
    {
        _status.Text = message;
        _status.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
    }

    internal void SetAvailable(bool enabled)
    {
        _available = enabled;
        foreach (var editor in _editors)
            editor.IsEnabled = enabled && !_busy && editor.Tag is not false;
    }

    private void Render()
    {
        _renderGeneration++;
        _syncing = true;
        try
        {
            Children.Clear(); _editors.Clear();
            var history = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            foreach (var (key, label, property) in new[] { ("undoEdit", UiLanguage.Text("ObjectInspectorPanel_Render_926A50B98E"), "canUndo"), ("redoEdit", UiLanguage.Text("ObjectInspectorPanel_Render_03717B6F10"), "canRedo") })
            {
                var available = _model.TryGetProperty(property, out var can) && can.GetBoolean();
                var button = new Button { Content = label, Tag = available, IsEnabled = available };
                button.Click += async (_, _) => await CommitAsync(key, "", null);
                _editors.Add(button); history.Children.Add(button);
            }
            Children.Add(history);
            Status(""); Children.Add(_status);
            foreach (var section in _model.GetProperty("sections").EnumerateArray())
            {
                var key = section.GetProperty("key").GetString()!;
                var body = new StackPanel { Spacing = 8 };
                body.Children.Add(Caption(section.GetProperty("scope").GetString()!));
                if (key == "building_category")
                {
                    body.Children.Add(Caption(UiLanguage.Text("BuildingCategory_Basis")));
                    body.Children.Add(Caption(UiLanguage.Text("BuildingCategory_Priority")));
                }
                var fields = section.GetProperty("fields").EnumerateArray();
                var commonScope = ThemeFieldRow.CommonScope(fields);
                if (commonScope is not null && key == "appearance") body.Children.Add(Caption(commonScope));
                foreach (var field in fields) AddField(body, field, showScope: commonScope is null);
                if (section.TryGetProperty("canReset", out var canReset) && canReset.GetBoolean())
                {
                    var reset = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_A4B438D7DA") };
                    ToolTipService.SetToolTip(reset, UiLanguage.Text("ObjectInspectorPanel_Render_9576B834B5"));
                    _editors.Add(reset);
                    reset.Click += async (_, _) => await CommitAsync("resetFields", key, null);
                    body.Children.Add(reset);
                }
                AddSection(key, section.GetProperty("title").GetString()!, body,
                    section.GetProperty("expanded").GetBoolean(),
                    section.TryGetProperty("qualifier", out var qualifier) ? qualifier.GetString() : null);
            }
            if (_model.GetProperty("sections").GetArrayLength() > 0)
            {
                var complete = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_33A982C362"), HorizontalAlignment = HorizontalAlignment.Stretch };
                complete.Click += (_, _) => { if (_current()) _openTheme(_model.GetProperty("stylePath").GetString()!); };
                Children.Add(complete);
            }
        }
        finally { _syncing = false; }
    }

    private void AddSection(string key, string label, UIElement body, bool expanded, string? qualifier)
    {
        var section = WorkspaceSection.Create(label, body, _expanded.GetValueOrDefault(key, expanded));
        var icon = key switch
        {
            "appearance" when _model.GetProperty("objectType").GetString() == "poi" => "map-pin",
            "appearance" => "palette", "names" => "typography", "visibility" => "eye",
            "layout" => "layout-grid", "building_category" => "building", "fallback" => "color-swatch",
            _ => "adjustments"
        };
        section.Header = SectionHeader(icon, label, secondary: qualifier);
        AutomationProperties.SetName(section, qualifier is null ? label : $"{label} {qualifier}");
        if (key == "building_category") AutomationProperties.SetAutomationId(section, "inspector.buildingCategory");
        section.Expanding += (_, _) => _expanded[key] = true;
        section.Collapsed += (_, _) => _expanded[key] = false;
        Children.Add(section);
    }

    private static Grid SectionHeader(string iconName, string label, string? secondary = null, bool compact = false)
    {
        var header = new Grid { ColumnSpacing = 8 };
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        header.ColumnDefinitions.Add(new ColumnDefinition());
        var icon = (FontIcon)RibbonIcons.Named(iconName);
        icon.FontSize = compact ? 14 : 17;
        header.Children.Add(icon);
        var title = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
        if (compact) ExportDesign.Secondary(title);
        else title.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
        if (secondary is not null)
        {
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var detail = Caption(secondary);
            detail.IsTextSelectionEnabled = false;
            detail.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetColumn(detail, 2);
            header.Children.Add(detail);
        }
        Grid.SetColumn(title, 1);
        header.Children.Add(title);
        return header;
    }

    internal static Expander Disclosure(string icon, string label, UIElement content, int count)
    {
        var section = WorkspaceSection.Create(label, content, false);
        section.Header = SectionHeader(icon, label, count.ToString(), compact: true);
        AutomationProperties.SetName(section, $"{label} ({count})");
        section.MinHeight = 32;
        section.Resources["ExpanderHeaderBackground"] = new SolidColorBrush(Microsoft.UI.Colors.Transparent);
        section.Resources["ExpanderHeaderBorderThickness"] = new Thickness(0);
        return section;
    }

    internal static Grid FactRow(string label, FrameworkElement value)
    {
        var row = new Grid { ColumnSpacing = 10 };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(2, GridUnitType.Star) });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(3, GridUnitType.Star) });
        var caption = Caption(label);
        caption.VerticalAlignment = VerticalAlignment.Center;
        row.Children.Add(caption);
        Grid.SetColumn(value, 1);
        row.Children.Add(value);
        return row;
    }

    internal static StackPanel CreateFacts(JsonElement model, Action clearObject, Action locateObject, Expander? members = null)
    {
        var panel = new StackPanel { Spacing = 8 };
        var identity = new StackPanel { Spacing = 1 };
        identity.Children.Add(new TextBlock { Text = model.GetProperty("title").GetString(), FontSize = 22,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap,
            IsTextSelectionEnabled = true });
        identity.Children.Add(Caption(model.GetProperty("typeLabel").GetString()!));
        panel.Children.Add(identity);
        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        var locate = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_EEF4D23EB3") };
        locate.Click += (_, _) => { locateObject(); };
        var clear = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_74966E20DF") };
        clear.Click += (_, _) => { clearObject(); };
        actions.Children.Add(locate); actions.Children.Add(clear); panel.Children.Add(actions);
        var summary = new StackPanel { Spacing = 3 };
        foreach (var fact in model.GetProperty("summary").EnumerateArray())
        {
            var value = fact.GetProperty("value").GetString()!;
            var label = fact.GetProperty("label").GetString()!;
            var kind = fact.TryGetProperty("kind", out var factKind) ? factKind.GetString() : null;
            if (kind == "category")
            {
                var category = Note(value);
                category.FontWeight = Microsoft.UI.Text.FontWeights.SemiBold;
                summary.Children.Add(FactRow(label, category));
            }
            else if (kind == "color" && value.StartsWith('#'))
                summary.Children.Add(FactRow(label, AppearanceControls.ColorContent(value)));
            else summary.Children.Add(FactRow(label, Note(value)));
        }
        if (summary.Children.Count > 0) panel.Children.Add(summary);
        foreach (var notice in model.GetProperty("notices").EnumerateArray()) panel.Children.Add(Caption(notice.GetString()!));
        if (members is not null) panel.Children.Add(members);
        foreach (var (key, label) in new[] { ("details", "ObjectInspectorPanel_Render_B931CFD44E"), ("technical", "ObjectInspectorPanel_Render_2CCACDED44") })
        {
            var entries = model.GetProperty(key);
            if (entries.GetArrayLength() == 0) continue;
            var body = new StackPanel { Spacing = 6 };
            foreach (var fact in entries.EnumerateArray())
                body.Children.Add(FactRow(fact.GetProperty("label").GetString()!, Note(fact.GetProperty("value").GetString()!)));
            panel.Children.Add(Disclosure(key == "technical" ? "code" : "list-details", UiLanguage.Text(label), body, entries.GetArrayLength()));
        }
        return panel;
    }

    internal async Task RefreshThemeAsync()
    {
        if (_busy || !_current()) return;
        var generation = _renderGeneration;
        var model = await _write("getObjectInspector", "", null, "");
        if (_busy || !_current() || generation != _renderGeneration) return;
        _model = model.Clone();
        Render();
        ModelChanged?.Invoke(_model);
    }

    private async Task CommitAsync(string action, string key, object? value)
    {
        if (_syncing || _busy || !_current()) return;
        _busy = true;
        foreach (var editor in _editors) editor.IsEnabled = false;
        try
        {
            var result = await _write(action, key, value, _model.GetProperty("settingsRevision").GetString()!);
            if (!_current()) return;
            _model = result.Clone(); Render(); ModelChanged?.Invoke(_model);
            Status(UiLanguage.Text("ObjectInspectorPanel_CommitAsync_7A3DBE6E2C"));
        }
        catch (Exception error)
        {
            if (!_current()) return;
            // 冲突后从当前设置刷新，而不是重试过期输入。
            try
            {
                var model = await _write("getObjectInspector", "", null, "");
                if (!_current()) return;
                _model = model.Clone(); Render(); ModelChanged?.Invoke(_model);
            }
            catch { /* 保留最后可读的模型；原始错误已显示。 */ }
            Status(error.Message);
        }
        finally { _busy = false; if (_current()) SetAvailable(_available); }
    }

    private void AddField(StackPanel body, JsonElement field, bool showScope)
    {
        var generation = _renderGeneration;
        var key = field.GetProperty("key").GetString()!;
        var row = new ThemeFieldRow(field, field.GetProperty("value"), key, field.GetProperty("label").GetString()!,
            () => generation == _renderGeneration && _available && !_syncing && !_busy && _current(),
            value => CommitAsync("setField", key, value), fonts: _model.GetProperty("fonts"),
            slider: field.TryGetProperty("unit", out var unit) && unit.GetString() == "%", showScope: showScope);
        row.Tag = field.GetProperty("enabled").GetBoolean();
        row.IsEnabled = row.Tag is true;
        _editors.Add(row); body.Children.Add(row);
    }
}
