using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;

namespace CSLModernMapWinUI;

internal readonly record struct GrowthPlayback(int Start, int End, int DurationMs)
{
    internal static GrowthPlayback Default => new(0, 100, 3000);

    internal int StageAt(TimeSpan elapsed) =>
        Start + (int)((End - Start) * Math.Min(1, elapsed.TotalMilliseconds / DurationMs));
}

internal sealed class GrowthPlaybackFields : StackPanel
{
    private readonly TextBlock _error = new() { TextWrapping = TextWrapping.Wrap, Visibility = Visibility.Collapsed };
    internal NumberBox Start { get; }
    internal NumberBox End { get; }
    internal NumberBox Seconds { get; }
    internal event Action? Changed;

    internal GrowthPlaybackFields(GrowthPlayback playback)
    {
        Spacing = 8;
        Start = Field("Growth_StartProgress", 0, 100, playback.Start, 1);
        End = Field("Growth_EndProgress", 0, 100, playback.End, 1);
        Seconds = Field("Growth_Duration", 0.5, 60, playback.DurationMs / 1000.0, 0.1);
        var fields = new Grid { ColumnSpacing = 10 };
        foreach (var box in new[] { Start, End, Seconds })
        {
            Grid.SetColumn(box, fields.ColumnDefinitions.Count);
            fields.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            fields.Children.Add(box);
            box.ValueChanged += (_, _) =>
            {
                _error.Visibility = Value is null ? Visibility.Visible : Visibility.Collapsed;
                Changed?.Invoke();
            };
        }
        _error.Text = UiLanguage.Text("Growth_InvalidPlayback");
        Children.Add(fields);
        Children.Add(_error);
    }

    internal GrowthPlayback? Value
    {
        get
        {
            double start = Start.Value, end = End.Value, seconds = Seconds.Value;
            if (!(start >= 0 && end <= 100 && start < end) || start != Math.Truncate(start) || end != Math.Truncate(end) ||
                !(seconds >= 0.5 && seconds <= 60) || Math.Abs(seconds - Math.Round(seconds, 1)) > 1e-8)
                return null;
            return new GrowthPlayback((int)start, (int)end, (int)Math.Round(seconds * 1000));
        }
    }

    private static NumberBox Field(string key, double min, double max, double value, double step)
    {
        var header = UiLanguage.Text(key);
        var box = new NumberBox { Header = new TextBlock { Text = header, TextWrapping = TextWrapping.Wrap },
            Minimum = min, Maximum = max, Value = value, SmallChange = step, SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Compact };
        AutomationProperties.SetName(box, header);
        AutomationProperties.SetAutomationId(box, key);
        return box;
    }
}
