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
    private readonly Action _clear;
    private readonly Action _locate;
    private readonly Dictionary<string, bool> _expanded;
    private readonly bool _factsOnly;
    private readonly Dictionary<string, Button> _history = new();
    private readonly StackPanel _summary = new() { Spacing = 8 };
    private readonly Dictionary<string, Expander> _sections = new();
    private readonly Dictionary<StackPanel, Action<JsonElement>> _readFields = new();
    private Task _writeTail = Task.CompletedTask;
    private readonly TextBlock _status = new() { TextWrapping = TextWrapping.Wrap };
    private bool _syncing, _available = true;
    internal JsonElement Model => _model;

    internal ObjectInspectorPanel(JsonElement model,
        Func<string, string, object?, string, Task<JsonElement>> write,
        Func<bool> current, Action<string> openTheme, Action clear, Action locate,
        Dictionary<string, bool>? expansionState = null, bool factsOnly = false)
    {
        _model = model.Clone(); _write = write; _current = current;
        _openTheme = openTheme; _clear = clear; _locate = locate;
        _expanded = expansionState ?? new();
        _factsOnly = factsOnly;
        Spacing = 8;
        Loaded += (_, _) => Children.OfType<FrameworkElement>().FirstOrDefault()?.StartBringIntoView();
        Render();
    }

    private static TextBlock Note(string value) => new()
    { Text = value, TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true };


    private void Status(string message)
    {
        _status.Text = message;
        _status.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
    }

    private void UpdateModel(JsonElement model)
    {
        var previous = _model;
        _model = model.Clone();
        _syncing = true;
        try
        {
            if (!JsonElement.DeepEquals(previous.GetProperty("summary"), model.GetProperty("summary")))
                ShowSummary();
            SyncSections();
            SetAvailable(_available);
        }
        finally { _syncing = false; }
    }

    internal void SetAvailable(bool enabled)
    {
        _available = enabled;
        foreach (var (property, button) in _history)
            button.IsEnabled = enabled && _model.GetProperty(property).GetBoolean();
        foreach (var section in _sections.Values)
            section.IsEnabled = enabled;
    }

    private void Render()
    {
        _syncing = true;
        try
        {
            Children.Add(new TextBlock { Text = _model.GetProperty("title").GetString(), FontSize = 20,
                FontWeight = Microsoft.UI.Text.FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap,
                IsTextSelectionEnabled = true });
            Children.Add(Note(_model.GetProperty("typeLabel").GetString()!));
            var actions = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
            var locate = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_EEF4D23EB3") };
            locate.Click += (_, _) => { if (_current()) _locate(); };
            var clear = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_74966E20DF") };
            clear.Click += (_, _) => { if (_current()) _clear(); };
            actions.Children.Add(locate); actions.Children.Add(clear); Children.Add(actions);
            if (!_factsOnly)
            {
                var history = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
                foreach (var (key, label, property) in new[] { ("undoInspector", UiLanguage.Text("ObjectInspectorPanel_Render_926A50B98E"), "canUndo"), ("redoInspector", UiLanguage.Text("ObjectInspectorPanel_Render_03717B6F10"), "canRedo") })
                {
                    var button = new Button { Content = label, IsEnabled = _model.GetProperty(property).GetBoolean() };
                    button.Click += async (_, _) => await CommitAsync(key, "", null);
                    _history[property] = button;
                    history.Children.Add(button);
                }
                Children.Add(history);
            }
            ShowSummary();
            Children.Add(_summary);
            foreach (var notice in _model.GetProperty("notices").EnumerateArray()) Children.Add(Note(notice.GetString()!));
            Status(""); Children.Add(_status);
            SyncSections();
            if (!_factsOnly && _model.GetProperty("sections").GetArrayLength() > 0)
            {
                var complete = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_33A982C362"), HorizontalAlignment = HorizontalAlignment.Stretch };
                complete.Click += (_, _) => { if (_current()) _openTheme(_model.GetProperty("themeSection").GetString()!); };
                Children.Add(complete);
            }
            AddFacts("details", UiLanguage.Text("ObjectInspectorPanel_Render_B931CFD44E"));
            AddFacts("technical", UiLanguage.Text("ObjectInspectorPanel_Render_2CCACDED44"));
        }
        finally { _syncing = false; }
    }

    private void ShowSummary()
    {
        _summary.Children.Clear();
        foreach (var fact in _model.GetProperty("summary").EnumerateArray())
        {
            var value = fact.GetProperty("value").GetString()!;
            if (fact.TryGetProperty("kind", out var factKind) && factKind.GetString() == "color" && value.StartsWith('#'))
            {
                var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
                row.Children.Add(Note(fact.GetProperty("label").GetString() + "："));
                var swatch = new Border { Width = 32, Height = 18, Background = new SolidColorBrush(AppearanceControls.ParseColor(value)), BorderThickness = new Thickness(1), BorderBrush = new SolidColorBrush(Microsoft.UI.Colors.Gray) };
                ToolTipService.SetToolTip(swatch, value);
                AutomationProperties.SetName(swatch, value);
                row.Children.Add(swatch); _summary.Children.Add(row);
            }
            else _summary.Children.Add(Note(fact.GetProperty("label").GetString() + "：" + value));
        }
    }

    private void SyncSections()
    {
        if (_factsOnly) return;
        var sections = _model.GetProperty("sections").EnumerateArray().ToArray();
        var keys = sections.Select(section => section.GetProperty("key").GetString()!).ToHashSet();
        foreach (var key in _sections.Keys.Except(keys).ToArray())
        {
            var section = _sections[key];
            foreach (var row in ((StackPanel)section.Content).Children.OfType<StackPanel>()) _readFields.Remove(row);
            Children.Remove(section);
            _sections.Remove(key);
        }
        var index = Children.IndexOf(_status) + 1;
        foreach (var section in sections)
        {
            var key = section.GetProperty("key").GetString()!;
            if (!_sections.TryGetValue(key, out var expander))
            {
                var content = new StackPanel { Spacing = 8 };
                content.Children.Add(Note(section.GetProperty("scope").GetString()!));
                if (section.TryGetProperty("canReset", out var canReset) && canReset.GetBoolean())
                {
                    var reset = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_A4B438D7DA") };
                    ToolTipService.SetToolTip(reset, UiLanguage.Text("ObjectInspectorPanel_Render_9576B834B5"));
                    reset.Click += async (_, _) => await CommitAsync("resetInspectorGroup", key, null);
                    content.Children.Add(reset);
                }
                expander = _sections[key] = CreateSection(key, section.GetProperty("title").GetString()!,
                    content, section.GetProperty("expanded").GetBoolean());
                expander.IsEnabled = _available;
                Children.Insert(index, expander);
            }
            index++;
            var body = (StackPanel)expander.Content;
            var rows = body.Children.OfType<StackPanel>().ToDictionary(row => (string)row.Tag);
            var position = 1;
            foreach (var field in section.GetProperty("fields").EnumerateArray())
            {
                var name = field.GetProperty("key").GetString()!;
                if (rows.Remove(name, out var row)) _readFields[row](field);
                else
                {
                    row = new StackPanel { Spacing = 8, Tag = name };
                    AddField(row, field);
                    body.Children.Insert(position, row);
                }
                position++;
            }
            foreach (var row in rows.Values) { _readFields.Remove(row); body.Children.Remove(row); }
        }
    }

    private Expander CreateSection(string key, string label, UIElement body, bool expanded)
    {
        var section = WorkspaceSection.Create(label, body, _expanded.GetValueOrDefault(key, expanded));
        section.Expanding += (_, _) => _expanded[key] = true;
        section.Collapsed += (_, _) => _expanded[key] = false;
        return section;
    }

    private void AddFacts(string key, string title)
    {
        var facts = _model.GetProperty(key);
        if (facts.GetArrayLength() == 0) return;
        var body = new StackPanel { Spacing = 6 };
        foreach (var fact in facts.EnumerateArray())
            body.Children.Add(Note(fact.GetProperty("label").GetString() + "：" + fact.GetProperty("value").GetString()));
        Children.Add(CreateSection(key, title + $" ({facts.GetArrayLength()})", body, false));
    }

    private Task CommitAsync(string action, string key, object? value)
    {
        if (_syncing || !_current()) return Task.CompletedTask;
        var previous = _writeTail;
        async Task Write()
        {
            await previous;
            if (!_current()) return;
            try
            {
                var result = await _write(action, key, value, _model.GetProperty("settingsRevision").GetString()!);
                if (!_current()) return;
                UpdateModel(result);
                Status(UiLanguage.Text("ObjectInspectorPanel_CommitAsync_7A3DBE6E2C"));
            }
            catch (Exception error)
            {
                if (!_current()) return;
                // 冲突后从当前设置刷新，而不是重试过期输入。
                try
                {
                    var result = await _write("getObjectInspector", "", null, "");
                    if (_current()) UpdateModel(result);
                }
                catch (Exception refreshError) { Status(error.Message + Environment.NewLine + refreshError.Message); return; }
                Status(error.Message);
            }
        }
        return _writeTail = Write();
    }

    private void AddField(StackPanel body, JsonElement field)
    {
        var key = field.GetProperty("key").GetString()!;
        var pending = 0;
        async Task SaveField(object value)
        {
            if (_syncing || !_readFields.ContainsKey(body)) return;
            pending++;
            try { await CommitAsync("setInspectorField", key, value); }
            finally { pending--; }
        }
        var label = field.GetProperty("label").GetString()!;
        var kind = field.GetProperty("kind").GetString();
        var value = field.GetProperty("value");
        var unit = field.TryGetProperty("unit", out var rawUnit) ? rawUnit.GetString() : "";
        var header = label + (string.IsNullOrEmpty(unit) ? "" : $" ({unit})");
        Control editor;
        Action<JsonElement> read;
        if (kind == "color")
        {
            body.Children.Add(Note(label));
            var original = AppearanceControls.ParseColor(value.GetString()!);
            var picker = new ColorPicker { Color = original, IsAlphaEnabled = true,
                IsColorSliderVisible = true, IsHexInputVisible = true, MaxWidth = 280 };
            var swatch = new Border { Width = 38, Height = 22, CornerRadius = new CornerRadius(3),
                Background = new SolidColorBrush(original), BorderThickness = new Thickness(1),
                BorderBrush = new SolidColorBrush(Microsoft.UI.Colors.Gray) };
            var content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 10 };
            content.Children.Add(swatch); content.Children.Add(Note(UiLanguage.Text("ObjectInspectorPanel_AddField_A6A4FC849E")));
            var flyout = new Flyout { Content = picker };
            var button = new Button { Content = content, Flyout = flyout, HorizontalAlignment = HorizontalAlignment.Stretch };
            AutomationProperties.SetName(button, label + ": " + value.GetString());
            void Display(Windows.UI.Color color)
            {
                original = color;
                swatch.Background = new SolidColorBrush(color);
                AutomationProperties.SetName(button, label + $": #{color.R:X2}{color.G:X2}{color.B:X2}");
            }
            flyout.Closed += async (_, _) =>
            {
                var color = picker.Color;
                if (color == original) return;
                Display(color);
                await SaveField($"#{color.R:X2}{color.G:X2}{color.B:X2}" + (color.A == 255 ? "" : $"{color.A:X2}"));
            };
            read = v => { if (!flyout.IsOpen) Display(picker.Color = AppearanceControls.ParseColor(v.GetString()!)); };
            editor = button;
        }
        else if (kind == "toggle")
        {
            var toggle = AppearanceControls.Toggle(label, value.GetBoolean());
            toggle.Toggled += async (_, _) => await SaveField(toggle.IsOn);
            read = v => toggle.IsOn = v.GetBoolean();
            editor = toggle;
        }
        else if (kind == "number" && unit == "%")
        {
            var current = value.GetDouble();
            var slider = new Slider { Header = header, Minimum = field.GetProperty("low").GetDouble(),
                Maximum = field.GetProperty("high").GetDouble(), Value = current, StepFrequency = 1 };
            slider.Header = label + $" · {current:0}%";
            slider.ValueChanged += (_, _) => slider.Header = label + $" · {slider.Value:0}%";
            // 在松开或失去焦点时提交，不在拖动每一步提交。
            async Task Save() { if (slider.Value != current) await SaveField(current = slider.Value); }
            slider.PointerCaptureLost += async (_, _) => await Save();
            slider.LostFocus += async (_, _) => await Save();
            slider.KeyUp += async (_, args) => { if (args.Key is Windows.System.VirtualKey.Left or Windows.System.VirtualKey.Right or Windows.System.VirtualKey.Up or Windows.System.VirtualKey.Down) await Save(); };
            read = v => { if (slider.Value == current) slider.Value = current = v.GetDouble(); };
            editor = slider;
        }
        else if (kind == "number")
        {
            var current = value.GetDouble();
            var number = new NumberBox { Header = header, Value = current,
                Minimum = field.GetProperty("low").GetDouble(), Maximum = field.GetProperty("high").GetDouble(),
                SmallChange = unit == "px" ? .5 : 1, SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact };
            async Task Save()
            {
                if (!double.IsFinite(number.Value)) { Status(UiLanguage.Text("ObjectInspectorPanel_AddField_44DEE0CA2E")); return; }
                if (number.Value != current) await SaveField(current = number.Value);
            }
            var delay = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(250) };
            delay.Tick += async (_, _) => { delay.Stop(); await Save(); };
            number.ValueChanged += (_, _) => { if (!_syncing) { delay.Stop(); delay.Start(); } };
            number.LostFocus += async (_, _) => await Save();
            number.KeyUp += async (_, args) => { if (args.Key == Windows.System.VirtualKey.Enter) await Save(); };
            read = v => { if (!delay.IsEnabled && number.Value == current && number.FocusState == FocusState.Unfocused) number.Value = current = v.GetDouble(); };
            editor = number;
        }
        else if (kind is "choice" or "font")
        {
            var combo = new ComboBox { Header = label, HorizontalAlignment = HorizontalAlignment.Stretch };
            var choices = kind == "font" ? _model.GetProperty("fonts") : field.GetProperty("choices");
            foreach (var choice in choices.EnumerateArray())
            {
                var item = new ComboBoxItem { Content = choice.GetProperty("label").GetString(), Tag = choice.GetProperty("value").Clone() };
                if (kind == "font") item.FontFamily = new FontFamily(choice.GetProperty("value").GetString()!);
                combo.Items.Add(item);
                if (((JsonElement)item.Tag).ToString() == value.ToString()) combo.SelectedItem = item;
            }
            if (combo.SelectedItem is null && kind == "font")
            {
                var item = new ComboBoxItem { Content = value.GetString(), Tag = value.Clone() };
                combo.Items.Add(item); combo.SelectedItem = item;
            }
            combo.SelectionChanged += async (_, _) =>
            { if (combo.SelectedItem is ComboBoxItem item) await SaveField(((JsonElement)item.Tag).Clone()); };
            read = v => combo.SelectedItem = combo.Items.Cast<ComboBoxItem>()
                .FirstOrDefault(item => ((JsonElement)item.Tag).ToString() == v.ToString());
            editor = combo;
        }
        else
        {
            _readFields[body] = _ => { };
            body.Children.Add(Note(label + " · " + UiLanguage.Text("ObjectInspectorPanel_AddField_E804B20C40")));
            return;
        }
        editor.IsEnabled = field.GetProperty("enabled").GetBoolean();
        _readFields[body] = updated =>
        {
            editor.IsEnabled = updated.GetProperty("enabled").GetBoolean();
            var next = updated.GetProperty("value");
            if (pending == 0 && !JsonElement.DeepEquals(value, next)) read(next);
            value = next;
        };
        AutomationProperties.SetAutomationId(editor, key);
        body.Children.Add(editor);
    }
}
