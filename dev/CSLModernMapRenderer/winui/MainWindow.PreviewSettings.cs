// 本机质量偏好只传给内嵌预览，不写入主题或导出设置。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Media;

namespace CSLModernMapWinUI;

internal sealed record PreviewSettingsPage(string Title, Symbol Icon, StackPanel Body)
{
    public override string ToString() => Title;
}

public sealed partial class MainWindow
{
    private EditorWindow? _previewSettingsWindow;
    private PreviewQualitySettings _previewQuality = new();
    private ComboBox? _previewQualityPreset;
    private bool _syncingPreviewQuality, _applyingPreviewQuality;
    private string? _previewQualityRequestId;
    private TaskCompletionSource<JsonElement>? _previewQualityCompletion;
    private bool _outsideNoticeDismissed, _changingOutsideTerrain;
    private Action<bool, bool, bool>? _updateTerrainSetting;

    private bool OutsideTerrainAvailable => !_loadingDocument && !_engineUnavailable &&
        _snapshot.ValueKind == JsonValueKind.Object &&
        _snapshot.TryGetProperty("outsideTerrainAvailable", out var available) && available.GetBoolean() &&
        _snapshot.GetProperty("documentEpoch").GetInt32() == _engineDocumentEpoch;
    private bool OutsideTerrainEnabled => OutsideTerrainAvailable && _snapshot.GetProperty("previewOutsideTerrain").GetBoolean();

    private void RefreshOutsideTerrainControls()
    {
        var available = OutsideTerrainAvailable && _context != "metro" && !_cityArtwork;
        var enabled = OutsideTerrainEnabled;
        var canChange = !_engineBusy && !_mapTask.Active && !_previewStarting && !_changingOutsideTerrain && !_applyingPreviewQuality;
        OutsideTerrainNotice.IsOpen = available && !enabled && !_outsideNoticeDismissed;
        EnableOutsideTerrain.IsEnabled = canChange;
        _updateTerrainSetting?.Invoke(available, enabled, canChange);
    }

    private async Task ApplyOutsideTerrainAsync(bool enabled)
    {
        if (await SetOutsideTerrainAsync(enabled)) await RefreshLivePreviewAsync();
    }

    private async Task<bool> SetOutsideTerrainAsync(bool enabled)
    {
        if (!OutsideTerrainAvailable || enabled == OutsideTerrainEnabled) return false;
        if (_engineBusy || _mapTask.Active || _previewStarting || _changingOutsideTerrain)
            throw new InvalidOperationException(QualityText("Busy"));
        var generation = _documentGeneration;
        _changingOutsideTerrain = true;
        RefreshOutsideTerrainControls();
        try
        {
            await _engine.RequestAsync("setPreviewOutsideTerrain", new { documentEpoch = _engineDocumentEpoch, enabled });
            if (generation != _documentGeneration) return false;
            await RefreshSnapshotAsync();
            return generation == _documentGeneration;
        }
        finally { _changingOutsideTerrain = false; RefreshOutsideTerrainControls(); }
    }

    private static string QualityText(string key) => UiLanguage.Text("PreviewQuality_" + key);

    private StackPanel CreatePreviewQualitySection()
    {
        var panel = new StackPanel { Spacing = 10 };
        var presetPicker = _previewQualityPreset = new ComboBox
        {
            Header = QualityText("Preset"), HorizontalAlignment = HorizontalAlignment.Stretch,
            Name = "PreviewQualityPreset",
        };
        foreach (var key in new[] { "Smooth", "Standard", "Fine", "Custom" })
            presetPicker.Items.Add(new ComboBoxItem { Content = QualityText(key), Tag = key, IsEnabled = key != "Custom" });
        presetPicker.SelectionChanged += async (_, _) =>
        {
            if (_syncingPreviewQuality || presetPicker.SelectedItem is not ComboBoxItem { Tag: string preset } || preset == "Custom") return;
            try { await ApplyPreviewQualityAsync(_previewQuality.WithPreset(preset)); }
            catch (Exception error) { SetError(error); }
            finally { RefreshPreviewQualitySection(); }
        };
        panel.Children.Add(presetPicker);
        panel.Children.Add(OverviewCommand("settings.preview", QualityText("Open")));
        panel.Children.Add(ExportDesign.Description(QualityText("Scope")));
        return panel;
    }

    private void RefreshPreviewQualitySection()
    {
        RefreshOutsideTerrainControls();
        if (_previewQualityPreset is null) return;
        _syncingPreviewQuality = true;
        try
        {
            _previewQualityPreset.SelectedItem = _previewQualityPreset.Items.Cast<ComboBoxItem>()
                .Single(item => (string)item.Tag == _previewQuality.Preset);
            _previewQualityPreset.IsEnabled = _previewSettingsWindow is null &&
                !_applyingPreviewQuality && !_previewStarting && !_mapTask.Active && !_engineBusy;
        }
        finally { _syncingPreviewQuality = false; }
    }

    private async Task ApplyPreviewQualityAsync(PreviewQualitySettings next)
    {
        next.Validate();
        if (_applyingPreviewQuality || _previewStarting || _mapTask.Active || _engineBusy)
            throw new InvalidOperationException(QualityText("Busy"));
        _applyingPreviewQuality = true;
        RefreshPreviewQualitySection();
        try
        {
            if (_viewerReady && next != _previewQuality)
            {
                _previewQualityRequestId = Guid.NewGuid().ToString("N");
                _previewQualityCompletion = new(TaskCreationOptions.RunContinuationsAsynchronously);
                SendViewer(new { type = "setPreviewQuality", requestId = _previewQualityRequestId,
                    quality = JsonSerializer.SerializeToElement(next, PreviewQualitySettings.JsonOptions) });
                var result = await _previewQualityCompletion.Task.WaitAsync(TimeSpan.FromSeconds(30));
                if (result.GetProperty("outcome").GetString() != "applied")
                    throw new InvalidOperationException(result.GetProperty("message").GetString());
                next = next.Applied(result);
            }
            // Keep the displayed state accurate even if saving the preference fails.
            _previewQuality = next;
            UserData.WritePreviewQuality(_ribbonLayoutDirectory, next);
        }
        finally
        {
            _previewQualityCompletion = null; _previewQualityRequestId = null;
            _applyingPreviewQuality = false;
            RefreshPreviewQualitySection();
        }
    }

    private async Task ShowPreviewSettingsAsync()
    {
        if (_previewSettingsWindow is { } existing) { existing.Activate(); return; }
        if (_engineUnavailable || !_openingEditors.Add("preview-settings")) return;
        try
        {
            var generation = _documentGeneration;
            var context = _context;
            var artwork = _cityArtwork;
            bool Current() => !_closing && generation == _documentGeneration && context == _context && artwork == _cityArtwork;
            var view = context == "transit" ? "transit" : "normal";
            var epoch = _engineDocumentEpoch;
            var policy = _context != "metro" && !_cityArtwork
                ? await _engine.RequestAsync("getPoiPolicy", new { side = "preview", view, documentEpoch = epoch })
                : default;
            if (!Current()) return;
            var window = _previewSettingsWindow = new EditorWindow(QualityText("Title"), "adjustments", 860, 760, translucent: true, owner: this);
            var acceptedQuality = _previewQuality;
            var draft = acceptedQuality;
            var syncing = false;
            var applying = false;
            Action? refreshSamples = null;
            Action? refreshActions = null;
            var status = new TextBlock { TextWrapping = TextWrapping.Wrap, Name = "PreviewQualityStatus", VerticalAlignment = VerticalAlignment.Center };
            AutomationProperties.SetLiveSetting(status, Microsoft.UI.Xaml.Automation.Peers.AutomationLiveSetting.Polite);
            var qualityPage = ExportDesign.Group(QualityText("Preset"));
            qualityPage.Children.Add(ExportDesign.Description(QualityText("Scope") + " " + QualityText("ExportHint")));

            ComboBox Choice(string name, params (string Key, object Value)[] choices)
            {
                var combo = new ComboBox { Name = "PreviewQuality" + name, MinWidth = 112 };
                foreach (var (key, value) in choices)
                    combo.Items.Add(new ComboBoxItem { Content = QualityText(key), Tag = value, IsEnabled = key != "Custom" });
                return combo;
            }
            var preset = Choice("DraftPreset", ("Smooth", "Smooth"), ("Standard", "Standard"), ("Fine", "Fine"), ("Custom", "Custom"));
            qualityPage.Children.Add(ExportDesign.SettingsCard(QualityText("PresetLabel"), preset, icon: Symbol.Setting));
            var clarity = Choice("Clarity", ("Scale75", .75), ("Scale100", 1d), ("Scale125", 1.25));
            var lines = Choice("Lines", ("LinesStandard", "standard"), ("LinesFine", "fine"));
            var polygons = Choice("Polygons", ("PolygonsStandard", "standard"), ("PolygonsFine", "fine"));
            foreach (var (name, control, icon) in new[] { ("Clarity", clarity, Symbol.View),
                         ("Lines", lines, Symbol.Street), ("Polygons", polygons, Symbol.Home) })
                qualityPage.Children.Add(ExportDesign.SettingsCard(QualityText(name), control, QualityText(name + "Help"), icon));
            var outside = AppearanceControls.Toggle(null, OutsideTerrainEnabled);
            outside.Name = "PreviewQualityOutsideTerrain";
            var acceptedTerrain = outside.IsOn;
            var outsideRow = ExportDesign.SettingsCard(QualityText("OutsideLabel"), outside, QualityText("OutsideMemory"), Symbol.Map);
            outsideRow.Name = "PreviewQualityTerrainRow";
            qualityPage.Children.Add(outsideRow);
            _updateTerrainSetting = (available, enabled, canChange) =>
            {
                outsideRow.Visibility = available ? Visibility.Visible : Visibility.Collapsed;
                outside.IsEnabled = canChange;
                if (acceptedTerrain != enabled) outside.IsOn = acceptedTerrain = enabled;
                refreshActions?.Invoke();
            };
            RefreshPreviewQualitySection();

            var distancePage = ExportDesign.Group(QualityText("Distance"));
            distancePage.Children.Add(ExportDesign.Description(QualityText("DistanceGuide")));
            var distance = new Grid { ColumnSpacing = 6, RowSpacing = 6 };
            foreach (var weight in new[] { 1.2, 1, 1.2, 1 })
                distance.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(weight, GridUnitType.Star) });
            for (int row = 0; row < 4; row++) distance.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            void Cell(FrameworkElement element, int row, int column)
            {
                Grid.SetRow(element, row); Grid.SetColumn(element, column);
                element.VerticalAlignment = VerticalAlignment.Center;
                if (column > 0 && element is TextBlock) element.HorizontalAlignment = HorizontalAlignment.Center;
                distance.Children.Add(element);
            }
            foreach (var (name, column) in new[] { ("Far", 1), ("Middle", 2), ("Near", 3) })
                Cell(new TextBlock { Text = QualityText(name), FontWeight = Microsoft.UI.Text.FontWeights.SemiBold }, 0, column);
            Action? refreshScale = null;
            void ScaleRow(string name, int row, double farFactor, Func<int> read, Action<int> write)
            {
                var title = QualityText(name);
                Cell(ExportDesign.Text(title), row, 0);
                var far = new TextBlock(); var near = new TextBlock();
                var input = new NumberBox { Name = "PreviewQuality" + name, Minimum = 50, Maximum = 200,
                    SmallChange = 5, LargeChange = 10, MinWidth = 0, MaxWidth = 88,
                    HorizontalAlignment = HorizontalAlignment.Stretch,
                    SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact };
                Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(input, QualityText("Middle") + " · " + title);
                Cell(far, row, 1); Cell(input, row, 2); Cell(near, row, 3);
                void ShowValues()
                {
                    var value = read();
                    input.Value = value;
                    far.Text = $"≤ {value * farFactor:0.##}%"; near.Text = $"{value * 1.25:0.##}%";
                }
                input.ValueChanged += (_, args) =>
                {
                    if (syncing) return;
                    if (double.IsFinite(args.NewValue)) write((int)Math.Round(args.NewValue));
                    Sync();
                };
                refreshScale += ShowValues;
            }
            ScaleRow("TextPercent", 1, .5, () => draft.TextPercent, value => draft = draft with { TextPercent = value });
            ScaleRow("LinePercent", 2, .75, () => draft.LinePercent, value => draft = draft with { LinePercent = value });
            ScaleRow("IconPercent", 3, .5, () => draft.IconPercent, value => draft = draft with { IconPercent = value });
            distancePage.Children.Add(ExportDesign.Card(distance));
            distancePage.Children.Add(ExportDesign.Description(QualityText("DistanceHelp")));
            void Select(ComboBox combo, object value) => combo.SelectedItem = combo.Items.Cast<ComboBoxItem>().Single(item => item.Tag.Equals(value));
            void Sync()
            {
                syncing = true;
                try
                {
                    Select(clarity, draft.PixelScale); Select(lines, draft.LineDetail); Select(polygons, draft.PolygonDetail);
                    refreshScale?.Invoke();
                    Select(preset, draft.Preset);
                    DraftChanged();
                    refreshSamples?.Invoke();
                }
                finally { syncing = false; }
            }
            void Changed(object sender, SelectionChangedEventArgs args)
            {
                if (syncing) return;
                draft = draft with { PixelScale = (double)((ComboBoxItem)clarity.SelectedItem).Tag,
                    LineDetail = (string)((ComboBoxItem)lines.SelectedItem).Tag, PolygonDetail = (string)((ComboBoxItem)polygons.SelectedItem).Tag };
                Sync();
            }
            clarity.SelectionChanged += Changed; lines.SelectionChanged += Changed; polygons.SelectionChanged += Changed;
            preset.SelectionChanged += (_, _) =>
            {
                if (syncing || preset.SelectedItem is not ComboBoxItem { Tag: string key } || key == "Custom") return;
                draft = draft.WithPreset(key);
                Sync();
            };

            var samples = new StackPanel { Visibility = Visibility.Collapsed };
            var compare = new ToggleButton { Name = "PreviewQualitySamples", Content = QualityText("Samples") };
            qualityPage.Children.Add(compare);
            qualityPage.Children.Add(samples);
            PreviewQualityDemo? demo = null;
            compare.Unchecked += (_, _) => samples.Visibility = Visibility.Collapsed;
            compare.Checked += async (_, _) =>
            {
                samples.Visibility = Visibility.Visible;
                if (demo is not null) return;
                compare.IsEnabled = false;
                try
                {
                    var server = await _engine.RequestAsync("startPreview");
                    if (_previewSettingsWindow != window) return;
                    demo = new PreviewQualityDemo(new Uri(server.GetProperty("viewerUrl").GetString()!),
                        Path.Combine(Path.GetDirectoryName(_ribbonLayoutDirectory)!, "WebView2-WinUI"));
                    samples.Children.Add(demo);
                    refreshSamples = () => demo.Update(draft, QualityText("Standard"), QualityText("Current"), window.Root.ActualTheme);
                    refreshSamples();
                    window.Root.ActualThemeChanged += (_, _) => refreshSamples();
                }
                catch (Exception error)
                {
                    if (_previewSettingsWindow != window) return;
                    status.Text = error.Message;
                    compare.IsChecked = false;
                }
                finally { compare.IsEnabled = true; }
            };

            var pages = new List<PreviewSettingsPage>
            {
                new(QualityText("Preset"), Symbol.View, qualityPage),
                new(QualityText("Distance"), Symbol.Zoom, distancePage)
            };
            PoiProfileEditorPanel? places = null;
            if (policy.ValueKind == JsonValueKind.Object)
            {
                var page = ExportDesign.Group(UiLanguage.Text("Poi_PlaceDisplay"));
                page.Children.Add(ExportDesign.Description(UiLanguage.Text("Poi_PreviewScope")));
                places = new PoiProfileEditorPanel(false, policy.GetProperty("profile"));
                page.Children.Add(places.Content);
                pages.Add(new(UiLanguage.Text("Poi_PlaceDisplay"), Symbol.MapPin, page));
            }
            var workspace = new ContentControl { Content = CreatePreviewSettingsPages(window, pages),
                HorizontalContentAlignment = HorizontalAlignment.Stretch, VerticalContentAlignment = VerticalAlignment.Stretch };
            var body = new Grid { RowSpacing = 8 };
            body.RowDefinitions.Add(new RowDefinition());
            body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            body.Children.Add(workspace);
            var feedback = new Grid { ColumnSpacing = 8 };
            feedback.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            feedback.ColumnDefinitions.Add(new ColumnDefinition());
            var progress = new ProgressRing { Width = 20, Height = 20, Visibility = Visibility.Collapsed, IsActive = false };
            AutomationProperties.SetName(progress, QualityText("Applying"));
            feedback.Children.Add(progress);
            Grid.SetColumn(status, 1); feedback.Children.Add(status);
            Grid.SetRow(feedback, 1); body.Children.Add(feedback);
            window.SetBody(body);
            window.ActionsRightAligned = true;
            var reset = window.AddAction(UiLanguage.Text("MainWindow_PreviewSettings_ShowPreviewSettingsAsync_BA2E93E730"), () =>
            {
                places?.Load(policy.GetProperty("defaults"), accepted: false);
                draft = new(); outside.IsOn = false; Sync();
                return Task.CompletedTask;
            });
            reset.Name = "PreviewSettingsReset";
            var cancel = window.AddAction(UiLanguage.Text("MainWindow_PreviewSettings_ShowPreviewSettingsAsync_2CD0F3BE87"), () => window.RequestCloseAsync());
            window.CanCloseAsync = () => Task.FromResult(!applying);
            TextBox? edit = null;
            NumberBox? number = null;
            var apply = window.AddAction(QualityText("Apply"), ApplyAsync, manageEnabled: false);
            apply.Name = "PreviewQualityApply";
            apply.Style = (Style)Application.Current.Resources["AccentButtonStyle"];

            // NumberBox commits on focus loss. Enable Apply while a new value is still being typed.
            void EditChanged(object sender, TextChangedEventArgs args) => DraftChanged();
            workspace.GotFocus += (_, args) =>
            {
                if (edit is not null) edit.TextChanged -= EditChanged;
                edit = args.OriginalSource as TextBox;
                number = null;
                for (DependencyObject? parent = edit; parent is not null; parent = VisualTreeHelper.GetParent(parent))
                    if (parent is NumberBox box) { number = box; break; }
                if (edit is not null && number is not null) edit.TextChanged += EditChanged;
            };
            bool IsDirty() => draft != acceptedQuality || places?.IsDirty == true ||
                (outsideRow.Visibility == Visibility.Visible && outside.IsOn != acceptedTerrain) ||
                (number is not null && edit?.FocusState != FocusState.Unfocused &&
                    double.TryParse(edit?.Text, out var typed) && typed != number.Value);
            void RefreshActions() => apply.IsEnabled = !applying && IsDirty();
            void DraftChanged()
            {
                if (!applying) status.Text = "";
                refreshActions?.Invoke();
            }
            refreshActions = RefreshActions;
            if (places is not null) places.Changed += DraftChanged;
            outside.Toggled += (_, _) => DraftChanged();
            Sync();

            async Task ApplyAsync()
            {
                if (!Current()) { status.Text = UiLanguage.Text("MainWindow_PreviewSettings_ShowPreviewSettingsAsync_8B710BEF56"); return; }
                window.CommitFocusedInput();
                applying = true;
                workspace.IsEnabled = reset.IsEnabled = cancel.IsEnabled = false;
                refreshActions?.Invoke();
                progress.IsActive = true;
                progress.Visibility = Visibility.Visible;
                status.Text = QualityText("Applying");
                try
                {
                    var changes = places?.Changes();
                    if (draft != acceptedQuality)
                    {
                        await ApplyPreviewQualityAsync(draft);
                        acceptedQuality = draft = _previewQuality;
                        Sync();
                    }
                    if (!Current()) return;
                    var refreshPreview = false;
                    try
                    {
                        if (outsideRow.Visibility == Visibility.Visible)
                            refreshPreview = await SetOutsideTerrainAsync(outside.IsOn);
                        if (!Current()) return;
                        if (changes is { Count: > 0 })
                        {
                            var updated = await _engine.RequestAsync("setPoiPolicy", new { side = "preview", view, documentEpoch = epoch, changes });
                            refreshPreview = true;
                            places!.Load(updated.GetProperty("profile"));
                        }
                    }
                    finally
                    {
                        if (refreshPreview && Current()) await RefreshLivePreviewAsync();
                    }
                    status.Text = QualityText(_viewerReady ? "Applied" : "Saved");
                }
                catch (Exception error) { status.Text = error.Message; SetError(error); }
                finally
                {
                    applying = false;
                    progress.IsActive = false;
                    progress.Visibility = Visibility.Collapsed;
                    workspace.IsEnabled = reset.IsEnabled = cancel.IsEnabled = true;
                    refreshActions?.Invoke();
                }
            }
            try { await window.ShowAsync(); }
            finally
            {
                demo?.Dispose();
                _updateTerrainSetting = null;
                _previewSettingsWindow = null;
                RefreshPreviewQualitySection();
            }
        }
        finally { _openingEditors.Remove("preview-settings"); }
    }

    private Grid CreatePreviewSettingsPages(EditorWindow window, List<PreviewSettingsPage> pages)
    {
        var template = (DataTemplate)Root.Resources["PreviewSettingsPageTemplate"];
        var navigation = new ListView { Name = "PreviewSettingsNavigation", ItemsSource = pages, ItemTemplate = template,
            SelectionMode = ListViewSelectionMode.Single };
        var compact = new ComboBox { Name = "PreviewSettingsCompactNavigation", ItemsSource = pages, ItemTemplate = template,
            HorizontalAlignment = HorizontalAlignment.Stretch, Margin = new Thickness(0, 0, 0, 8) };
        var label = UiLanguage.Text("MainWindow_MapSettings_ShowMapPoiSettingsAsync_4D8D19C70F");
        AutomationProperties.SetName(navigation, label);
        AutomationProperties.SetName(compact, label);
        var scroll = new ScrollViewer { HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        var workspace = new Grid();
        workspace.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        workspace.ColumnDefinitions.Add(new ColumnDefinition());
        workspace.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        workspace.RowDefinitions.Add(new RowDefinition());
        Grid.SetColumnSpan(compact, 2); workspace.Children.Add(compact);
        Grid.SetRow(navigation, 1); workspace.Children.Add(navigation);
        Grid.SetRow(scroll, 1); Grid.SetColumn(scroll, 1); workspace.Children.Add(scroll);
        void Select(int index)
        {
            if (index < 0 || ReferenceEquals(scroll.Content, pages[index].Body)) return;
            scroll.Content = pages[index].Body;
            navigation.SelectedIndex = compact.SelectedIndex = index;
            scroll.ChangeView(null, 0, null, true);
        }
        navigation.SelectionChanged += (_, _) => Select(navigation.SelectedIndex);
        compact.SelectionChanged += (_, _) => Select(compact.SelectedIndex);
        navigation.Width = 172;
        void Arrange()
        {
            var wide = window.Root.ActualWidth >= 720;
            navigation.Visibility = wide ? Visibility.Visible : Visibility.Collapsed;
            compact.Visibility = wide ? Visibility.Collapsed : Visibility.Visible;
            workspace.ColumnSpacing = wide ? 16 : 0;
        }
        window.Root.SizeChanged += (_, _) => Arrange();
        Arrange();
        Select(0);
        return workspace;
    }
}
