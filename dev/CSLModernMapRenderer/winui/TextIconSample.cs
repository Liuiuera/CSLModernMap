using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Shapes;
using Windows.Foundation;

namespace CSLModernMapWinUI;

internal sealed class TextIconSample : UserControl
{
    private static readonly (int X, int Y)[] HaloOffsets =
        [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)];

    private readonly StackPanel _foreground = new()
        { HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center,
            Spacing = 2, Padding = new Thickness(8, 0, 8, 0) };
    private readonly Grid _label = new();
    private readonly TextBlock _text;
    private readonly TextBlock[] _halo;
    private readonly FrameworkElement? _symbol;
    private readonly string? _asset;
    private string? _iconSet;

    internal TextIconSample(string kind, string name)
    {
        Height = 74;
        HorizontalContentAlignment = HorizontalAlignment.Stretch;
        VerticalContentAlignment = VerticalAlignment.Stretch;
        var map = new Grid { Background = Brush("#EAE9DF") };
        Content = new Border { CornerRadius = new CornerRadius(6), Child = map };
        map.Children.Add(new Viewbox { Stretch = Stretch.Fill, Child = MapBackground(kind) });
        map.Children.Add(_foreground);
        _asset = kind switch
        {
            "transit" => "bus-station", "facility" => "hospital", "ordinary" => "book-store", "area" => "park", _ => null,
        };
        if (_asset is not null)
            _symbol = new Image { HorizontalAlignment = HorizontalAlignment.Center };
        else if (kind == "station")
        {
            _symbol = new Ellipse { Fill = Brush("#FFFFFF"), Stroke = Brush("#317C9E"), StrokeThickness = 2,
                HorizontalAlignment = HorizontalAlignment.Center };
            _foreground.Orientation = Orientation.Horizontal;
            _foreground.Spacing = 5;
        }
        if (_symbol is not null) _foreground.Children.Add(_symbol);
        _foreground.Children.Add(_label);
        TextBlock Text() => new() { Text = name, TextWrapping = TextWrapping.Wrap, MaxLines = 2,
            TextTrimming = TextTrimming.CharacterEllipsis, TextAlignment = TextAlignment.Center,
            VerticalAlignment = VerticalAlignment.Center };
        _halo = HaloOffsets.Select(_ => Text()).ToArray();
        foreach (var copy in _halo)
        {
            AutomationProperties.SetAccessibilityView(copy, AccessibilityView.Raw);
            _label.Children.Add(copy);
        }
        _text = Text(); _label.Children.Add(_text);
        if (kind == "road")
        {
            _label.RenderTransformOrigin = new Point(.5, .5);
            _label.RenderTransform = new RotateTransform { Angle = -8 };
        }
    }

    internal void Update(bool showSymbol, bool showName, string font, double size, string color,
        double stroke, string outline, double symbolSize, string iconSet)
    {
        if (_symbol is not null)
        {
            _symbol.Visibility = showSymbol && symbolSize > 0 ? Visibility.Visible : Visibility.Collapsed;
            _symbol.Width = _symbol.Height = Math.Clamp(symbolSize, 1, 42);
            if (_symbol is Image image && _iconSet != iconSet)
            {
                _iconSet = iconSet;
                image.Source = new BitmapImage(new Uri($"ms-appx:///Assets/TextIconSamples/{iconSet}/mi-{_asset}.png"));
            }
        }
        _label.Visibility = showName && size > 0 ? Visibility.Visible : Visibility.Collapsed;
        var family = new FontFamily(font);
        foreach (var copy in _halo.Append(_text))
        {
            copy.FontFamily = family;
            copy.FontSize = Math.Clamp(size, 1, 36);
        }
        _text.Foreground = Brush(color);
        var halo = Brush(outline);
        var radius = Math.Min(stroke, 5);
        for (var i = 0; i < _halo.Length; i++)
        {
            _halo[i].Visibility = radius > 0 ? Visibility.Visible : Visibility.Collapsed;
            _halo[i].Foreground = halo;
            var (x, y) = HaloOffsets[i];
            _halo[i].RenderTransform = new TranslateTransform { X = x * radius, Y = y * radius };
        }
    }

    private static Canvas MapBackground(string kind)
    {
        var map = new Canvas { Width = 180, Height = 74 };
        void Line(double x1, double y1, double x2, double y2, string color, double width) =>
            map.Children.Add(new Line { X1 = x1, Y1 = y1, X2 = x2, Y2 = y2, Stroke = Brush(color), StrokeThickness = width });
        void Area(string color, params Point[] points)
        {
            var area = new Polygon { Fill = Brush(color) };
            foreach (var point in points) area.Points.Add(point);
            map.Children.Add(area);
        }
        Area("#B9DAE7", new(155, 0), new(180, 0), new(180, 74), new(141, 74), new(160, 37));
        Area("#CEE0B8", new(39, 6), new(73, 9), new(66, 28), new(34, 26));
        if (kind is "district" or "area")
            Area("#D8E6C2", new(50, 24), new(136, 11), new(146, 41), new(124, 67), new(61, 63));
        foreach (var (x, y, width, height) in new[] { (10, 10, 15, 8), (13, 22, 11, 8), (84, 8, 18, 10),
                     (105, 8, 13, 8), (24, 54, 18, 9), (58, 58, 14, 8), (106, 58, 16, 9), (126, 50, 10, 8) })
        {
            var block = new Rectangle { Width = width, Height = height, Fill = Brush("#D3D2C9") };
            Canvas.SetLeft(block, x); Canvas.SetTop(block, y);
            map.Children.Add(block);
        }
        Line(28, 0, 51, 74, "#FCFCF7", 4);
        Line(123, 0, 99, 74, "#FCFCF7", 4);
        Line(0, 49, 165, 26, "#C6B98F", 12);
        Line(0, 49, 165, 26, "#FBF3D6", 9);
        if (kind == "station") Line(0, 36, 180, 36, "#317C9E", 3);
        return map;
    }

    private static SolidColorBrush Brush(string color) => new(AppearanceControls.ParseColor(color));
}
