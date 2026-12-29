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
        if (result.TryGetProperty("pairingChanged", out _)
            && !string.IsNullOrEmpty(_snapshot.GetProperty("themePairingTitle").GetString()))
        {
            await RefreshSnapshotAsync();
            if (_closing || documentEpoch != _engineDocumentEpoch || dark != WindowDark || _appearanceDialog) return theme;
        }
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

    private Task ShowThemeAppearanceAsync() => ShowThemeAppearanceAsync(Root.XamlRoot);

    internal async Task ShowThemeAppearanceAsync(XamlRoot root)
    {
        if (_appearanceDialog || _closing) return;
        _appearanceDialog = true;
        try
        {
            int documentEpoch = _engineDocumentEpoch;
            var state = await _engine.RequestAsync("getThemeAppearance");
            if (_closing || documentEpoch != _engineDocumentEpoch) return;
            string Text(string key) => state.GetProperty("labels").GetProperty(key).GetString()!;
            ComboBox Policy(string reason, params string[] actions)
            {
                var choices = new ComboBox { Header = Text(reason), HorizontalAlignment = HorizontalAlignment.Stretch };
                foreach (var action in actions)
                {
                    var item = new ComboBoxItem { Content = Text(reason + "_" + action), Tag = action };
                    choices.Items.Add(item);
                    if (action == state.GetProperty(reason).GetString()) choices.SelectedItem = item;
                }
                return choices;
            }
            var system = Policy("system", "ask", "switch", "keep");
            var manual = Policy("manual", "ask", "keep", "switch");
            var sync = new ToggleSwitch { Header = Text("sync"), IsOn = state.GetProperty("sync").GetBoolean(),
                OnContent = "", OffContent = "" };
            var editing = new StackPanel { Spacing = 4 };
            editing.Children.Add(sync);
            editing.Children.Add(new TextBlock { Text = Text("hint"), TextWrapping = TextWrapping.Wrap, FontSize = 12 });
            var reset = new Button { Content = Text("reset") };
            reset.Click += (_, _) =>
            {
                system.SelectedIndex = manual.SelectedIndex = 0;
                sync.IsOn = true;
            };
            var panel = new StackPanel { Spacing = 12, MinWidth = 300 };
            panel.Children.Add(system); panel.Children.Add(manual); panel.Children.Add(editing); panel.Children.Add(reset);
            var dialog = new ContentDialog { XamlRoot = root, RequestedTheme = Root.ActualTheme,
                Title = Text("title"), Content = new ScrollViewer { Content = panel },
                PrimaryButtonText = Text("save"), CloseButtonText = Text("cancel") };
            if (await dialog.ShowAsync() != ContentDialogResult.Primary || _closing || documentEpoch != _engineDocumentEpoch) return;
            static string Selected(ComboBox choices) => (string)((ComboBoxItem)choices.SelectedItem).Tag;
            await _engine.RequestAsync("setThemeAppearance", new { documentEpoch,
                system = Selected(system), manual = Selected(manual), sync = sync.IsOn });
        }
        finally { _appearanceDialog = false; }
    }

    private Task ShowThemePairingAsync() => ShowThemePairingAsync(Root.XamlRoot);

    internal async Task<string?> ShowThemePairingAsync(XamlRoot root, string? editorTheme = null)
    {
        if (_appearanceDialog || _closing) return null;
        _appearanceDialog = true;
        try
        {
            int documentEpoch = _engineDocumentEpoch;
            var state = await _engine.RequestAsync("getThemeAppearance");
            if (_closing || documentEpoch != _engineDocumentEpoch) return null;
            var theme = state.GetProperty("theme").GetString();
            var candidates = state.GetProperty("candidates");
            if (candidates.GetArrayLength() < 2 || (editorTheme is not null && editorTheme != theme)) return null;

            string Text(string key) => state.GetProperty("labels").GetProperty(key).GetString()!;
            var choices = new ComboBox { Header = state.GetProperty("name").GetString(), MinWidth = 300,
                HorizontalAlignment = HorizontalAlignment.Stretch };
            foreach (var candidate in candidates.EnumerateArray())
                choices.Items.Add(new ComboBoxItem { Content = candidate.GetProperty("name").GetString(),
                    Tag = candidate.GetProperty("id").GetString() });
            var dialog = new ContentDialog { XamlRoot = root, RequestedTheme = Root.ActualTheme,
                Title = Text("partner"), Content = choices, IsPrimaryButtonEnabled = false,
                PrimaryButtonText = Text("save"), CloseButtonText = Text("cancel") };
            choices.SelectionChanged += (_, _) => dialog.IsPrimaryButtonEnabled = choices.SelectedIndex >= 0;
            if (await dialog.ShowAsync() != ContentDialogResult.Primary || _closing || documentEpoch != _engineDocumentEpoch
                || choices.SelectedItem is not ComboBoxItem item) return null;
            await _engine.RequestAsync("setThemeAppearance", new
            {
                documentEpoch, theme, partner = (string)item.Tag
            });
            await RefreshSnapshotAsync();
            return (string)item.Content;
        }
        finally { _appearanceDialog = false; }
    }
}
