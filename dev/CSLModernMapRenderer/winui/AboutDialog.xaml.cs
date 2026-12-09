// 显示查看器的构建信息和项目链接。
using System.Globalization;
using System.Reflection;
using System.Text.Json;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

public sealed partial class AboutDialog : ContentDialog
{
    internal AboutDialog()
    {
        InitializeComponent();
        var assembly = typeof(AboutDialog).Assembly;
        using var manifest = assembly.GetManifestResourceStream("CSLModernMap.version.json")!;
        using var version = JsonDocument.Parse(manifest);
        ReleaseVersion.Text = UiLanguage.Format("About_Version", version.RootElement.GetProperty("version").GetString());
        var informationalVersion = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
        var timestamp = informationalVersion?.Split('+', 2).ElementAtOrDefault(1);
        BuildDate.Text = DateTime.TryParseExact(timestamp, "yyyyMMdd.HHmmss", CultureInfo.InvariantCulture,
            DateTimeStyles.None, out var buildDate)
            ? UiLanguage.Format("About_BuildDate", buildDate)
            : UiLanguage.Text("About_BuildUnavailable");

        var notesKey = UiLanguage.Language is "zh-CN" or "zh-TW" ? "changenote_zh" : "changenote_en";
        NotesText.Text = version.RootElement.GetProperty(notesKey).GetString();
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
