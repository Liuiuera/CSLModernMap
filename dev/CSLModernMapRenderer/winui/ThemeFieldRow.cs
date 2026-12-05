using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Windows.System;

namespace CSLModernMapWinUI;

// Every event belongs to the binding that created the row, including flyout events after a selection change.
internal sealed class ThemeFieldRow : ContentControl
{
    private readonly StackPanel _body = new() { Spacing = 4 };
    private readonly Func<bool> _current;
    private readonly Func<JsonElement, Task> _commit;
    private readonly Action<string?>? _validation;
    private readonly TextBlock _error = new() { FontSize = 12, TextWrapping = TextWrapping.Wrap, Visibility = Visibility.Collapsed };
    private JsonElement _value;
    private Action _read = () => { }, _flush = () => { };
    private bool _syncing;
    internal bool IsValid => _error.Visibility != Visibility.Visible;
    internal bool PickerOpen { get; private set; }

    internal static string? CommonScope(IEnumerable<JsonElement> fields)
    {
        var scopes = fields.Select(field => field.TryGetProperty("scope", out var scope) ? scope.GetString() : null)
            .Distinct().Take(2).ToArray();
        return scopes.Length == 1 ? scopes[0] : null;
    }

    internal ThemeFieldRow(JsonElement field, JsonElement value, string id, string label,
        Func<bool> current, Func<JsonElement, Task> commit, bool showLabel = true, JsonElement fonts = default,
        Action? inputChanged = null, Action<string?>? validation = null, bool slider = false, Func<Task>? confirmColor = null, bool showScope = true)
    {
        _value = value; _current = current; _commit = commit; _validation = validation;
        Content = _body; HorizontalContentAlignment = HorizontalAlignment.Stretch; IsTabStop = false;
        string? Property(string name) => field.TryGetProperty(name, out var p) ? p.ToString() : null;
        var unit = Property("unitLabel") ?? Property("unit");
        var addUnit = !string.IsNullOrEmpty(unit) && !label.Contains($"({unit})") && !label.Contains($"（{unit}）");
        var header = showLabel ? label + (addUnit ? $" ({unit})" : "") : null;
        switch (Property("kind"))
        {
            case "toggle":
                var toggle = AppearanceControls.Toggle(label);
                _read = () => toggle.IsOn = _value.GetBoolean();
                toggle.Toggled += (_, _) => Publish(toggle.IsOn);
                Identify(toggle, label, id); _body.Children.Add(toggle);
                if (Property("qualifier") is { } qualifier) Caption(qualifier);
                break;
            case "choice": case "font":
                var combo = new ComboBox { Header = header, HorizontalAlignment = HorizontalAlignment.Stretch };
                var choices = Property("kind") == "font" && fonts.ValueKind == JsonValueKind.Array ? fonts : field.GetProperty("choices");
                foreach (var choice in choices.EnumerateArray())
                {
                    var option = choice.GetProperty("value");
                    var item = new ComboBoxItem { Content = choice.GetProperty("label").GetString(), Tag = option };
                    if (Property("kind") == "font") item.FontFamily = new FontFamily(option.GetString()!);
                    combo.Items.Add(item);
                }
                _read = () =>
                {
                    var item = combo.Items.Cast<ComboBoxItem>().FirstOrDefault(i => ((JsonElement)i.Tag).ToString() == _value.ToString());
                    if (item is null) { item = new ComboBoxItem { Content = _value.ToString(), Tag = _value }; combo.Items.Add(item); }
                    combo.SelectedItem = item;
                };
                combo.SelectionChanged += (_, _) => { if (combo.SelectedItem is ComboBoxItem item) Publish((JsonElement)item.Tag); };
                Identify(combo, label, id); _body.Children.Add(combo); break;
            case "number" when value.ValueKind == JsonValueKind.Number:
                BuildNumber(field, id, label, header, inputChanged, slider); break;
            case "color":
                if (header is not null) _body.Children.Add(new TextBlock { Text = header, TextWrapping = TextWrapping.Wrap });
                BuildColor(id, label, !field.TryGetProperty("allowAlpha", out var alpha) || alpha.GetBoolean(), inputChanged, confirmColor); break;
            default:
                var input = new TextBox { Header = header, AcceptsReturn = id == "description", TextWrapping = TextWrapping.Wrap };
                _read = () => input.Text = _value.ValueKind == JsonValueKind.String ? _value.GetString() : _value.GetRawText();
                _flush = () =>
                {
                    var text = id == "name" ? input.Text.Trim() : input.Text;
                    if (id == "name" && (text.Length is 0 or > 64 || text.Any(char.IsControl)))
                    { Error(UiLanguage.Text("ThemeEditor_InvalidName")); return; }
                    if (_value.ValueKind is JsonValueKind.Array or JsonValueKind.Object)
                    {
                        try { using var parsed = JsonDocument.Parse(text); Publish(parsed.RootElement.Clone()); }
                        catch (JsonException error) { Error(error.Message); }
                    }
                    else Publish(text);
                };
                WireText(input, inputChanged); Identify(input, label, id); _body.Children.Add(input); break;
        }
        if (showScope && Property("scope") is { } scope) Caption(scope);
        _body.Children.Add(_error); Read(value);
    }

    private bool Active => !_syncing && IsEnabled && _current();
    internal void Flush() { if (Active) _flush(); }
    internal void Read(JsonElement value)
    {
        _syncing = true;
        try { _value = value; _read(); }
        finally { _syncing = false; }
    }

    private async void Publish<T>(T input)
    {
        if (!Active) return;
        Error(null);
        var next = JsonSerializer.SerializeToElement(input);
        if (JsonElement.DeepEquals(next, _value)) return;
        _value = next;
        await _commit(next);
    }

    private void Error(string? message)
    {
        if (_error.Text == (message ?? "")) return;
        _error.Text = message ?? ""; _error.Visibility = message is null ? Visibility.Collapsed : Visibility.Visible;
        _validation?.Invoke(message);
    }

    private static void Identify(FrameworkElement element, string label, string id)
    { AutomationProperties.SetName(element, label); AutomationProperties.SetAutomationId(element, id); }

    private void Caption(string text) => _body.Children.Add(new TextBlock { Text = text, FontSize = 12, Opacity = .72, TextWrapping = TextWrapping.Wrap });

    private void WireText(TextBox input, Action? changed)
    {
        input.TextChanged += (_, _) => { if (Active) changed?.Invoke(); };
        input.LostFocus += (_, _) => Flush();
        input.KeyDown += (_, args) => { if (args.Key == VirtualKey.Enter && !input.AcceptsReturn) Flush(); };
    }

    private void BuildColor(string id, string label, bool alpha, Action? changed, Func<Task>? confirmed)
    {
        var row = new Grid { ColumnSpacing = 6 };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new ColumnDefinition());
        var chip = new Border { Width = 20, Height = 16, CornerRadius = new CornerRadius(3) };
        var flyout = new Flyout();
        var button = new Button { Content = chip, Padding = new Thickness(5), Flyout = flyout };
        var hex = new TextBox { MinWidth = 0, FontSize = 13, Padding = new Thickness(6, 4, 6, 4) };
        var pickerLabel = UiLanguage.Text("ThemeEditorDialog_Fields_ColorField_C11330B852") + label;
        Identify(button, pickerLabel, id + ".picker"); ToolTipService.SetToolTip(button, pickerLabel);
        Identify(hex, label + " HEX", id);
        _read = () =>
        {
            hex.Text = _value.GetString()!;
            chip.Background = hex.Text.Length == 0 ? null : new SolidColorBrush(AppearanceControls.ParseColor(hex.Text));
        };
        _flush = () =>
        {
            var text = hex.Text.Trim();
            if (!Regex.IsMatch(text, alpha ? @"\A#[a-fA-F0-9]{6}([a-fA-F0-9]{2})?\z" : @"\A#[a-fA-F0-9]{6}\z"))
            { Error(alpha ? UiLanguage.Text("ThemeEditorDialog_Fields_ColorField_1E991AA480") : "#RRGGBB"); return; }
            chip.Background = new SolidColorBrush(AppearanceControls.ParseColor(text));
            if (string.Equals(text, _value.GetString(), StringComparison.OrdinalIgnoreCase)) Error(null);
            else Publish(text.ToUpperInvariant());
        };
        WireText(hex, changed);
        flyout.Opening += (_, _) =>
        {
            PickerOpen = true;
            var picker = new ColorPicker { IsAlphaEnabled = alpha,
                IsColorChannelTextInputVisible = false, IsHexInputVisible = false, MaxWidth = 260 };
            if (_value.GetString() is { Length: > 0 } initial) picker.Color = AppearanceControls.ParseColor(initial);
            var apply = new Button { Content = UiLanguage.Text("PreviewQuality_Apply"), HorizontalAlignment = HorizontalAlignment.Right };
            Identify(apply, apply.Content + " " + label, id + ".apply");
            var body = new StackPanel { Spacing = 6 }; body.Children.Add(picker); body.Children.Add(apply); flyout.Content = body;
            apply.Click += async (_, _) =>
            {
                if (!PickerOpen || !Active || flyout.Content != body) return;
                var c = picker.Color;
                hex.Text = $"#{c.R:X2}{c.G:X2}{c.B:X2}" + (alpha && (c.A != 255 || _value.GetString()!.Length == 9) ? $"{c.A:X2}" : "");
                var previous = _value;
                Flush(); flyout.Hide();
                if (confirmed is not null && !JsonElement.DeepEquals(_value, previous)) await confirmed();
            };
        };
        flyout.Closed += (_, _) => PickerOpen = false;
        Unloaded += (_, _) => { if (PickerOpen) flyout.Hide(); };
        row.Children.Add(button); Grid.SetColumn(hex, 1); row.Children.Add(hex); _body.Children.Add(row);
    }

    private void BuildNumber(JsonElement field, string id, string label, string? header, Action? changed, bool slider)
    {
        double Bound(string key, double fallback) => field.TryGetProperty(key, out var bound) && bound.ValueKind == JsonValueKind.Number ? bound.GetDouble() : fallback;
        var low = Bound("low", 0); var high = Bound("high", 100000);
        var unit = field.TryGetProperty("unit", out var suffix) ? suffix.GetString() : null;
        var step = Bound("step", unit is "m" or "%" ? 1 : .1);
        var number = new NumberBox { Header = header, SmallChange = step, MinWidth = 0, ValidationMode = NumberBoxValidationMode.Disabled,
            SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact, HorizontalAlignment = HorizontalAlignment.Stretch };
        Identify(number, label, id);
        var edited = false;
        var range = slider ? new Slider { Minimum = low, Maximum = high, StepFrequency = step, MinWidth = 0 } : null;
        void Accept(double next)
        {
            if (!Active) return;
            if (!double.IsFinite(next) || ((next < low || next > high) && next != _value.GetDouble()))
            { Error(UiLanguage.Format("ThemeEditorDialog_Fields_MakeField_66FE53367D", low, high)); return; }
            edited = false; _syncing = true;
            try { if (range is not null) range.Value = next; number.Value = next; }
            finally { _syncing = false; }
            if (step >= 1 && field.TryGetProperty("step", out _) && _value.TryGetInt64(out _)) Publish((long)Math.Round(next));
            else Publish(next);
        }
        _read = () =>
        {
            var n = _value.GetDouble(); number.Minimum = Math.Min(low, n); number.Maximum = Math.Max(high, n);
            number.Value = n; if (range is not null) range.Value = n; edited = false;
        };
        _flush = () =>
        {
            if (!edited) return;
            if (double.TryParse(number.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out var n)) Accept(n);
            else Error(label + UiLanguage.Text("ThemeEditorDialog_Fields_MakeField_6A2DEA0DF7"));
        };
        number.RegisterPropertyChangedCallback(NumberBox.TextProperty, (_, _) =>
        {
            if (!Active || number.FocusState == FocusState.Unfocused) return;
            edited = true; changed?.Invoke();
        });
        number.ValueChanged += (_, args) => { if (Active && double.IsFinite(args.NewValue) && args.NewValue != _value.GetDouble()) Accept(args.NewValue); };
        number.LostFocus += (_, _) => Flush();
        _body.Children.Add(number);
        if (range is null) return;
        Identify(range, label, id + ".slider"); _body.Children.Add(range);
        bool dragging = false;
        range.AddHandler(UIElement.PointerPressedEvent, new PointerEventHandler((_, _) => dragging = true), true);
        void Finish() { if (dragging) { dragging = false; Accept(range.Value); } }
        range.AddHandler(UIElement.PointerReleasedEvent, new PointerEventHandler((_, _) => Finish()), true);
        range.PointerCaptureLost += (_, _) => Finish();
        range.ValueChanged += (_, args) => { if (Active && !dragging) Accept(args.NewValue); };
    }
}
