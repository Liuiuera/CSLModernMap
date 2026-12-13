// 显示查看器的构建信息和项目链接。
using System.Globalization;
using System.Reflection;
using System.Text.Json;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

public sealed partial class AboutDialog : ContentDialog
{
    private static readonly (string Version, DateTime? Date, string Chinese, string English) Build = ReadBuild();

    private static (string, DateTime?, string, string) ReadBuild()
    {
        var assembly = typeof(AboutDialog).Assembly;
        using var manifest = assembly.GetManifestResourceStream("CSLModernMap.version.json")!;
        using var version = JsonDocument.Parse(manifest);
        var root = version.RootElement;
        var timestamp = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion
            .Split('+', 2).ElementAtOrDefault(1);
        return (root.GetProperty("version").GetString()!,
            DateTime.TryParseExact(timestamp, "yyyyMMdd.HHmmss", CultureInfo.InvariantCulture,
                DateTimeStyles.None, out var date) ? date : null,
            root.GetProperty("changenote_zh").GetString()!, root.GetProperty("changenote_en").GetString()!);
    }

    internal AboutDialog()
    {
        InitializeComponent();
        ReleaseVersion.Text = UiLanguage.Format("About_Version", Build.Version);
        BuildDate.Text = Build.Date is { } date ? UiLanguage.Format("About_BuildDate", date)
            : UiLanguage.Text("About_BuildUnavailable");
        NotesText.Text = UiLanguage.Language is "zh-CN" or "zh-TW" ? Build.Chinese : Build.English;
        Title = UiLanguage.Text("MainWindow_xaml_BuildRibbon_52D25A9E30");
        Description.Text = UiLanguage.Text("About_Description");
        Credits.Text = UiLanguage.Text("About_Credits");
        LicenseLink.Content = UiLanguage.Text("About_License");
        UpdateHeading.Text = UiLanguage.Text("About_CheckUpdates");
        UpdateHelp.Text = UiLanguage.Text("About_UpdateHelp");
        ReleaseNotes.Header = UiLanguage.Text("About_ReleaseNotes");
        CloseButtonText = UiLanguage.Text("LanguageNotice_Close");
        DefaultButton = ContentDialogButton.Close;
    }
}
