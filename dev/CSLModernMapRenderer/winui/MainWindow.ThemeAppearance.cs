using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using RibbonSpace.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private readonly MenuFlyoutItem _themeAppearanceMenu = new() { IsEnabled = false };
    private readonly List<RibbonButton> _themeAppearanceButtons = new();
    private bool _lastWindowDark, _appearancePending, _appearanceDialog;

    private readonly Dictionary<string, Action<ThemeGalleryChoice>> _pendingAppearancePreviews = new();

    private bool WindowDark => Root.ActualTheme == ElementTheme.Dark;

    private async Task HandleWindowAppearanceAsync()
    {
        _appearancePending = true;
        try
        {
            while (!_closing && _lastWindowDark != WindowDark)
            {
                // 待当前编辑或弹窗结束，按最终外观处理。
                await Task.Delay(350);
                if (_closing || _engineUnavailable) return;
                if (_appearanceDialog || _loadingDocument || _engineBusy || _mapTask.Active || _pendingFieldWrites > 0 || _themeEditor is not null ||
                    _artworkEditor is not null || Root.XamlRoot is null || _snapshot.ValueKind != JsonValueKind.Object ||
                    VisualTreeHelper.GetOpenPopupsForXamlRoot(Root.XamlRoot).Count != 0) continue;
                var dark = WindowDark;
                if (_lastWindowDark == dark) return;
                var generation = _documentGeneration;
                var theme = _snapshot.GetProperty("theme").GetString()!;
                var target = await ResolveAppearanceAsync(theme, "system", Root.XamlRoot, _engineDocumentEpoch);
                if (_closing || dark != WindowDark || generation != _documentGeneration ||
                    theme != _snapshot.GetProperty("theme").GetString()) continue;
                _lastWindowDark = dark;
                if (theme != target) await SetMapThemeAsync(target, resolved: true);
            }
        }
        finally { _appearancePending = false; }
    }

    internal async Task<string> ResolveAppearanceAsync(string theme, string reason, XamlRoot root, int documentEpoch)
    {
        var dark = WindowDark;
        var result = await _engine.RequestAsync("resolveThemeAppearance", new { theme, reason, dark, documentEpoch });
        if (_closing || documentEpoch != _engineDocumentEpoch || dark != WindowDark || _appearanceDialog) return theme;
        if (!result.TryGetProperty("options", out var options)) return result.GetProperty("theme").GetString()!;
        string Text(string key) => result.GetProperty(key).GetString()!;
        var remember = new CheckBox { Content = Text("remember") };
        var content = new StackPanel { Spacing = 12, MinWidth = 320 };
        content.Children.Add(new TextBlock { Text = Text("message"), TextWrapping = TextWrapping.Wrap });
        var previews = new Grid { ColumnSpacing = 12 };
        for (int i = 0; i < options.GetArrayLength(); ++i)
        {
            var choice = new ThemeGalleryChoice(ThemeGalleryItem.Read(options[i]));
            var card = new StackPanel { Spacing = 6 };
            var caption = choice.GalleryName + " · " + options[i].GetProperty("mode").GetString();
            var thumbnail = new Border { Height = 88, CornerRadius = new CornerRadius(6) };
            void Unavailable() => thumbnail.Child = new TextBlock { Text = Text("unavailable"),
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center };
            async void Display(ThemeGalleryChoice entry)
            {
                var image = new Image { Stretch = Stretch.UniformToFill, Tag = entry.Id };
                image.ImageFailed += (_, _) => Unavailable();
                image.Source = entry.Preview;
                thumbnail.Child = image;
                if (entry.VectorPreviewError is { } loading && await loading is not null && thumbnail.Child == image)
                    Unavailable();
            }
            if (choice.Preview is null)
            {
                Unavailable();
                _pendingAppearancePreviews[choice.Id] = Display;
            }
            else Display(choice);
            card.Children.Add(thumbnail);
            card.Children.Add(new TextBlock { Text = caption, TextWrapping = TextWrapping.Wrap,
                TextAlignment = TextAlignment.Center, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
            previews.ColumnDefinitions.Add(new ColumnDefinition());
            Grid.SetColumn(card, i);
            previews.Children.Add(card);
        }
        content.Children.Add(previews);
        content.Children.Add(remember);
        var dialog = new ContentDialog { XamlRoot = root, RequestedTheme = Root.ActualTheme,
            Title = Text("title"), Content = content, DefaultButton = ContentDialogButton.Primary,
            PrimaryButtonText = options[0].GetProperty("button").GetString(),
            SecondaryButtonText = options[1].GetProperty("button").GetString() };
        _appearanceDialog = true;
        try
        {
            var answer = await dialog.ShowAsync();
            if (answer == ContentDialogResult.None || _closing || documentEpoch != _engineDocumentEpoch || dark != WindowDark)
                return theme;
            var selected = options[answer == ContentDialogResult.Primary ? 0 : 1];
            if (remember.IsChecked == true)
                await _engine.RequestAsync("setThemeAppearance", new Dictionary<string, object> {
                    ["documentEpoch"] = documentEpoch, [reason] = selected.GetProperty("preference").GetString()! });
            return selected.GetProperty("id").GetString()!;
        }
        finally
        {
            _pendingAppearancePreviews.Clear();
            _appearanceDialog = false;
        }
    }

    private async Task ShowThemeAppearanceAsync()
    {
        if (_appearanceDialog || _closing) return;
        _appearanceDialog = true;
        try
        {
            int documentEpoch = _engineDocumentEpoch;
            var state = await _engine.RequestAsync("getThemeAppearance");
            if (_closing || documentEpoch != _engineDocumentEpoch) return;
            string Text(string key) => state.GetProperty("labels").GetProperty(key).GetString()!;
            var panel = new StackPanel { Spacing = 12, MinWidth = 310 };
            RadioButton[] Policy(string key, params string[] actions)
            {
                var group = new StackPanel { Spacing = 2 };
                group.Children.Add(new TextBlock { Text = Text(key), TextWrapping = TextWrapping.Wrap,
                    FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
                var buttons = actions.Select(action => new RadioButton {
                    Content = new TextBlock { Text = Text(key + "_" + action), TextWrapping = TextWrapping.Wrap },
                    GroupName = key, Tag = action, IsChecked = action == state.GetProperty(key).GetString()
                }).ToArray();
                foreach (var button in buttons) group.Children.Add(button);
                panel.Children.Add(group);
                return buttons;
            }
            static string ActionOf(RadioButton[] group) => (string)group.Single(item => item.IsChecked == true).Tag;
            var system = Policy("system", "ask", "switch", "keep");
            var manual = Policy("manual", "ask", "keep", "switch");
            var sync = new ToggleSwitch { IsOn = state.GetProperty("sync").GetBoolean(),
                OnContent = "", OffContent = "", MinWidth = 0, HorizontalAlignment = HorizontalAlignment.Right };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(sync, Text("sync"));
            var syncRow = new Grid { ColumnSpacing = 10 };
            syncRow.ColumnDefinitions.Add(new ColumnDefinition());
            syncRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            syncRow.Children.Add(new TextBlock { Text = Text("sync"), TextWrapping = TextWrapping.Wrap,
                VerticalAlignment = VerticalAlignment.Center, FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
            Grid.SetColumn(sync, 1);
            syncRow.Children.Add(sync);
            panel.Children.Add(syncRow);
            panel.Children.Add(new TextBlock { Text = Text("hint"), TextWrapping = TextWrapping.Wrap, FontSize = 12 });
            ComboBox Choices(string header, string selected, IEnumerable<(string Key, string Name)> choices)
            {
                var box = new ComboBox { Header = header, HorizontalAlignment = HorizontalAlignment.Stretch };
                foreach (var (key, name) in choices)
                {
                    var item = new ComboBoxItem { Content = name, Tag = key };
                    box.Items.Add(item);
                    if (key == selected) box.SelectedItem = item;
                }
                panel.Children.Add(box);
                return box;
            }
            static string Selected(ComboBox box) => (string)((ComboBoxItem)box.SelectedItem).Tag;
            ComboBox? role = null, partner = null;
            if (state.GetProperty("personal").GetBoolean())
            {
                role = Choices(Text("current") + " · " + state.GetProperty("name").GetString(),
                    state.GetProperty("dark").GetBoolean() ? "dark" : "light",
                    [("light", Text("light")), ("dark", Text("dark"))]);
                partner = Choices(Text("partner"), state.GetProperty("partner").GetString()!,
                    state.GetProperty("candidates").EnumerateArray().Select(item =>
                        (item.GetProperty("id").GetString()!, item.GetProperty("name").GetString()!)).Prepend(("", Text("none"))));
                role.IsEnabled = partner.SelectedIndex > 0;
                partner.SelectionChanged += (_, _) => role.IsEnabled = partner.SelectedIndex > 0;
            }
            var reset = new Button { Content = Text("reset") };
            reset.Click += (_, _) =>
            {
                manual[0].IsChecked = system[0].IsChecked = true;
                sync.IsOn = false;
            };
            panel.Children.Add(reset);
            var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, RequestedTheme = Root.ActualTheme,
                Title = Text("title"), Content = new ScrollViewer { Content = panel },
                PrimaryButtonText = Text("save"), CloseButtonText = Text("cancel") };
            if (await dialog.ShowAsync() != ContentDialogResult.Primary || _closing || documentEpoch != _engineDocumentEpoch) return;
            var settings = new Dictionary<string, object> { ["documentEpoch"] = documentEpoch,
                ["sync"] = sync.IsOn, ["manual"] = ActionOf(manual), ["system"] = ActionOf(system) };
            if (role is not null && partner is not null)
            {
                settings["theme"] = state.GetProperty("theme").GetString()!;
                settings["dark"] = Selected(role) == "dark";
                settings["partner"] = Selected(partner);
            }
            await _engine.RequestAsync("setThemeAppearance", settings);
        }
        finally { _appearanceDialog = false; }
    }
}
