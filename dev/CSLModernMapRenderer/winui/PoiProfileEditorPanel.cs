// 编辑不同视图的 POI 显示配置。
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

internal sealed class PoiProfileEditorPanel
{
    private readonly bool _png;
    private readonly List<string> _visibleKeys = new();
    private readonly List<Action> _checks = new();
    private readonly StackPanel _root = new() { Spacing = 12 };
    private JsonObject _baseline, _profile;

    public PoiProfileEditorPanel(bool png, JsonElement profile)
    {
        _png = png;
        _baseline = JsonNode.Parse(profile.GetRawText())!.AsObject();
        _profile = (JsonObject)_baseline.DeepClone();
        Build();
    }

    public FrameworkElement Content => _root;
    public event Action? Changed;
    public bool IsDirty => _visibleKeys.Any(path => !JsonNode.DeepEquals(Read(path, _baseline), Read(path)));

    public JsonObject Changes()
    {
        foreach (var check in _checks) check();
        var changes = new JsonObject();
        foreach (var path in _visibleKeys)
            if (!JsonNode.DeepEquals(Read(path, _baseline), Read(path)))
                changes[path] = Read(path).DeepClone();
        return changes;
    }

    internal static (string Value, string Label)[] DensityChoices =>
    [
        ("extremely_sparse", UiLanguage.Text("PoiDensity_ExtremelySparse")),
        ("very_sparse", UiLanguage.Text("PoiDensity_VerySparse")),
        ("sparse", UiLanguage.Text("PoiProfileEditorPanel_Build_E3521DB829")),
        ("standard", UiLanguage.Text("PoiProfileEditorPanel_Build_6BEA77ACEF")),
        ("dense", UiLanguage.Text("PoiProfileEditorPanel_Build_61AACC9FD8")),
        ("very_dense", UiLanguage.Text("PoiDensity_VeryDense")),
        ("extremely_dense", UiLanguage.Text("PoiDensity_ExtremelyDense")),
    ];

    public void Load(JsonElement profile, bool accepted = true)
    {
        _profile = JsonNode.Parse(profile.GetRawText())!.AsObject();
        if (accepted) _baseline = (JsonObject)_profile.DeepClone();
        _root.Children.Clear(); _visibleKeys.Clear(); _checks.Clear();
        Build();
        Changed?.Invoke();
    }

    private static (string Group, string Title, string Description, Symbol Icon)[] MergeGroups() =>
        [
            ("transit", UiLanguage.Text("PoiProfileEditorPanel_Build_2480389050"), UiLanguage.Text("PoiProfileEditorPanel_Build_9FB9D886FD"), Symbol.Directions),
            ("ordinary", UiLanguage.Text("PoiProfileEditorPanel_Build_9965945D5D"), UiLanguage.Text("PoiProfileEditorPanel_Build_2BDBD22B8E"), Symbol.MapPin),
            ("facility", UiLanguage.Text("PoiProfileEditorPanel_Build_8A16E15823"), UiLanguage.Text("PoiProfileEditorPanel_Build_FFA0A4B20C"), Symbol.Home),
            ("area", UiLanguage.Text("Poi_AreaMerge"), UiLanguage.Text("Poi_AreaMergeDescription"), Symbol.Map),
        ];

    private ComboBox Density()
    {
        var density = new ComboBox { Name = "PoiDensityTier", Header = UiLanguage.Text("PoiProfileEditorPanel_Build_163850E3D5"),
            HorizontalAlignment = HorizontalAlignment.Stretch };
        _visibleKeys.AddRange(["density_enabled", "density_tier"]);
        density.Items.Add(new ComboBoxItem { Tag = "off", Content = UiLanguage.Text("ThemeUpdate_Off") });
        foreach (var (value, label) in DensityChoices) density.Items.Add(new ComboBoxItem { Tag = value, Content = label });
        var selected = Read("density_enabled").GetValue<bool>() ? Read("density_tier").GetValue<string>() : "off";
        density.SelectedItem = density.Items.Cast<ComboBoxItem>().Single(item => (string)item.Tag == selected);
        density.SelectionChanged += (_, _) =>
        {
            if (density.SelectedItem is not ComboBoxItem { Tag: string value }) return;
            Set("density_enabled", value != "off");
            if (value != "off") Set("density_tier", value);
        };
        return density;
    }

    private NumberBox? MergeDistance(string group) => group == "facility" ? null
        : AddNumber($"groups.{group}.distance_m", UiLanguage.Text(group == "transit" ? "Poi_TransitMergeDistance" : "PoiProfileEditorPanel_Build_8CC740C6CC"), 0, 500);

    private void Build()
    {
        if (!_png) { BuildPreview(); return; }
        var master = AddToggle("merge_enabled", UiLanguage.Text("PoiProfileEditorPanel_Build_FBA7C62AC0"));
        var advanced = new StackPanel { Spacing = 10 };
        advanced.Children.Add(master);
        var gated = new List<(CheckBox Toggle, NumberBox? Distance)>();
        foreach (var (group, title, description, _) in MergeGroups())
        {
            var toggle = AddToggle($"groups.{group}.merge_enabled", title);
            var copy = new StackPanel { Spacing = 4 };
            copy.Children.Add(toggle); copy.Children.Add(ExportDesign.Description(description));
            var distance = MergeDistance(group);
            var row = distance is null ? (FrameworkElement)copy : new AppearanceFieldGrid(copy, distance);
            advanced.Children.Add(ExportDesign.Divider(row));
            gated.Add((toggle, distance));
        }
        var density = Density();
        _root.Children.Add(density);
        _root.Children.Add(AddToggle("overlap_avoidance", UiLanguage.Text("PoiProfileEditorPanel_Build_3C5D5EA4AB")));
        _root.Children.Add(AddToggle("png_internal_buildings", UiLanguage.Text("Poi_PngInternalBuildings")));
        var differentNames = AddToggle("allow_different_station_names", UiLanguage.Text("PoiProfileEditorPanel_Build_A2FBF72184"));
        advanced.Children.Add(differentNames);
        _root.Children.Add(WorkspaceSection.Create(UiLanguage.Text("PoiProfileEditorPanel_Build_FBA7C62AC0"), advanced, expanded: false));
        var filters = new StackPanel { Spacing = 8 };
        CheckBox? transitFilter = null;
        foreach (var (group, label) in new[] { ("transit", "MainWindow_Layers_AddPoiVisibilitySettings_F7CCD76BF8"),
                     ("ordinary", "MainWindow_Layers_AddPoiVisibilitySettings_85155A34A5"), ("facility", "ExportWindow_RefreshSnapshotSummary_22CD02F940") })
        {
            var enabled = AddToggle($"distance_filters.{group}.distance_filter_enabled", UiLanguage.Text(label));
            if (group == "transit")
            {
                transitFilter = enabled;
                enabled.Checked += (_, _) => ApplyGates(); enabled.Unchecked += (_, _) => ApplyGates();
            }
            var radius = AddNumber($"distance_filters.{group}.distance_m", UiLanguage.Text("Poi_FilterRadius"), 0, 500);
            radius.IsEnabled = enabled.IsChecked == true;
            enabled.Checked += (_, _) => radius.IsEnabled = true;
            enabled.Unchecked += (_, _) => radius.IsEnabled = false;
            filters.Children.Add(new AppearanceFieldGrid(enabled, radius));
        }
        _root.Children.Add(WorkspaceSection.Create(UiLanguage.Text("Poi_DistanceFilter"), filters, expanded: false));

        void ApplyGates()
        {
            foreach (var (toggle, distance) in gated)
            {
                toggle.IsEnabled = master.IsChecked == true;
                if (distance is not null) distance.IsEnabled = master.IsChecked == true && toggle.IsChecked == true;
            }
            differentNames.IsEnabled = transitFilter?.IsChecked == true ||
                (master.IsChecked == true && gated[0].Toggle.IsChecked == true);
        }
        foreach (var toggle in gated.Select(item => item.Toggle).Append(master))
        {
            toggle.Checked += (_, _) => ApplyGates(); toggle.Unchecked += (_, _) => ApplyGates();
        }
        ApplyGates();
    }

    private void BuildPreview()
    {
        ToggleSwitch Switch(string path)
        {
            _visibleKeys.Add(path);
            var toggle = AppearanceControls.Toggle(null, Read(path).GetValue<bool>());
            toggle.Toggled += (_, _) => Set(path, toggle.IsOn);
            return toggle;
        }
        static Grid NumberRow(NumberBox number, Symbol icon, string? description = null)
        {
            var title = (string)number.Header;
            number.Header = null;
            number.Width = 112;
            return ExportDesign.SettingsRow(title, number, description, icon);
        }
        var density = Density();
        var densityTitle = (string)density.Header;
        density.Header = null;
        _root.Children.Add(ExportDesign.SettingsCard(densityTitle, density, icon: Symbol.Filter));
        _root.Children.Add(ExportDesign.SettingsCard(UiLanguage.Text("PoiProfileEditorPanel_Build_3C5D5EA4AB"),
            Switch("overlap_avoidance"), icon: Symbol.Copy));
        _root.Children.Add(ExportDesign.Card(NumberRow(
            AddNumber("children_min_zoom", UiLanguage.Text("PoiProfileEditorPanel_Build_28D5C72226"), 0, 2, 0.1),
            Symbol.ZoomIn, UiLanguage.Text("PoiProfileEditorPanel_Build_00AB0A0BBD"))));
        var master = Switch("merge_enabled");
        _root.Children.Add(ExportDesign.SettingsCard(UiLanguage.Text("PoiProfileEditorPanel_Build_FBA7C62AC0"), master, icon: Symbol.Link));
        foreach (var (group, title, description, icon) in MergeGroups())
        {
            var groupBody = new StackPanel { Spacing = 8 };
            var toggle = Switch($"groups.{group}.merge_enabled");
            groupBody.Children.Add(ExportDesign.SettingsRow(title, toggle, description, icon));
            var distance = MergeDistance(group);
            if (distance is not null) groupBody.Children.Add(ExportDesign.Divider(NumberRow(distance, Symbol.Zoom), 8));
            ToggleSwitch? names = null;
            if (group == "transit")
            {
                names = Switch("allow_different_station_names");
                groupBody.Children.Add(ExportDesign.Divider(ExportDesign.SettingsRow(
                    UiLanguage.Text("PoiProfileEditorPanel_Build_A2FBF72184"), names, icon: Symbol.Rename), 8));
            }
            _root.Children.Add(ExportDesign.Card(groupBody));
            void Gate()
            {
                toggle.IsEnabled = master.IsOn;
                if (distance is not null) distance.IsEnabled = master.IsOn && toggle.IsOn;
                if (names is not null) names.IsEnabled = master.IsOn && toggle.IsOn;
            }
            master.Toggled += (_, _) => Gate();
            toggle.Toggled += (_, _) => Gate();
            Gate();
        }
    }

    private CheckBox AddToggle(string path, string title)
    {
        _visibleKeys.Add(path);
        var toggle = new CheckBox { Content = new TextBlock { Text = title, TextWrapping = TextWrapping.Wrap },
            IsChecked = Read(path).GetValue<bool>() };
        void Changed(object sender, RoutedEventArgs args)
        {
            Set(path, JsonValue.Create(toggle.IsChecked == true));
        }
        toggle.Checked += Changed; toggle.Unchecked += Changed;
        return toggle;
    }

    private NumberBox AddNumber(string path, string title, double minimum, double maximum, double step = 1)
    {
        _visibleKeys.Add(path);
        var number = new NumberBox { Header = title, Minimum = minimum, Maximum = maximum,
            SmallChange = step, Value = Read(path).GetValue<double>(),
            SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact };
        void CommitNumber()
        {
            if (!double.IsFinite(number.Value) || number.Value < minimum || number.Value > maximum)
                throw new InvalidOperationException(string.Format(UiLanguage.Text("PoiProfileEditorPanel_AddNumber_0BB1EFDA65"),
                    title, minimum, maximum));
            Set(path, JsonValue.Create(number.Value));
        }
        _checks.Add(CommitNumber);
        number.ValueChanged += (_, _) =>
        {
            if (!double.IsFinite(number.Value) || number.Value < minimum || number.Value > maximum) return;
            CommitNumber();
        };
        return number;
    }

    private JsonNode Read(string path, JsonObject? source = null)
    {
        JsonNode node = source ?? _profile;
        foreach (var part in path.Split('.')) node = node[part]!;
        return node;
    }

    private void Set(string path, JsonNode? value)
    {
        var parts = path.Split('.');
        JsonObject node = _profile;
        foreach (var part in parts[..^1]) node = node[part]!.AsObject();
        node[parts[^1]] = value;
        Changed?.Invoke();
    }
}
