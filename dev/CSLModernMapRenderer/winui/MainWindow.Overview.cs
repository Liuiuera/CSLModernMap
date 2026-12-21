// 管理主窗口的地图总览显示。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private StackPanel? _overview;
    private ComboBox? _overviewTheme;
    private (string? Id, string? Name, string Group)[]? _overviewThemes;
    private readonly Dictionary<string, TextBlock> _overviewStats = new();
    private bool _updatingOverview;
    private JsonElement? _mapStatistics;

    private Button OverviewCommand(string id, string label, Func<Task>? run = null, string? iconId = null)
    {
        var button = new Button { Content = label, HorizontalAlignment = HorizontalAlignment.Stretch,
            HorizontalContentAlignment = HorizontalAlignment.Left };
        if (iconId is not null)
        {
            var content = new Grid { ColumnSpacing = 8 };
            content.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            content.ColumnDefinitions.Add(new ColumnDefinition());
            content.Children.Add(new Viewbox { Width = 16, Height = 16, Child = RibbonIcons.Create(iconId) });
            var text = new TextBlock { Text = label, TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(text, 1);
            content.Children.Add(text);
            button.Content = content;
            button.HorizontalContentAlignment = HorizontalAlignment.Stretch;
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(button, label);
        }
        button.Click += async (_, _) => await ExecuteCommandAsync(id);
        if (run is not null) RegisterCommand(id, run, true, button);
        else _commands[id].Controls.Add(button);
        return button;
    }

    private static StackPanel OverviewSection(StackPanel parent, string title, bool emphasizeHeader = false)
    {
        var content = new StackPanel { Spacing = 10 };
        parent.Children.Add(WorkspaceSection.Create(title, content, emphasizeHeader: emphasizeHeader));
        return content;
    }

    private void ShowMapOverview()
    {
        ClearLayerPanel(SettingsPanel);
        OverviewButton.Visibility = Visibility.Collapsed;
        if (_overview is null)
        {
            _overview = new StackPanel { Spacing = 16 };
            var map = OverviewSection(_overview, UiLanguage.Text("CityEditor_Theme"));
            _overviewTheme = new ComboBox { Header = UiLanguage.Text("MainWindow_Overview_ShowMapOverview_788DB1CFEC"), HorizontalAlignment = HorizontalAlignment.Stretch };
            _overviewTheme.SelectionChanged += async (_, _) =>
            {
                if (!_updatingOverview && _overviewTheme.SelectedItem is ComboBoxItem item)
                    await RunAsync(() => SetMapThemeAsync((string)item.Tag));
            };
            map.Children.Add(_overviewTheme);
            map.Children.Add(OverviewCommand("style.edit_theme", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_6F1C3CB04A")));
            var stats = OverviewSection(_overview, UiLanguage.Text("MainWindow_Overview_ShowMapOverview_DCC3E7A6FA"));
            foreach (var (key, label, glyph) in new[] { ("name", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_ED84A1665F"), "\uEC06"), ("buildings", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_5B46860A8E"), "\uE80F"), ("road_length", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_BDA7B29CF3"), "\uE816"),
                ("transit_length", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_B553EA09A3"), "\uE806"), ("built_area", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_66ED35BB59"), "\uE822"),
                ("districts", UiLanguage.Text("MainWindow_Overview_ShowMapOverview_BE41515DE2"), "\uE81E") })
            {
                var row = new Grid { ColumnSpacing = 8 };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                var icon = new FontIcon { Glyph = glyph, FontFamily = new FontFamily("Segoe MDL2 Assets"),
                    FontSize = 16, Width = 20, VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(0, 2, 0, 0) };
                Microsoft.UI.Xaml.Automation.AutomationProperties.SetAccessibilityView(icon,
                    Microsoft.UI.Xaml.Automation.Peers.AccessibilityView.Raw);
                row.Children.Add(icon);
                var value = new TextBlock { Text = label + "：—", TextWrapping = TextWrapping.Wrap,
                    VerticalAlignment = VerticalAlignment.Center };
                if (key == "transit_length")
                {
                    var help = UiLanguage.Text("Sidebar_TransitDistance");
                    ToolTipService.SetToolTip(value, help);
                    Microsoft.UI.Xaml.Automation.AutomationProperties.SetHelpText(value, help);
                }
                Grid.SetColumn(value, 1); row.Children.Add(value); stats.Children.Add(row);
                _overviewStats[key] = value; value.Tag = label;
            }
            BuildingListButton.Content = UiLanguage.Text("BuildingList_Open");
            stats.Children.Add(BuildingListButton);
        }
        SettingsPanel.Children.Add(_overview);
        RefreshMapOverview();
        UpdateCommandStates();
    }

    private void RefreshMapOverview(bool forceSelection = false)
    {
        if (_overview is null || !SettingsPanel.Children.Contains(_overview) || _snapshot.ValueKind != JsonValueKind.Object) return;
        if (!forceSelection && HasFocusedField(_overview)) return;
        _updatingOverview = true;
        try
        {
            var themes = _snapshot.GetProperty("themes").EnumerateArray().Select(theme =>
                (Id: theme.GetProperty("id").GetString(), Name: theme.GetProperty("name").GetString(),
                 Group: theme.GetProperty("group").GetString()!));
            if (_overviewThemes is null || !_overviewThemes.SequenceEqual(themes))
            {
                _overviewTheme!.Items.Clear();
                _overviewThemes = themes.ToArray();
                foreach (var group in _overviewThemes.GroupBy(theme => theme.Group).OrderBy(group => ThemeGalleryChoice.GroupOrder(group.Key)))
                {
                    _overviewTheme.Items.Add(new ComboBoxItem { Content = ThemeGalleryChoice.GroupTitle(group.Key), IsEnabled = false });
                    foreach (var theme in group)
                        _overviewTheme.Items.Add(new ComboBoxItem { Content = theme.Name, Tag = theme.Id });
                }
            }
            var selected = _snapshot.GetProperty("theme").GetString();
            if ((_overviewTheme!.SelectedItem as ComboBoxItem)?.Tag as string != selected)
                _overviewTheme.SelectedItem = _overviewTheme.Items.OfType<ComboBoxItem>().FirstOrDefault(item => item.Tag is string id && id == selected);
        }
        finally { _updatingOverview = false; }
        RefreshOverviewStatistics();
    }

    private void RefreshOverviewStatistics()
    {
        if (_overview is null || !SettingsPanel.Children.Contains(_overview) || _snapshot.ValueKind != JsonValueKind.Object) return;
        var info = _snapshot.GetProperty("cityInfo");
        var available = CurrentDocumentAvailable;
        // 统计由引擎算好下发；未装城市时不编数字。
        var stats = _mapStatistics ?? _snapshot.GetProperty("stats");
        var ready = available && stats.GetProperty("available").GetBoolean();
        foreach (var (key, control) in _overviewStats)
        {
            var text = "—";
            if (key == "name" && available)
                text = info.TryGetProperty("name", out var city) && city.GetString() is { Length: > 0 } name ? name : "—";
            else if (ready) text = key switch
            {
                "buildings" => stats.GetProperty("buildings").GetInt32().ToString("N0"),
                "road_length" => (stats.GetProperty("roadMeters").GetDouble() / 1000).ToString("0.0") + " km",
                "transit_length" => (stats.GetProperty("transitMeters").GetDouble() / 1000).ToString("0.0") + " km",
                "built_area" => (stats.GetProperty("builtArea").GetDouble() / 1_000_000).ToString("0.00") + " km²",
                "districts" => stats.GetProperty("districts").GetInt32().ToString("N0"),
                _ => "—",
            };
            control.Text = control.Tag + "：" + text;
        }
    }

    private void ShowInspectorHome()
    {
        if (InspectorEmptyScroll.Content is not null) return;
        InspectorHomeTitle.Text = UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_1CDED5B3FD");
        var home = new StackPanel { Spacing = 12 };
        home.Children.Add(new TextBlock
        {
            Text = UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_F3945D0F03"),
            TextWrapping = TextWrapping.Wrap,
        });
        var explore = OverviewSection(home, UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_98CEB57FD8"));
        explore.Children.Add(OverviewCommand("view.transit", UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_5A85707DE5"), iconId: "view.transit"));
        explore.Children.Add(OverviewCommand("view.metro", UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_FA5D23884E"), iconId: "view.metro"));
        explore.Children.Add(OverviewCommand("map.layer_settings", UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_F2926EB3BB"), () =>
        {
            Ribbon.SelectedTab = _layersTab;
            return Task.CompletedTask;
        }, iconId: "layer.built_area"));
        explore.Children.Add(OverviewCommand("style.edit_theme", UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_74F45217E6"), iconId: "style.edit_theme"));
        home.Children.Add(WorkspaceSection.Create(QualityText("Title"), CreatePreviewQualitySection()));
        var output = OverviewSection(home, UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_FB04ADDB4C"), emphasizeHeader: true);
        var export = OverviewCommand("map.export", UiLanguage.Text("MainWindow_Overview_ShowInspectorHome_76420433F2"));
        export.Style = (Style)Application.Current.Resources["AccentButtonStyle"];
        output.Children.Add(export);
        InspectorEmptyScroll.Content = home;
        RefreshPreviewQualitySection();
        UpdateCommandStates();
    }
}
