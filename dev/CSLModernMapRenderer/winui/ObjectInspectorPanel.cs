// 显示对象属性并提供样式编辑入口。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

// 类型化检查器不把配置键变成可编辑文本框。
internal sealed class ObjectInspectorPanel : StackPanel
{
    private JsonElement _model;
    private readonly Func<string, string, object?, string, Task<JsonElement>> _write;
    private readonly Func<bool> _current;
    private readonly Action<string> _openTheme;
    private readonly List<Control> _editors = new();
    private readonly TextBlock _status = new() { TextWrapping = TextWrapping.Wrap };
    private bool _syncing, _busy, _available = true;
    private int _renderGeneration;
    internal event Action<JsonElement>? ModelChanged;
    private bool IsBuilding => IsBuildingModel(_model);
    private bool HasBuildingCategoryStyle => _model.GetProperty("stylePath").GetString() is { } path &&
        path.StartsWith("buildings.category_colors.", StringComparison.Ordinal) && path != "buildings.category_colors.unclassified";
    internal StackPanel History { get; } = new() { Orientation = Orientation.Horizontal, Spacing = 2 };
    internal bool HasQuickStyle => IsBuilding || _model.GetProperty("quickFields").GetArrayLength() > 0;
    internal string StyleTitle => IsBuilding
        ? HasBuildingCategoryStyle
            ? UiLanguage.Format("BuildingInspector_CategoryStyle", BuildingCategory(_model))
            : UiLanguage.Text("BuildingInspector_GlobalStyle")
        : _model.GetProperty("objectType").GetString() switch
        {
            "railway" => FormatStyleTitle("ObjectInspector_TrackStyle"),
            "transit_line" => FormatStyleTitle("ObjectInspector_LineStyle"),
            "transit_station" => UiLanguage.Text("ObjectInspector_StationStyle"),
            _ => FormatStyleTitle("ObjectInspector_Style"),
        };

    private string FormatStyleTitle(string key) => UiLanguage.Format(key, _model.GetProperty("styleLabel").GetString());

    internal ObjectInspectorPanel(JsonElement model,
        Func<string, string, object?, string, Task<JsonElement>> write,
        Func<bool> current, Action<string> openTheme)
    {
        _model = model.Clone(); _write = write; _current = current;
        _openTheme = openTheme;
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
            Children.Clear(); _editors.Clear(); History.Children.Clear();
            var kind = _model.GetProperty("objectType").GetString();
            foreach (var (key, label, property, icon) in new[]
            {
                ("undoEdit", UiLanguage.Text("ObjectInspectorPanel_Render_926A50B98E"), "canUndo", "arrow-back-up"),
                ("redoEdit", UiLanguage.Text("ObjectInspectorPanel_Render_03717B6F10"), "canRedo", "arrow-forward-up"),
            })
            {
                var available = _model.TryGetProperty(property, out var can) && can.GetBoolean();
                var button = IconButton(icon, label, $"inspector.{kind}.{key}");
                button.Tag = available;
                button.IsEnabled = available;
                button.Click += async (_, _) => await CommitAsync(key, "", null);
                _editors.Add(button); History.Children.Add(button);
            }
            Status("");
            if (IsBuilding) RenderBuildingStyle();
            else RenderObjectStyle(kind!);
            Children.Add(_status);
        }
        finally { _syncing = false; }
    }

    private void RenderBuildingStyle()
    {
        var sections = _model.GetProperty("sections").EnumerateArray();
        var appearance = sections.First(item => item.GetProperty("key").GetString() == "appearance")
            .GetProperty("fields").EnumerateArray().ToDictionary(field => field.GetProperty("key").GetString()!);
        IEnumerable<JsonElement> styleFields = HasBuildingCategoryStyle
            ? sections.First(item => item.GetProperty("key").GetString() == "building_category").GetProperty("fields").EnumerateArray()
            : appearance.Where(field => field.Key is not ("building.border" or "building.border_width")).Select(field => field.Value);
        foreach (var field in styleFields)
            Children.Add(CreateField(field, showScope: false, compact: true));

        var outline = new Grid { ColumnSpacing = 8 };
        outline.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(5, GridUnitType.Star) });
        outline.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(6, GridUnitType.Star) });
        var outlineColor = CreateField(appearance["building.border"], showScope: false, compact: true);
        var outlineWidth = CreateField(appearance["building.border_width"], showScope: false, compact: true);
        outlineColor.VerticalAlignment = outlineWidth.VerticalAlignment = VerticalAlignment.Bottom;
        outline.Children.Add(outlineColor);
        Grid.SetColumn(outlineWidth, 1); outline.Children.Add(outlineWidth);
        var outlineSettings = new StackPanel { Spacing = 4 };
        outlineSettings.Children.Add(Caption(UiLanguage.Text("BuildingInspector_Outline")));
        outlineSettings.Children.Add(outline);
        Children.Add(outlineSettings);

        AddMoreButton("building", UiLanguage.Text("BuildingInspector_More"),
            HasBuildingCategoryStyle ? _model.GetProperty("stylePath").GetString()! : "buildings");
    }

    private void RenderObjectStyle(string kind)
    {
        var path = _model.GetProperty("stylePath").GetString()!;
        var keys = _model.GetProperty("quickFields").EnumerateArray().Select(item => item.GetString()!).ToArray();
        var fields = _model.GetProperty("sections").EnumerateArray()
            .SelectMany(section => section.GetProperty("fields").EnumerateArray())
            .Where(field => keys.Contains(field.GetProperty("key").GetString()))
            .ToDictionary(field => field.GetProperty("key").GetString()!);
        var rows = keys.Select(key => fields[key]).ToArray();
        var commonScope = kind == "road" ? ThemeFieldRow.CommonScope(rows) : null;
        if (commonScope?.Contains(" / ", StringComparison.Ordinal) == true)
            Children.Add(Caption(commonScope));

        for (var i = 0; i < rows.Length; i += 2)
        {
            var left = CreateQuickField(rows[i]);
            if (i + 1 == rows.Length)
            {
                Children.Add(left);
                break;
            }
            var pair = new Grid { ColumnSpacing = 8 };
            pair.ColumnDefinitions.Add(new ColumnDefinition());
            pair.ColumnDefinitions.Add(new ColumnDefinition());
            pair.Children.Add(left);
            var right = CreateQuickField(rows[i + 1]);
            Grid.SetColumn(right, 1); pair.Children.Add(right);
            Children.Add(pair);
        }

        var more = kind switch
        {
            "road" => "ObjectInspector_MoreRoad",
            "railway" => "ObjectInspector_MoreTrack",
            "transit_line" => "ObjectInspector_MoreLine",
            "transit_station" => "ObjectInspector_MoreStation",
            "poi" => "ObjectInspector_MorePoi",
            "water" => "ObjectInspector_MoreWater",
            "district" => "ObjectInspector_MoreDistrict",
            "zone" => "ObjectInspector_MoreZone",
            _ => null,
        };
        if (more is not null) AddMoreButton(kind, UiLanguage.Text(more), path);

        ThemeFieldRow CreateQuickField(JsonElement field)
        {
            var scope = kind == "road" && commonScope is null;
            var label = field.GetProperty("key").GetString() == "line.fallback_color"
                ? UiLanguage.Text("ObjectInspector_LineFallbackColor") : null;
            return CreateField(field, showScope: scope, compact: true, label: label);
        }
    }

    private void AddMoreButton(string kind, string label, string path)
    {
        var more = new Button
        {
            Content = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap },
            HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Left,
        };
        AutomationProperties.SetName(more, label);
        AutomationProperties.SetAutomationId(more, $"inspector.{kind}.more");
        ToolTipService.SetToolTip(more, UiLanguage.Text("ObjectInspectorPanel_Render_33A982C362"));
        more.Click += (_, _) => { if (_current()) _openTheme(path); };
        _editors.Add(more);
        Children.Add(more);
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

    internal static bool IsBuildingModel(JsonElement model) => model.GetProperty("objectType").GetString() == "building";

    private static string? BuildingCategory(JsonElement model) => model.GetProperty("summary").EnumerateArray()
        .Where(fact => fact.GetProperty("kind").GetString() == "category")
        .Select(fact => fact.GetProperty("value").GetString()).FirstOrDefault();

    internal static Button IconButton(string icon, string label, string id)
    {
        var glyph = (FontIcon)RibbonIcons.Named(icon);
        glyph.FontSize = 16;
        var button = new Button { Content = glyph, Width = 28, Height = 28, MinWidth = 0, MinHeight = 0,
            Padding = new Thickness(0), Style = (Style)Application.Current.Resources["SubtleButtonStyle"] };
        ToolTipService.SetToolTip(button, label);
        AutomationProperties.SetName(button, label);
        AutomationProperties.SetAutomationId(button, id);
        return button;
    }

    internal static Grid CreateObjectHeader(JsonElement model, Action clearObject, Action locateObject)
    {
        var header = new Grid { ColumnSpacing = 6 };
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        header.ColumnDefinitions.Add(new ColumnDefinition());
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var kind = model.GetProperty("objectType").GetString();
        var building = kind == "building";
        var icon = building ? BuildingCategoryIcons.Create(model.GetProperty("buildingCategory").GetString(), 19)
            : RibbonIcons.Named(kind switch
            {
                "road" => "road", "railway" => "train", "transit_line" => "route",
                "transit_station" => "bus-stop", "poi" => "map-pin", "water" => "droplet",
                "district" => "map", "zone" => "map-2", _ => "map-pin",
            });
        if (icon is FontIcon glyph) glyph.FontSize = 19;
        icon.VerticalAlignment = VerticalAlignment.Top;
        icon.Margin = new Thickness(0, 2, 0, 0);
        header.Children.Add(icon);
        var identity = new StackPanel { Spacing = 2 };
        var title = new TextBlock { Text = model.GetProperty("title").GetString(), FontSize = 17,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap,
            MaxLines = 2, TextTrimming = TextTrimming.CharacterEllipsis, IsTextSelectionEnabled = true };
        ToolTipService.SetToolTip(title, title.Text);
        identity.Children.Add(title);
        identity.Children.Add(Caption(building ? BuildingCategory(model) ?? model.GetProperty("typeLabel").GetString()!
            : model.GetProperty("subtitle").GetString()!));
        Grid.SetColumn(identity, 1); header.Children.Add(identity);

        var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 2, VerticalAlignment = VerticalAlignment.Top };
        var locate = IconButton("focus-2", UiLanguage.Text("ObjectInspectorPanel_Render_EEF4D23EB3"), $"inspector.{kind}.locate");
        var clear = IconButton("x", UiLanguage.Text("ObjectInspectorPanel_Render_74966E20DF"), $"inspector.{kind}.clear");
        locate.Click += (_, _) => locateObject();
        clear.Click += (_, _) => clearObject();
        actions.Children.Add(locate); actions.Children.Add(clear);
        Grid.SetColumn(actions, 2); header.Children.Add(actions);
        return header;
    }

    internal static StackPanel CreateFacts(JsonElement model)
    {
        var panel = new StackPanel { Spacing = 3 };
        var building = IsBuildingModel(model);
        foreach (var fact in model.GetProperty("summary").EnumerateArray())
        {
            var kind = fact.GetProperty("kind").GetString();
            if (building && kind is not ("height" or "elevation")) continue;
            var value = fact.GetProperty("value").GetString()!;
            var label = fact.GetProperty("label").GetString()!;
            panel.Children.Add(FactRow(label, kind == "color" && value.StartsWith('#')
                ? AppearanceControls.ColorContent(value) : Note(value)));
        }
        if (model.TryGetProperty("areaSquareMeters", out var area))
        {
            var meters = area.GetDouble();
            var value = meters >= 1_000_000 ? $"{meters / 1_000_000:N2} km²" : $"{meters:N0} m²";
            panel.Children.Add(FactRow(UiLanguage.Text("ObjectInspector_Area"), Note(value)));
        }
        if (model.TryGetProperty("shorelineMeters", out var shore))
        {
            var meters = shore.GetDouble();
            var value = meters >= 1_000 ? $"{meters / 1_000:N2} km" : $"{meters:N0} m";
            panel.Children.Add(FactRow(UiLanguage.Text("ObjectInspector_Shoreline"), Note(value)));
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

    private ThemeFieldRow CreateField(JsonElement field, bool showScope, bool compact = false, string? label = null)
    {
        var generation = _renderGeneration;
        var key = field.GetProperty("key").GetString()!;
        var row = new ThemeFieldRow(field, field.GetProperty("value"), key, label ?? field.GetProperty("label").GetString()!,
            () => generation == _renderGeneration && _available && !_syncing && !_busy && _current(),
            value => CommitAsync("setField", key, value), fonts: _model.GetProperty("fonts"),
            slider: !compact && field.TryGetProperty("unit", out var unit) && unit.GetString() == "%", showScope: showScope);
        row.Tag = field.GetProperty("enabled").GetBoolean();
        row.IsEnabled = row.Tag is true;
        _editors.Add(row);
        return row;
    }
}
