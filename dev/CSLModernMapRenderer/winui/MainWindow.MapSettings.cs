// 处理地图设置界面的状态与操作。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private EditorWindow? _mapPoiSettingsWindow;

    private async Task ShowMapPoiSettingsAsync()
    {
        if (_context == "metro") { await ShowMetroSettingsAsync(); return; }
        if (_mapPoiSettingsWindow is { } existing)
        {
            if (_exportWindow is { } export)
            {
                existing.SetOwner(export.OwnerWindow, modal: true);
                await existing.ShowAsync();
            }
            else existing.Activate();
            return;
        }
        if (!_documentEnabled || !_openingEditors.Add("map-poi")) return;
        try
        {
            var artworkEditor = _artworkEditor;
            var generation = _documentGeneration;
            var context = _context;
            var target = context == "map" ? "normal" : context;
            var epoch = _snapshot.GetProperty("documentEpoch").GetInt32();
            var data = await _engine.RequestAsync("getTextIconSettings", new { target });
            bool Current() => !_closing && generation == _documentGeneration && context == _context && artworkEditor == _artworkEditor;
            if (!Current()) return;
            var title = context == "transit" ? UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_5A85707DE5") : UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_A5E8039E52");
            var window = _mapPoiSettingsWindow = new EditorWindow(
                title + " · " + UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4F0C1E4BF0"), "typography", 960, 740, translucent: true,
                owner: _exportWindow?.OwnerWindow ?? this, modal: _exportWindow is not null)
                { ActionsRightAligned = true };
            var original = JsonNode.Parse(data.GetProperty("fields").GetRawText())!.AsObject();
            var fields = (JsonObject)original.DeepClone();
            var visibility = JsonNode.Parse(data.GetProperty("visibility").GetRawText())!.AsObject();
            var textIconsEnabled = data.GetProperty("enabled").GetBoolean();
            var options = new JsonObject();
            var checks = new List<Action>();
            var editableFields = new HashSet<string>();
            var editableOptions = new HashSet<string>();
            var samples = new List<Action>();
            var pages = new List<(string Key, string Title, StackPanel Body)>();
            var selectedPage = "display";
            var status = new TextBlock { TextWrapping = TextWrapping.Wrap };
            var navigation = new ListView { SelectionMode = ListViewSelectionMode.Single };
            var compactNavigation = new ComboBox { HorizontalAlignment = HorizontalAlignment.Stretch,
                PlaceholderText = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4D8D19C70F"), Visibility = Visibility.Collapsed, Margin = new Thickness(0, 0, 0, 12) };
            AutomationProperties.SetName(navigation, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4D8D19C70F"));
            AutomationProperties.SetName(compactNavigation, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4D8D19C70F"));
            var scroll = new ScrollViewer { HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Padding = new Thickness(16, 0, 8, 8) };
            var workspace = new Grid { ColumnSpacing = 12 };
            workspace.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            workspace.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            workspace.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(172) });
            workspace.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            Grid.SetRow(navigation, 1); workspace.Children.Add(navigation);
            Grid.SetColumnSpan(compactNavigation, 2); workspace.Children.Add(compactNavigation);
            Grid.SetRow(scroll, 1); Grid.SetColumn(scroll, 1); workspace.Children.Add(scroll);
            var body = new Grid { RowSpacing = 12 };
            body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            body.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            body.Children.Add(Help(UiLanguage.Text(artworkEditor is null
                ? "MainWindow_MapSettings_ShowMapPoiSettingsAsync_15D45E8CB2" : "CityEditor_ContentScope")));
            Grid.SetRow(workspace, 1); body.Children.Add(workspace);
            Grid.SetRow(status, 2); body.Children.Add(status);

            void UpdateSamples() { foreach (var update in samples) update(); }
            JsonNode OptionValue(string key) => options[key] ?? JsonNode.Parse(data.GetProperty("options").GetProperty(key).GetRawText())!;
            FrameworkElement Field(string key, string label)
            {
                editableFields.Add(key);
                return AppearanceControls.Create(_snapshot.GetProperty("fieldSchema").GetProperty(key),
                    _snapshot.GetProperty("fonts"), fields[key]!, value => { fields[key] = value; UpdateSamples(); },
                    checks, label, compact: true, displayMultiplier: 1);
            }
            FrameworkElement Option(string key, string label)
            {
                editableOptions.Add(key);
                return AppearanceControls.Create(data.GetProperty("optionSchema").GetProperty(key),
                    _snapshot.GetProperty("fonts"), OptionValue(key), value => { options[key] = value; UpdateSamples(); },
                    checks, label, compact: true);
            }
            CheckBox Check(bool value, Action<bool> changed, string name)
            {
                var check = new CheckBox { IsChecked = value, MinWidth = 0,
                    HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
                AutomationProperties.SetName(check, name);
                check.Checked += (_, _) => { changed(true); UpdateSamples(); };
                check.Unchecked += (_, _) => { changed(false); UpdateSamples(); };
                return check;
            }
            CheckBox FieldCheck(string key, string name)
            {
                editableFields.Add(key);
                return Check(fields[key]!.GetValue<bool>(), value => fields[key] = value, name);
            }
            CheckBox OptionCheck(string key, string name)
            {
                editableOptions.Add(key);
                return Check(OptionValue(key).GetValue<bool>(), value => options[key] = value, name);
            }
            void SelectPage(string key)
            {
                var index = pages.FindIndex(page => page.Key == key);
                if (index < 0) return;
                selectedPage = key;
                scroll.Content = pages[index].Body;
                navigation.SelectedIndex = index; compactNavigation.SelectedIndex = index;
                scroll.ChangeView(null, 0, null);
            }
            navigation.SelectionChanged += (_, _) =>
            {
                if (navigation.SelectedItem is ListViewItem item && selectedPage != (string)item.Tag) SelectPage((string)item.Tag);
            };
            compactNavigation.SelectionChanged += (_, _) =>
            {
                if (compactNavigation.SelectedItem is ComboBoxItem item && selectedPage != (string)item.Tag) SelectPage((string)item.Tag);
            };
            void ArrangeWorkspace()
            {
                var narrow = workspace.ActualWidth < 720;
                workspace.ColumnDefinitions[0].Width = new GridLength(narrow ? 0 : 172);
                workspace.ColumnSpacing = narrow ? 0 : 12;
                navigation.Visibility = narrow ? Visibility.Collapsed : Visibility.Visible;
                compactNavigation.Visibility = narrow ? Visibility.Visible : Visibility.Collapsed;
                scroll.Padding = narrow ? new Thickness(0, 0, 8, 8) : new Thickness(16, 0, 8, 8);
            }
            workspace.SizeChanged += (_, _) => ArrangeWorkspace();

            TextIconSample Sample(string kind, Func<(bool Symbol, bool Name)> display, string? name = null, bool useStationNameSize = false)
            {
                var label = kind is "road" or "district";
                var sample = new TextIconSample(kind, name ?? UiLanguage.Text(kind switch
                {
                    "road" => "MainWindow_MapSettings_ShowMapPoiSettingsAsync_A30C326C3B",
                    "district" => "MainWindow_MapSettings_ShowMapPoiSettingsAsync_A96C5858AE",
                    "area" => "MainWindow_MapSettings_ShowMapPoiSettingsAsync_AE4D0CA688",
                    _ => "MainWindow_MapSettings_ShowMapPoiSettingsAsync_C8FB9E0A52",
                }));
                samples.Add(() =>
                {
                    var (symbol, showName) = display();
                    sample.Update(symbol, showName,
                        fields[label ? $"label.font.{kind}" : "poi.font"]!.GetValue<string>(),
                        target == "transit" && (kind == "station" || useStationNameSize) ? OptionValue("station_name_size").GetValue<double>() :
                            fields[label ? $"label.size.{kind}" : "poi.name_size"]!.GetValue<double>(),
                        label ? fields[$"label.color.{kind}"]!.GetValue<string>() : "#344054",
                        fields[label ? $"label.stroke_width.{kind}" : "poi.name_stroke_width"]!.GetValue<double>(),
                        fields[label ? $"label.stroke_color.{kind}" : "poi.name_stroke"]!.GetValue<string>(),
                        kind == "station" ? 12 : fields["poi.size"]!.GetValue<double>(), fields["poi.set"]!.GetValue<string>());
                });
                return sample;
            }

            void AddStyle(StackPanel page, TextIconSample sample, params FrameworkElement[] controls)
            {
                var fieldsPanel = new StackPanel { Spacing = 8 };
                foreach (var control in controls) fieldsPanel.Children.Add(control);
                var example = new StackPanel { Spacing = 6 };
                example.Children.Add(Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_A908E2D419")));
                example.Children.Add(sample);
                example.Children.Add(Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_C60A74FB5E")));
                page.Children.Add(new ResponsiveFieldGrid(430, fieldsPanel, example));
            }

            void Build()
            {
                var previousPage = selectedPage;
                scroll.Content = null; navigation.Items.Clear(); compactNavigation.Items.Clear();
                pages.Clear(); checks.Clear(); samples.Clear(); editableFields.Clear(); editableOptions.Clear();
                status.Text = "";
                StackPanel Page(string key, string label, string heading, string? description = null)
                {
                    var page = new StackPanel { Spacing = 12 };
                    page.Children.Add(ExportDesign.Text(heading, true));
                    if (description is not null) page.Children.Add(Help(description));
                    pages.Add((key, label, page)); return page;
                }
                var display = Page("display", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_DE90186FC6"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_DE90186FC6"));
                ToggleSwitch? master = null;
                if (target == "normal")
                {
                    master = AppearanceControls.Toggle(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_E9439034E1"), textIconsEnabled);
                    master.Toggled += (_, _) => { textIconsEnabled = master.IsOn; UpdateSamples(); };
                    display.Children.Add(new ResponsiveFieldGrid(430, WithIcon("typography", master,
                        Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_106F7928FF"))),
                        Sample("road", () => (false, textIconsEnabled))));
                }
                var table = new Grid { RowSpacing = 8, ColumnSpacing = 8 };
                table.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                table.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(64) });
                table.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(48) });
                table.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(56) });
                table.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(152) });
                table.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                foreach (var (column, label) in new[] { (0, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_A15E0EC6D5")), (1, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_CCF2142845")), (2, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_D44E9B3D3B")) })
                {
                    var heading = Help(label); Grid.SetColumn(heading, column);
                    if (column != 0) heading.HorizontalAlignment = HorizontalAlignment.Center;
                    table.Children.Add(heading);
                }
                var sampleHeading = Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_A908E2D419"));
                Grid.SetColumn(sampleHeading, 4); table.Children.Add(sampleHeading);
                var gates = new List<(CheckBox? Icon, CheckBox? Name, bool Attached)>();
                var tableSamples = new List<(int Row, TextIconSample Sample)>();
                table.SizeChanged += (_, _) =>
                {
                    var narrow = table.ActualWidth < 530;
                    table.ColumnDefinitions[4].Width = new GridLength(narrow ? 0 : 152);
                    sampleHeading.Visibility = narrow ? Visibility.Collapsed : Visibility.Visible;
                    foreach (var (row, sample) in tableSamples)
                    {
                        Grid.SetColumn(sample, narrow ? 0 : 4);
                        Grid.SetColumnSpan(sample, narrow ? 4 : 1);
                        Grid.SetRow(sample, narrow ? row + 1 : row);
                    }
                };
                void Row(string kind, string glyph, string label, string description, CheckBox? icon, CheckBox? name, string? stylePage = null, bool attached = false)
                {
                    var row = table.RowDefinitions.Count;
                    table.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    table.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
                    var copy = WithIcon(glyph, ExportDesign.Text(label), Help(description));
                    Grid.SetRow(copy, row); table.Children.Add(copy);
                    foreach (var (column, toggle) in new[] { (1, icon), (2, name) })
                    {
                        FrameworkElement cell = toggle is null ? new TextBlock { Text = "—", HorizontalAlignment = HorizontalAlignment.Center } : toggle;
                        Grid.SetRow(cell, row); Grid.SetColumn(cell, column); table.Children.Add(cell);
                    }
                    if (stylePage is not null)
                    {
                        var style = new Button { Content = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_C8FFBDF157"), MinWidth = 0, Padding = new Thickness(4, 6, 4, 6),
                            HorizontalAlignment = HorizontalAlignment.Center };
                        AutomationProperties.SetName(style, label + " · " + UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_C8FFBDF157"));
                        style.Click += async (_, _) =>
                        {
                            if (artworkEditor is null) { SelectPage(stylePage); return; }
                            style.IsEnabled = false;
                            try
                            {
                                if (!await ApplySettingsAsync() || !Current()) return;
                                if (stylePage is "road" or "district") artworkEditor.FocusStyle("labels", labelType: stylePage);
                                else artworkEditor.FocusStyle(stylePage == "poi" ? "poi_icons" : "transports");
                                ShowArtworkProperties(); Activate();
                            }
                            finally { style.IsEnabled = true; }
                        };
                        Grid.SetRow(style, row); Grid.SetColumn(style, 3); table.Children.Add(style);
                    }
                    gates.Add((icon, name, attached));
                    var sample = Sample(kind, () =>
                    {
                        var symbol = icon?.IsChecked == true || kind == "station" && artworkEditor is not null;
                        var showName = name?.IsChecked == true && (attached ? symbol : kind == "station" || textIconsEnabled);
                        return (symbol, showName);
                    }, kind is "road" or "district" or "ordinary" or "area" ? null : label);
                    tableSamples.Add((row, sample));
                    Grid.SetRow(sample, row); Grid.SetColumn(sample, 4); table.Children.Add(sample);
                }
                if (target == "normal")
                {
                    Row("road", "road", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_8C919EE4A4"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_03646B63FA"), null, FieldCheck("label.roads", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_8C919EE4A4")), "road");
                    Row("district", "map-2", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_5939962905"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_9343017EBD"), null, FieldCheck("label.districts", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_5939962905")), "district");
                }
                foreach (var (group, glyph, label, description) in new[]
                {
                    ("transit", "bus", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_F7CCD76BF8"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_AAE29EF00E")),
                    ("facility", "building-hospital", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_C07A256175"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_20F4B27E8B")),
                    ("ordinary", "map-pin", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_85155A34A5"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_385A7FE267")),
                    ("area", "trees", UiLanguage.Text("Poi_Area"), UiLanguage.Text("Poi_AreaDescription")),
                })
                {
                    if (target != "normal" && group == "area") continue;
                    if (target == "transit" && group == "transit") continue;
                    Row(group, glyph, label, description,
                        Check(visibility["icons"]![group]!.GetValue<bool>(), value => visibility["icons"]![group] = value, label),
                        Check(visibility["names"]![group]!.GetValue<bool>(), value => visibility["names"]![group] = value, label + UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_D44E9B3D3B")), "poi", attached: true);
                }
                if (target != "normal")
                    Row("transit", "bus", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_F7CCD76BF8"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_AAE29EF00E"), OptionCheck("facilities_enabled", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4C2772DFEA")),
                        null,
                        target == "transit" ? "poi" : null, attached: true);
                if (artworkEditor is not null)
                    Row("station", "route", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_BFBFD61DB2"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_788576AD8B"),
                        null, null, "transports");
                else
                    Row("station", "route", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_BFBFD61DB2"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_788576AD8B"),
                        target == "normal" ? FieldCheck("transport.stations", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_53E88DD68F")) : OptionCheck("stations", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_53E88DD68F")),
                        target == "normal" ? FieldCheck("transport.station_names", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_B57E2D89DD")) : null);
                display.Children.Add(table);
                if (target == "transit")
                {
                    editableOptions.Add("station_name_placement");
                    var placement = new ComboBox { Header = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_CF2382056B"), HorizontalAlignment = HorizontalAlignment.Stretch };
                    foreach (var (value, label) in new[] { ("hidden", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_145219E726")), ("station", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_66E80E45EF")), ("icon", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_0A6C1B2384")) })
                    {
                        var item = new ComboBoxItem { Content = label, Tag = value };
                        placement.Items.Add(item);
                        if (OptionValue("station_name_placement").GetValue<string>() == value) placement.SelectedItem = item;
                    }
                    placement.SelectionChanged += (_, _) =>
                    {
                        if (placement.SelectedItem is not ComboBoxItem item) return;
                        options["station_name_placement"] = (string)item.Tag;
                        UpdateSamples();
                    };
                    var stationName = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_53E88DD68F");
                    string Placement() => OptionValue("station_name_placement").GetValue<string>();
                    var stationSample = Sample("station", () => (true, Placement() == "station"), stationName);
                    var facilitySample = Sample("transit", () => (true, Placement() == "icon"), stationName, useStationNameSize: true);
                    var placementSample = new Grid();
                    placementSample.Children.Add(stationSample); placementSample.Children.Add(facilitySample);
                    samples.Add(() =>
                    {
                        stationSample.Visibility = Placement() == "icon" ? Visibility.Collapsed : Visibility.Visible;
                        facilitySample.Visibility = Placement() == "icon" ? Visibility.Visible : Visibility.Collapsed;
                    });
                    var placementFields = new StackPanel { Spacing = 8 };
                    placementFields.Children.Add(WithIcon("route", placement));
                    placementFields.Children.Add(WithIcon("text-size", Option("station_name_size", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_C31627B8E1")),
                        Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4BA9B35503"))));
                    display.Children.Add(new ResponsiveFieldGrid(430, placementFields, placementSample));
                }
                Control? roadSource = null;
                Control? buildingSource = null;
                if (target == "normal")
                {
                    roadSource = (Control)Field("road.game_names", UiLanguage.Text("TextIcons_RoadGameNames"));
                    display.Children.Add(new ResponsiveFieldGrid(430, WithIcon("road", roadSource),
                        Sample("road", () => (false, textIconsEnabled && fields["label.roads"]!.GetValue<bool>() &&
                            fields["road.game_names"]!.GetValue<bool>()))));
                }
                display.Children.Add(Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_76D41E4EC7")));
                buildingSource = (Control)Field("poi.game_names", UiLanguage.Text("TextIcons_BuildingGameNames"));
                display.Children.Add(new ResponsiveFieldGrid(430, WithIcon("building", buildingSource,
                    Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_895C96E443"))),
                    Sample("ordinary", () => (true, fields["poi.game_names"]!.GetValue<bool>()))));
                void ApplyDisplayGates()
                {
                    var enabled = target != "normal" || textIconsEnabled;
                    foreach (var (icon, name, attached) in gates)
                    {
                        if (icon is not null) icon.IsEnabled = true;
                        if (name is not null) name.IsEnabled = attached ? icon!.IsChecked == true : enabled;
                    }
                    if (roadSource is not null) roadSource.IsEnabled = enabled;
                    if (buildingSource is not null) buildingSource.IsEnabled = enabled;
                }
                foreach (var (icon, _, attached) in gates)
                    if (attached && icon is not null)
                    {
                        icon.Checked += (_, _) => ApplyDisplayGates(); icon.Unchecked += (_, _) => ApplyDisplayGates();
                    }
                if (master is not null) master.Toggled += (_, _) => ApplyDisplayGates();
                ApplyDisplayGates();

                if (artworkEditor is null)
                {
                    if (target == "normal")
                        foreach (var (kind, label) in new[] { ("road", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_8C919EE4A4")), ("district", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_5939962905")) })
                        {
                            var page = Page(kind, label, label, UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_DEA33AAC15"));
                            AddStyle(page, Sample(kind, () => (false, true)),
                                WithIcon("typography", Field($"label.font.{kind}", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_078838DA42"))),
                                WithIcon("text-size", Field($"label.size.{kind}", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_F9CCBFE15E"))),
                                WithIcon("palette", Field($"label.color.{kind}", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_F21EF4ABA5"))),
                                WithIcon("border-outer", Field($"label.stroke_width.{kind}", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_A0DF88327C"))),
                                WithIcon("color-swatch", Field($"label.stroke_color.{kind}", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_D86FD32B7C"))));
                        }
                    var poiPage = Page("poi", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_9AB9CE990C"), UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_9AB9CE990C"),
                        UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_AB9506AB75"));
                    AddStyle(poiPage, Sample("ordinary", () => (true, true)),
                        WithIcon("map-pin", Field("poi.set", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_2BCCB49F29"))),
                        WithIcon("arrows-maximize", Field("poi.size", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_CC7213031E"))),
                        WithIcon("typography", Field("poi.font", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_6882633176"))),
                        WithIcon("text-size", Field("poi.name_size", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_F9CCBFE15E"))),
                        WithIcon("color-swatch", Field("poi.name_stroke", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_D86FD32B7C"))),
                        WithIcon("border-outer", Field("poi.name_stroke_width", UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_8373A5D587"))));
                    if (target == "transit")
                        poiPage.Children.Add(Help(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_5B818B9F10")));
                }
                foreach (var page in pages)
                {
                    var glyph = page.Key switch { "road" => "road", "district" => "map-2", "poi" => "map-pin", _ => "list-details" };
                    var item = new ListViewItem { Content = WithIcon(glyph, ExportDesign.Text(page.Title)), Tag = page.Key };
                    var compactItem = new ComboBoxItem { Content = WithIcon(glyph, ExportDesign.Text(page.Title)), Tag = page.Key };
                    AutomationProperties.SetName(item, page.Title); AutomationProperties.SetName(compactItem, page.Title);
                    navigation.Items.Add(item); compactNavigation.Items.Add(compactItem);
                }
                UpdateSamples();
                SelectPage(pages.Any(page => page.Key == previousPage) ? previousPage : "display");
                ArrangeWorkspace();
            }

            Build(); window.SetBody(body);
            window.AddAction(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_BA2E93E730"), () =>
            {
                foreach (var key in editableFields) fields[key] = JsonNode.Parse(data.GetProperty("defaults").GetProperty(key).GetRawText());
                foreach (var key in editableOptions) options[key] = JsonNode.Parse(data.GetProperty("optionDefaults").GetProperty(key).GetRawText());
                visibility = JsonNode.Parse(data.GetProperty("visibilityDefaults").GetRawText())!.AsObject();
                if (target == "normal") textIconsEnabled = true;
                Build(); return Task.CompletedTask;
            });
            window.AddAction(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_2CD0F3BE87"), () => window.RequestCloseAsync());
            async Task<bool> ApplySettingsAsync()
            {
                if (!Current()) { status.Text = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_316B8B9770"); return false; }
                try
                {
                    window.CommitFocusedInput();
                    foreach (var check in checks) check();
                    var edits = new JsonObject();
                    foreach (var key in editableFields)
                        if (!JsonNode.DeepEquals(fields[key], original[key])) edits[key] = fields[key]?.DeepClone();
                    await _engine.RequestAsync("setTextIconSettings", new { target, enabled = textIconsEnabled, theme = data.GetProperty("theme").GetString(),
                        fields = edits,
                        visibility, options, documentEpoch = epoch });
                    await RefreshLivePreviewAsync(); await ApplyContextAsync();
                    await RefreshSnapshotAsync();
                    await window.RequestCloseAsync();
                    return true;
                }
                catch (Exception error) { status.Text = UiLanguage.Text("Failure_Operation"); SetError(error); return false; }
            }
            var apply = window.AddAction(UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_63C73C4730"), async () => { await ApplySettingsAsync(); });
            apply.Style = (Style)Application.Current.Resources["AccentButtonStyle"];
            try { await window.ShowAsync(); }
            finally { if (_mapPoiSettingsWindow == window) _mapPoiSettingsWindow = null; }
        }
        finally { _openingEditors.Remove("map-poi"); }

        static TextBlock Help(string text)
        {
            var copy = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap };
            ExportDesign.Secondary(copy); return copy;
        }
        static Grid WithIcon(string glyph, FrameworkElement control, TextBlock? description = null)
        {
            var row = new Grid { ColumnSpacing = 8 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(22) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            var icon = RibbonIcons.Named(glyph);
            AutomationProperties.SetAccessibilityView(icon, AccessibilityView.Raw);
            icon.VerticalAlignment = VerticalAlignment.Top;
            icon.Margin = new Thickness(0, 3, 0, 0);
            row.Children.Add(icon);
            FrameworkElement content = control;
            if (description is not null)
            {
                var stack = new StackPanel { Spacing = 2 };
                stack.Children.Add(control); stack.Children.Add(description); content = stack;
            }
            Grid.SetColumn(content, 1); row.Children.Add(content);
            return row;
        }
    }
}
