// 构建主题编辑器的设置页面。
using System.Globalization;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace CSLModernMapWinUI;

internal sealed partial class ThemeEditorDialog
{
    private void BuildBuildingsPage()
    {
        var buildings = _working["buildings"]!.AsObject();
        foreach (var (key, value) in buildings)
            if (key is not ("category_colors" or "area_lighten") && value is not null && !Hidden(["buildings", key]))
                BuildNode(value, ["buildings", key], _fieldsPanel);
        if (buildings["area_lighten"] is { } amount)
            _fieldsPanel.Children.Add(SliderField(amount, ["buildings", "area_lighten"], Label(["buildings", "area_lighten"])));
        _fieldsPanel.Children.Add(new TextBlock { Text = Label(["buildings", "category_colors"]),
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        foreach (var key in new[] { "BuildingCategory_Help", "BuildingCategory_Basis", "BuildingCategory_Priority" })
            _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text(key),
                TextWrapping = TextWrapping.Wrap, FontSize = 12 });
        foreach (var group in Categories.EnumerateObject().Where(g => g.Name.StartsWith("buildings.")))
        {
            var button = new Button { Content = group.Value.GetProperty("label").GetString(), HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left };
            button.Click += (_, _) => SelectCategoryPath(group.Name);
            _fieldsPanel.Children.Add(button);
        }
    }

    private void BuildBasicPage()
    {
        foreach (var key in new[] { "name", "description" })
            if (_working[key] is { } value && Matches(value, [key])) _fieldsPanel.Children.Add(MakeField(value, [key]));
        foreach (var (key, value) in _working.Where(pair => pair.Value is not JsonObject && pair.Key is not "name" and not "description"))
            if (value is not null && Matches(value, [key])) _fieldsPanel.Children.Add(MakeField(value, [key]));
        if (!IsEmbedded)
        {
            _fieldsPanel.Children.Add(_pairTheme);
            _fieldsPanel.Children.Add(_pairThemeName);
        }
    }
    private void BuildRoadsPage()
    {
        var roads = _working["roads"]!.AsObject();
        if (roads["opacity"] is { } opacity)
            _fieldsPanel.Children.Add(SliderField(opacity, ["roads", "opacity"], Label(["roads", "opacity"])));
        _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRoadsPage_3001DE3658"), FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        var shown = new HashSet<string>();
        foreach (var group in Categories.EnumerateObject().Where(g => g.Name.StartsWith("roads.")))
        {
            var title = group.Value.GetProperty("label").GetString()!;
            var name = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            name.Children.Add(RoadLine(group.Name.Split('.')[1], 34));
            name.Children.Add(new TextBlock { Text = title, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
            var choose = new Button { Content = name, Style = (Style)Application.Current.Resources["SubtleButtonStyle"] };
            choose.Click += (_, _) => SelectCategoryPath(group.Name);
            _fieldsPanel.Children.Add(choose);
            var fields = group.Value.GetProperty("fields").EnumerateObject();
            var commonScope = ThemeFieldRow.CommonScope(fields.Select(entry => entry.Value));
            if (commonScope is not null && commonScope != title)
                _fieldsPanel.Children.Add(new TextBlock { Text = commonScope, FontSize = 12, TextWrapping = TextWrapping.Wrap, Opacity = .72 });
            foreach (var entry in fields)
            {
                var field = entry.Value;
                var key = field.GetProperty("path").GetString()!;
                if (!shown.Add(key)) continue;
                var path = key.Split('.');
                var value = Node(path) ?? JsonNode.Parse(field.GetProperty("value").GetRawText())!;
                _fieldsPanel.Children.Add(MakeField(value, path, metadata: field, showScope: commonScope is null));
            }
        }
        foreach (var (key, value) in roads)
        {
            if (value is null || key == "opacity") continue;
            if (value is not JsonObject group) { BuildNode(value, ["roads", key], _fieldsPanel); continue; }
            var extras = new StackPanel { Spacing = 8 };
            foreach (var (attr, child) in group)
                if (child is not null && !shown.Contains($"roads.{key}.{attr}"))
                    BuildNode(child, ["roads", key, attr], extras);
            AddGroup(Label(["roads", key]), extras, _fieldsPanel, "roads." + key);
        }
    }
    private FrameworkElement RoadLine(string level, double width)
    {
        var line = new Border { Width = width, CornerRadius = new CornerRadius(1), HorizontalAlignment = HorizontalAlignment.Left };
        void Update() => UpdateRoadSample(level, line);
        _sampleUpdates.Add(Update); Update(); return line;
    }

    private double UpdateRoadSample(string level, Border line)
    {
        if (!Categories.TryGetProperty("roads." + level, out var category)) return 0;
        JsonNode Value(string key)
        {
            var field = category.GetProperty("fields").GetProperty(key);
            return Node(field.GetProperty("path").GetString()!.Split('.')) ?? JsonNode.Parse(field.GetProperty("value").GetRawText())!;
        }
        line.Opacity = Numeric(_working["roads"]!["opacity"]!);
        line.Background = BrushFor(Value("fill").GetValue<string>());
        line.BorderBrush = BrushFor(Value("border").GetValue<string>());
        var borderWidth = SizeAt(Value("border_width"), _elementScale);
        var width = SizeAt(Value("line_width"), _elementScale);
        line.Height = width + borderWidth; line.BorderThickness = new Thickness(borderWidth / 2);
        return width;
    }

    private static double SizeAt(JsonNode value, double scale) => Numeric(value) * scale;
    private static double Numeric(JsonNode value) => value.AsValue().TryGetValue<double>(out var number) ? number : value.GetValue<long>();
    private FrameworkElement SliderField(JsonNode value, string[] path, string title)
        => MakeField(value, path, title, slider: true);
    private void BuildTerrainPage()
    {
        var terrain = _working["terrain"]!.AsObject();
        if (terrain["mode"] is { } mode) _fieldsPanel.Children.Add(MakeField(mode, ["terrain", "mode"], Label(["terrain", "mode"])));
        if (terrain["elevation_colors"] is JsonArray ramp)
        {
            _fieldsPanel.Children.Add(RampBand(["terrain", "elevation_colors"]));
            var ends = new Grid(); ends.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) }); ends.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            ends.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildTerrainPage_4C204FB7E5"), FontSize = 12 }); var high = new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildTerrainPage_99A62ED651"), FontSize = 12 }; Grid.SetColumn(high, 1); ends.Children.Add(high); _fieldsPanel.Children.Add(ends);
            BuildRamp(ramp, ["terrain", "elevation_colors"], _fieldsPanel);
        }
        if (terrain["hillshade"] is JsonObject shade)
        {
            if (shade["intensity"] is { } intensity) _fieldsPanel.Children.Add(SliderField(intensity, ["terrain", "hillshade", "intensity"], UiLanguage.Text("ThemeEditorDialog_Pages_BuildTerrainPage_9D46E5EF25")));
            var detail = new StackPanel { Spacing = 10 };
            foreach (var (key, value) in shade)
                if (value is not null && key is not "enabled" and not "intensity" && !Hidden(["terrain", "hillshade", key])) BuildNode(value, ["terrain", "hillshade", key], detail);
            AddGroup(UiLanguage.Text("ThemeEditorDialog_Pages_BuildTerrainPage_DC3967095C"), detail, _fieldsPanel, "terrain.hillshade.detail");
        }
        var other = new StackPanel { Spacing = 10 };
        foreach (var (key, value) in terrain)
            if (value is not null && key is not "mode" and not "elevation_mode" and not "elevation_colors" and not "hillshade" && !Hidden(["terrain", key]))
                BuildNode(value, ["terrain", key], other);
        AddGroup(UiLanguage.Text("ThemeEditorDialog_Pages_BuildTerrainPage_BB3B667B97"), other, _fieldsPanel, "terrain.other");
    }
    private Border RampBand(string[] path)
    {
        var band = new Border { Height = 22, CornerRadius = new CornerRadius(3) };
        Name(band, UiLanguage.Text("ThemeEditorDialog_Pages_RampBand_727FCFB70E"));
        void Update()
        {
            var stops = Node(path)!.AsArray().OfType<JsonObject>().OrderBy(stop => Numeric(stop["threshold"]!)).ToArray();
            if (stops.Length == 0) { band.Background = ResourceBrush("ControlFillColorDefaultBrush"); return; }
            var low = Numeric(stops[0]["threshold"]!); var high = Numeric(stops[^1]["threshold"]!);
            var brush = new LinearGradientBrush { StartPoint = new Windows.Foundation.Point(0, .5), EndPoint = new Windows.Foundation.Point(1, .5) };
            var mode = _working["terrain"]?["mode"]?.GetValue<string>();
            var continuous = mode is "continuous" or "shade";
            for (var i = 0; i < stops.Length; i++)
            {
                var position = high > low ? (Numeric(stops[i]["threshold"]!) - low) / (high - low) : 0;
                if (!continuous && i > 0) brush.GradientStops.Add(new GradientStop { Offset = position, Color = AppearanceControls.ParseColor(stops[i - 1]["color"]!.GetValue<string>()) });
                brush.GradientStops.Add(new GradientStop { Offset = position, Color = AppearanceControls.ParseColor(stops[i]["color"]!.GetValue<string>()) });
            }
            band.Background = brush;
        }
        _sampleUpdates.Add(Update); Update(); return band;
    }
    private void BuildRamp(JsonArray array, string[] path, StackPanel panel)
    {
        var header = new Grid { ColumnSpacing = 8 }; header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(88) }); header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        header.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_034F44D573"), FontSize = 12 }); var color = new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_070A8016FC"), FontSize = 12 }; Grid.SetColumn(color, 1); header.Children.Add(color); panel.Children.Add(header);
        for (var i = 0; i < array.Count; i++)
        {
            var index = i; var stop = array[i]!.AsObject();
            var row = new Grid { ColumnSpacing = 8 };
            foreach (var size in new[] { new GridLength(88), new GridLength(1, GridUnitType.Star), new GridLength(32) }) row.ColumnDefinitions.Add(new ColumnDefinition { Width = size });
            row.Children.Add(MakeField(stop["threshold"]!, path.Append(i.ToString()).Append("threshold").ToArray(), UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_81BE47F750"), showLabel: false));
            var value = MakeField(stop["color"]!, path.Append(i.ToString()).Append("color").ToArray(), UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_859A7D647B"), showLabel: false); Grid.SetColumn(value, 1); row.Children.Add(value);
            var remove = new Button { Content = "×", Width = 32, Padding = new Thickness(0) }; Name(remove, UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_8FF6AC7DDB") + (i + 1));
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(remove, string.Join('.', path) + ".remove." + i);
            remove.Click += (_, _) => { if (!FlushInputs()) return; var next = (JsonArray)Node(path)!.DeepClone(); next.RemoveAt(index); Change(path, next); RebuildFields(); };
            Grid.SetColumn(remove, 2); row.Children.Add(remove); panel.Children.Add(row);
        }
        var add = new Button { Content = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_6972FCEAB2"), Style = (Style)Application.Current.Resources["SubtleButtonStyle"] };
        Name(add, UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_6F12F4E988"), string.Join('.', path) + ".add");
        add.Click += async (_, _) =>
        {
            if (!FlushInputs()) return;
            var height = new TextBox { Header = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_81BE47F750") }; string? color = null;
            var generation = _fieldGeneration;
            var hex = NewColorInput(path, value => color = value);
            var body = new StackPanel { Spacing = 8 }; var message = new TextBlock { TextWrapping = TextWrapping.Wrap }; body.Children.Add(height); body.Children.Add(hex); body.Children.Add(message);
            var dialog = new ContentDialog { XamlRoot = DialogRoot, Title = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_6F12F4E988"), Content = body, PrimaryButtonText = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_7A8A11EAD5"), CloseButtonText = UiLanguage.Text("ThemeEditorDialog_Pages_BuildRamp_2CD0F3BE87") };
            double threshold = 0;
            var thresholdField = Field(path.Append("0").Append("threshold").ToArray());
            var low = thresholdField is { } lo ? lo.GetProperty("low").GetDouble() : -12000;
            var high = thresholdField is { } hi ? hi.GetProperty("high").GetDouble() : 12000;
            dialog.PrimaryButtonClick += (_, args) =>
            { hex.Flush(); if (!double.TryParse(height.Text, out threshold) || !double.IsFinite(threshold) || threshold < low || threshold > high || !hex.IsValid)
                { message.Text = UiLanguage.Format("ThemeEditorDialog_Pages_BuildRamp_C217CD91ED", low, high); args.Cancel = true; } };
            if (await dialog.ShowAsync() == ContentDialogResult.Primary && generation == _fieldGeneration && !_invalidated)
            { var next = (JsonArray)Node(path)!.DeepClone(); next.Add(new JsonObject { ["threshold"] = threshold, ["color"] = color }); Change(path, next); RebuildFields(); }
        };
        panel.Children.Add(add);
    }
    private void BuildLabelsPage()
    {
        var labels = _working["labels"]!.AsObject();
        var available = LabelTypes.Where(type => labels[type.Key] is JsonObject).ToArray();
        if (!available.Any(type => type.Key == _labelType) && available.Length > 0) _labelType = available[0].Key;
        var objects = new Grid { ColumnSpacing = 6, RowSpacing = 6 };
        for (var i = 0; i < 5; i++) objects.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        for (var i = 0; i < available.Length; i++)
        {
            var (key, title) = available[i]; var button = new Microsoft.UI.Xaml.Controls.Primitives.ToggleButton { Content = title, IsChecked = key == _labelType, Padding = new Thickness(8, 4, 8, 4) };
            Name(button, UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_0518365699") + title + UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_1D0FD5F933"), "theme.label." + key);
            button.Click += (_, _) => {
                if (!FlushInputs()) { button.IsChecked = key == _labelType; return; }
                _labelType = key; RebuildFields();
                if (IsEmbedded)
                {
                    CategorySelected?.Invoke(this, EventArgs.Empty);
                    CloseupRequested?.Invoke(this, EventArgs.Empty);
                }
            };
            Grid.SetColumn(button, i); objects.Children.Add(button);
        }
        objects.SizeChanged += (_, _) =>
        {
            var narrow = objects.ActualWidth is > 0 and < 300;
            objects.RowDefinitions.Clear(); objects.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            if (narrow) objects.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            for (var i = 0; i < objects.Children.Count; i++) { Grid.SetColumn((FrameworkElement)objects.Children[i], narrow ? i % 3 : i); Grid.SetRow((FrameworkElement)objects.Children[i], narrow ? i / 3 : 0); }
        };
        _fieldsPanel.Children.Add(objects);
        if (labels[_labelType] is not JsonObject cfg) return;
        var sample = new Image { Stretch = Stretch.Uniform, MaxHeight = 100, HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Center };
        var sampleStatus = new TextBlock { FontSize = 12, TextWrapping = TextWrapping.Wrap };
        var sampleSurface = Surface(sample, "ControlFillColorSecondaryBrush", new Thickness(8)); sampleSurface.MinHeight = 86; sampleSurface.CornerRadius = new CornerRadius(5);
        _fieldsPanel.Children.Add(sampleSurface); _fieldsPanel.Children.Add(sampleStatus);
        _textSample = sample; _textSampleStatus = sampleStatus;
        if (cfg["font"] is { } font) _fieldsPanel.Children.Add(MakeField(font, ["labels", _labelType, "font"], UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_078838DA42")));
        AddPairedFields("size", UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_52826B6A04"), "color", UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_F21EF4ABA5"));
        if (cfg["stroke"] is not null || cfg["stroke_width"] is not null)
        { _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_3CC1BA50ED"), FontWeight = Microsoft.UI.Text.FontWeights.SemiBold }); AddPairedFields("stroke", UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_D86FD32B7C"), "stroke_width", UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_C0AA8919A8")); }
        _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_1EFBE6AAF4"), FontSize = 12, TextWrapping = TextWrapping.Wrap, Opacity = .8 });
        if (_labelType is "building" or "stop")
            _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_858D9AE639"), FontSize = 12, TextWrapping = TextWrapping.Wrap, Opacity = .8 });
        var extra = new StackPanel { Spacing = 10 };
        foreach (var (key, value) in cfg) if (value is not null && key is not "font" and not "size" and not "color" and not "stroke" and not "stroke_width") BuildNode(value, ["labels", _labelType, key], extra);
        foreach (var (key, value) in labels) if (value is not null && !LabelTypes.Any(type => type.Key == key)) BuildNode(value, ["labels", key], extra);
        AddGroup(UiLanguage.Text("ThemeEditorDialog_Pages_BuildLabelsPage_AB402539D4"), extra, _fieldsPanel, "labels.extra");
        void AddPairedFields(string first, string firstTitle, string second, string secondTitle)
        {
            var left = cfg[first] is { } a ? MakeField(a, ["labels", _labelType, first], firstTitle) : null;
            var right = cfg[second] is { } b ? MakeField(b, ["labels", _labelType, second], secondTitle) : null;
            if (left is not null && right is not null) _fieldsPanel.Children.Add(PairRow(left, right));
            else if (left is not null || right is not null) _fieldsPanel.Children.Add((left ?? right)!);
        }
    }
    private void BuildOtherPage()
    {
        if (_working[_section] is not JsonObject section) { BuildNode(_working[_section]!, [_section], _fieldsPanel); return; }
        var common = _section switch
        {
            "satellite" => new[] { "quality", "preset", "intensity" },
            "canvas" => new[] { "background" }, "water" => new[] { "color", "border", "border_width" }, "forest" => new[] { "color", "coverage" },
            "built_area" => new[] { "enabled", "color" }, "buildings" => new[] { "color_mode", "default", "border", "border_width" },
            "zone" => new[] { "border", "border_width", "fill", "fill_alpha" },
            "district" => new[] { "border", "border_width", "fill_alpha", "fill_colors" },
            "railway" => new[] { "line", "dash" }, "traffic" => new[] { "free", "slow", "busy" }, "transports" => new[] { "enabled", "auto_color", "width" },
            "poi_icons" => new[] { "appearance", "icon_size", "name_size", "bg_circle", "bg_circle_size", "font" },
            "watermark" => new[] { "enabled", "position", "content" }, _ => Array.Empty<string>(),
        };
        foreach (var key in common)
        {
            if (section[key] is not { } value || Hidden([_section, key])) continue;
            if (_section == "watermark" && key == "content" && value is JsonObject content)
            {
                _fieldsPanel.Children.Add(new TextBlock { Text = UiLanguage.Text("ThemeEditorDialog_Pages_BuildOtherPage_6A57028967") });
                foreach (var (entry, enabled) in content)
                {
                    if (enabled is not null) BuildNode(enabled, ["watermark", "content", entry], _fieldsPanel);
                }
            }
            else if (value is JsonObject obj) BuildNode(obj, [_section, key], _fieldsPanel);
            else _fieldsPanel.Children.Add(MakeField(value, [_section, key], _section == "railway" ? key == "line" ? UiLanguage.Text("ThemeEditorDialog_Pages_BuildOtherPage_D47A6B6A29") : UiLanguage.Text("ThemeEditorDialog_Pages_BuildOtherPage_FECDADDF86") : null));
        }
        var extra = new StackPanel { Spacing = 10 };
        foreach (var (key, value) in section) if (value is not null && !common.Contains(key)) BuildNode(value, [_section, key], extra);
        AddGroup(_section == "watermark" ? UiLanguage.Text("ThemeEditorDialog_Pages_BuildOtherPage_06CD245060") : UiLanguage.Text("ThemeEditorDialog_Pages_BuildOtherPage_72064D684F"), extra, _fieldsPanel, _section + ".extra");
    }
}
