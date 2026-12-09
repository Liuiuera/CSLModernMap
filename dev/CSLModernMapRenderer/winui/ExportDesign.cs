// 组织导出界面的布局与视觉样式。
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Markup;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Automation.Peers;

namespace CSLModernMapWinUI;

internal static class ExportDesign
{
    internal static Border Card(UIElement content) => Surface(content, "CardBackgroundFillColorDefaultBrush");

    internal static TextBlock Description(string text)
    {
        var copy = Text(text);
        Secondary(copy);
        return copy;
    }

    internal static Border SettingsCard(string title, Control input, string? description = null, Symbol? icon = null) =>
        Card(SettingsRow(title, input, description, icon));

    internal static Grid SettingsRow(string title, Control input, string? description = null, Symbol? icon = null)
    {
        var copy = new StackPanel { Spacing = 3, VerticalAlignment = VerticalAlignment.Center };
        copy.Children.Add(Text(title));
        if (description is not null) copy.Children.Add(Description(description));
        AutomationProperties.SetName(input, title);
        if (description is not null) AutomationProperties.SetHelpText(input, description);
        var row = new Grid { ColumnSpacing = 16, RowSpacing = 6 };
        if (icon is { } symbol)
        {
            var leading = new SymbolIcon(symbol) { VerticalAlignment = VerticalAlignment.Center };
            AutomationProperties.SetAccessibilityView(leading, AccessibilityView.Raw);
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            row.Children.Add(leading);
        }
        var textColumn = row.ColumnDefinitions.Count;
        row.ColumnDefinitions.Add(new ColumnDefinition());
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        row.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        Grid.SetColumn(copy, textColumn);
        row.Children.Add(copy);
        row.Children.Add(input);
        input.VerticalAlignment = VerticalAlignment.Center;
        void Arrange(bool stacked)
        {
            Grid.SetColumnSpan(copy, stacked ? 2 : 1);
            Grid.SetColumn(input, stacked ? textColumn : textColumn + 1);
            Grid.SetRow(input, stacked ? 1 : 0);
            Grid.SetColumnSpan(input, stacked ? 2 : 1);
            input.HorizontalAlignment = stacked ? HorizontalAlignment.Left : HorizontalAlignment.Right;
            row.RowSpacing = stacked ? 6 : 0;
        }
        Arrange(false);
        row.SizeChanged += (_, args) => Arrange(args.NewSize.Width < 360);
        return row;
    }

    internal static Border Divider(UIElement content, double topPadding = 12)
    {
        var border = (Border)XamlReader.Load("""
            <Border xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
                BorderBrush="{ThemeResource CardStrokeColorDefaultBrush}"
                BorderThickness="0,1,0,0" />
            """);
        border.Child = content;
        border.Padding = new Thickness(0, topPadding, 0, 0);
        return border;
    }

    internal static void Secondary(TextBlock text)
    {
        text.FontSize = 12;
        var resource = (TextBlock)XamlReader.Load("""
            <TextBlock xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
                ><TextBlock.Style><Style TargetType="TextBlock">
                <Setter Property="Foreground" Value="{ThemeResource TextFillColorSecondaryBrush}" />
                </Style></TextBlock.Style></TextBlock>
            """);
        text.Style = resource.Style;
    }

    internal static Border Surface(UIElement content, string brush)
    {
        var card = (Border)XamlReader.Load($$"""
            <Border xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
                Background="{ThemeResource {{brush}}}" BorderBrush="{ThemeResource CardStrokeColorDefaultBrush}"
                BorderThickness="1" CornerRadius="8" Padding="12" />
            """);
        card.Child = content;
        return card;
    }

    internal static TextBlock Text(string text, bool heading = false) => new()
    {
        Text = text, TextWrapping = TextWrapping.Wrap,
        FontSize = heading ? 16 : 14,
        FontWeight = heading ? Microsoft.UI.Text.FontWeights.SemiBold : Microsoft.UI.Text.FontWeights.Normal,
    };

    internal static StackPanel Group(string title)
    {
        var body = new StackPanel { Spacing = 8 };
        body.Children.Add(Text(title, true));
        return body;
    }

    internal static Grid InlineField(FrameworkElement input, TextBlock detail)
    {
        var row = new Grid { ColumnSpacing = 12 };
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        detail.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(detail, 1);
        row.Children.Add(input);
        row.Children.Add(detail);
        return row;
    }
}
