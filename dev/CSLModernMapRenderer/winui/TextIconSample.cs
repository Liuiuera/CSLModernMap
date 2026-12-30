using System.Numerics;
using Microsoft.Graphics.Canvas;
using Microsoft.Graphics.Canvas.Geometry;
using Microsoft.Graphics.Canvas.Text;
using Microsoft.UI.Composition;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Hosting;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Microsoft.UI.Xaml.Shapes;
using Windows.Foundation;
using Windows.UI;

namespace CSLModernMapWinUI;

internal sealed class TextIconSample : UserControl
{
    private readonly record struct LabelStyle(string Font, float Size, Color Fill, float Stroke, Color Outline);
    private readonly Canvas _foreground = new() { IsHitTestVisible = false };
    private readonly string _kind;
    private readonly string _name;
    private readonly FrameworkElement? _symbol;
    private readonly string? _asset;
    private ShapeVisual? _labelVisual;
    private LabelStyle? _label;
    private float _symbolSize;
    private string? _iconSet;

    internal TextIconSample(string kind, string name)
    {
        _kind = kind;
        _name = name;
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
        }
        if (_symbol is not null) _foreground.Children.Add(_symbol);
        _foreground.SizeChanged += (_, _) => DrawForeground();
    }

    internal void Update(bool showSymbol, bool showName, string font, double size, string color,
        double stroke, string outline, double symbolSize, string iconSet)
    {
        var visibleSymbolSize = _symbol is not null && showSymbol && symbolSize > 0
            ? (float)Math.Clamp(symbolSize, 1, 42) : 0;
        if (_symbol is not null)
        {
            _symbol.Visibility = visibleSymbolSize > 0 ? Visibility.Visible : Visibility.Collapsed;
            _symbol.Width = _symbol.Height = visibleSymbolSize;
            if (_symbol is Image image && _iconSet != iconSet)
            {
                _iconSet = iconSet;
                image.Source = new BitmapImage(new Uri($"ms-appx:///Assets/TextIconSamples/{iconSet}/mi-{_asset}.png"));
            }
        }
        LabelStyle? label = showName && size > 0
            ? new(font, (float)Math.Clamp(size, 1, 36), AppearanceControls.ParseColor(color),
                (float)Math.Clamp(stroke, 0, 5), AppearanceControls.ParseColor(outline))
            : null;
        if (_label == label && _symbolSize == visibleSymbolSize) return;
        _label = label;
        _symbolSize = visibleSymbolSize;
        AutomationProperties.SetName(this, label is null ? "" : _name);
        DrawForeground();
    }

    private void DrawForeground()
    {
        var size = new Vector2((float)_foreground.ActualWidth, (float)_foreground.ActualHeight);
        if (size.X <= 0 || size.Y <= 0) return;

        var horizontal = _kind == "station";
        var axis = horizontal ? Vector2.UnitX : Vector2.UnitY;
        var gap = horizontal ? 5f : 2f;
        var symbolSpan = _symbolSize > 0 ? _symbolSize + gap : 0;
        var labelSize = Vector2.Zero;
        if (_label is { } label)
            labelSize = DrawLabel(label, size, axis * symbolSpan);
        else if (_labelVisual is not null)
            _labelVisual.IsVisible = false;

        if (_symbol is not null && _symbolSize > 0)
        {
            var labelSpan = horizontal ? labelSize.X : labelSize.Y;
            var origin = (size - new Vector2(_symbolSize)) / 2;
            if (labelSpan > 0) origin -= axis * ((labelSpan + gap) / 2);
            Canvas.SetLeft(_symbol, origin.X);
            Canvas.SetTop(_symbol, origin.Y);
        }
    }

    private Vector2 DrawLabel(LabelStyle label, Vector2 size, Vector2 symbolSpan)
    {
        var available = size - symbolSpan - new Vector2(16, 6);
        if (available.X <= 0 || available.Y <= 0)
        {
            if (_labelVisual is not null) _labelVisual.IsVisible = false;
            return Vector2.Zero;
        }
        var textWidth = Math.Max(1, available.X - 2 * label.Stroke);
        var textHeight = Math.Max(1, available.Y - 2 * label.Stroke);
        using var format = new CanvasTextFormat
        {
            FontFamily = label.Font, FontSize = label.Size,
            HorizontalAlignment = CanvasHorizontalAlignment.Center,
            WordWrapping = CanvasWordWrapping.Wrap,
            TrimmingGranularity = CanvasTextTrimmingGranularity.Character,
            TrimmingSign = CanvasTrimmingSign.Ellipsis,
        };
        using var layout = new CanvasTextLayout(CanvasDevice.GetSharedDevice(), _name, format, textWidth, textHeight);
        var lines = layout.LineMetrics;
        if (lines.Length > 2)
            layout.RequestedSize = new Size(textWidth, Math.Min(textHeight, lines[0].Height + lines[1].Height));

        using var geometry = CanvasGeometry.CreateText(layout);
        var bounds = geometry.ComputeBounds();
        var inkSize = new Vector2((float)bounds.Width, (float)bounds.Height) + new Vector2(2 * label.Stroke);
        if (bounds.Width <= 0 || bounds.Height <= 0)
        {
            if (_labelVisual is not null) _labelVisual.IsVisible = false;
            return Vector2.Zero;
        }

        var compositor = ElementCompositionPreview.GetElementVisual(_foreground).Compositor;
        var path = compositor.CreatePathGeometry(new CompositionPath(geometry));
        var group = compositor.CreateContainerShape();
        // Paint the outline underneath the fill so thin glyphs keep their original weight.
        if (label.Stroke > 0)
        {
            var outline = compositor.CreateSpriteShape(path);
            outline.StrokeBrush = compositor.CreateColorBrush(label.Outline);
            outline.StrokeThickness = 2 * label.Stroke;
            outline.StrokeLineJoin = CompositionStrokeLineJoin.Round;
            group.Shapes.Add(outline);
        }
        var fill = compositor.CreateSpriteShape(path);
        fill.FillBrush = compositor.CreateColorBrush(label.Fill);
        group.Shapes.Add(fill);

        var factor = Math.Min(1, Math.Min(available.X / inkSize.X, available.Y / inkSize.Y));
        var center = new Vector2((float)(bounds.X + bounds.Width / 2), (float)(bounds.Y + bounds.Height / 2));
        group.CenterPoint = center;
        group.Offset = (size + symbolSpan) / 2 - center;
        group.Scale = new Vector2(factor);
        group.RotationAngleInDegrees = _kind == "road" ? -8 : 0;
        if (_labelVisual is null)
        {
            _labelVisual = compositor.CreateShapeVisual();
            ElementCompositionPreview.SetElementChildVisual(_foreground, _labelVisual);
        }
        _labelVisual.Size = size;
        _labelVisual.Shapes.Clear();
        _labelVisual.Shapes.Add(group);
        _labelVisual.IsVisible = true;
        return inkSize * factor;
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
