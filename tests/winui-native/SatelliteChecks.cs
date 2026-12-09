using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text.Json;
using System.Text.Json.Nodes;
using CSLModernMapWinUI;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation.Peers;
using Microsoft.UI.Xaml.Automation.Provider;
using Microsoft.UI.Xaml.Controls;
using Microsoft.Web.WebView2.Core;
using RibbonSpace.Controls;

namespace RibbonChecks;

internal sealed class SatelliteChecks : App
{
    private static string ResultPath => Path.Combine(UserData.DirectoryPath, "satellite-checks.log");

    [STAThread]
    public static int Main()
    {
        WinRT.ComWrappersSupport.InitializeComWrappers();
        Application.Start(_ =>
        {
            SynchronizationContext.SetSynchronizationContext(
                new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
            new SatelliteChecks();
        });
        return Environment.ExitCode;
    }

    protected override async void OnLaunched(LaunchActivatedEventArgs args)
    {
        try
        {
            await CheckSatelliteAsync(Environment.GetCommandLineArgs()[1]);
        }
        catch (Exception error)
        {
            File.AppendAllText(ResultPath, error.ToString());
            Environment.ExitCode = 1;
        }
        finally { Exit(); }
    }

    private static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static IEnumerable<T> Descendants<T>(DependencyObject root) where T : DependencyObject
    {
        for (int i = 0; i < VisualTreeHelper.GetChildrenCount(root); i++)
        {
            var child = VisualTreeHelper.GetChild(root, i);
            if (child is T match) yield return match;
            foreach (var descendant in Descendants<T>(child)) yield return descendant;
        }
    }

    private static async Task CaptureAsync(FrameworkElement element, string filename)
    {
        var bitmap = new RenderTargetBitmap();
        await bitmap.RenderAsync(element);
        var pixels = await bitmap.GetPixelsAsync();
        Require(pixels.Length > 0, "Empty dialog capture");
        using var file = File.Create(Path.Combine(UserData.DirectoryPath, filename));
        using var stream = file.AsRandomAccessStream();
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, stream);
        encoder.SetPixelData(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied,
            (uint)bitmap.PixelWidth, (uint)bitmap.PixelHeight, 96, 96, pixels.ToArray());
        await encoder.FlushAsync();
    }

    private static async Task CheckSatelliteAsync(string source)
    {
        var type = typeof(MainWindow);
        const BindingFlags flags = BindingFlags.Instance | BindingFlags.NonPublic;
        var directory = UserData.DirectoryPath;
        UserData.MarkDraftWelcomeSeen(directory);
        UserData.WriteRibbonLayout(directory, new("Classic", "AlwaysShow", true));
        var engine = new EngineClient();
        await engine.StartAsync("python", "main.py engine", Environment.GetCommandLineArgs()[2]);
        UiLanguage.Configure(await engine.RequestAsync("getUiMetadata"));
        var window = new MainWindow(new[] { source }, engine, null);
        object? Get(string name) => type.GetField(name, flags)!.GetValue(window);
        JsonElement Snapshot() => (JsonElement)Get("_snapshot")!;
        bool Layer(string key) => Snapshot().GetProperty("layers").GetProperty(key).GetBoolean();
        Task SetLayer(string key, bool enabled) => Layer(key) == enabled ? Task.CompletedTask
            : (Task)type.GetMethod("ToggleLayerAsync", flags)!.Invoke(window, new object[] { key })!;
        Task SetTheme(string theme) => (Task)type.GetMethod("SetMapThemeAsync", flags)!.Invoke(window, new object[] { theme })!;
        ContentDialog? Guidance() => (ContentDialog?)Get("_satelliteGuidanceDialog");
        void PressGuidance(bool apply) => ((IInvokeProvider)FrameworkElementAutomationPeer.CreatePeerForElement(
            Descendants<Button>(Guidance()!).Single(button => button.Name == (apply ? "PrimaryButton" : "CloseButton")))
            .GetPattern(PatternInterface.Invoke)).Invoke();
        async Task Wait(Func<bool> ready, string stage)
        {
            File.AppendAllText(ResultPath, stage + "\n");
            var deadline = DateTime.UtcNow.AddMinutes(2);
            while (!ready())
            {
                if (DateTime.UtcNow > deadline) throw new TimeoutException(stage);
                await Task.Delay(100);
            }
        }
        window.AppWindow.MoveAndResize(new Windows.Graphics.RectInt32(-20000, -20000, 1200, 900));
        window.AppWindow.Show(false);
        try
        {
            await Wait(() => Snapshot().ValueKind == JsonValueKind.Object && Snapshot().GetProperty("hasDocument").GetBoolean()
                && (bool)Get("_documentEnabled")!, "Open satellite map");
            var buttons = (Dictionary<string, RibbonSplitButton>)Get("_layerButtons")!;
            var button = buttons["satellite"];
            bool Presented() => Get("_presentedGuideScene") is ValueTuple<string, int> scene && scene.Item1 == (string?)Get("_sceneId") && scene.Item2 == (int)Get("_revision")!;
            await Wait(Presented, "Initial complete map presentation");
            await Task.Delay(1500);
            var web = (WebView2)Get("MapView")!;
            await web.CoreWebView2.ExecuteScriptAsync("document.querySelector('.preview-guide-confirm')?.click()");
            Require(await web.CoreWebView2.ExecuteScriptAsync("Boolean(document.querySelector('.preview-guide[open]'))") == "false",
                "Map guide dismissed before captures");
            Require(button.IsEnabled && !Snapshot().GetProperty("layers").GetProperty("satellite").GetBoolean(), "Satellite available and initially off");
            await SetLayer("terrain", true);
            var original = Snapshot().GetProperty("layers").Clone();
            var originalTheme = Snapshot().GetProperty("theme").GetString();
            var initialRevision = (int)Get("_revision")!;
            var invoker = (IInvokeProvider)FrameworkElementAutomationPeer.CreatePeerForElement(button).GetPattern(PatternInterface.Invoke);
            invoker.Invoke();
            await Wait(() => Snapshot().GetProperty("layers").GetProperty("satellite").GetBoolean(), "Enable satellite");
            await Wait(() => Guidance() is { IsLoaded: true }, "Layer enable opens guidance");
            Require(!Layer("terrain"), "Enabling imagery turns terrain off before recommendations");
            foreach (var item in original.EnumerateObject().Where(item => item.Name is not ("satellite" or "terrain")))
                Require(Snapshot().GetProperty("layers").GetProperty(item.Name).GetBoolean() == item.Value.GetBoolean(), "Enable preserves layer: " + item.Name);
            Require(Guidance()!.PrimaryButtonText.Length > 0 && Guidance()!.CloseButtonText.Length > 0,
                "Guidance offers Apply and Keep");
            Require(Guidance()!.DefaultButton == ContentDialogButton.Primary, "Apply is the emphasized default action");
            var details = Descendants<Expander>(Guidance()!).Single();
            Require(!details.IsExpanded, "Adjustment details start collapsed");
            var primary = Descendants<Button>(Guidance()!).Single(button => button.Name == "PrimaryButton");
            var close = Descendants<Button>(Guidance()!).Single(button => button.Name == "CloseButton");
            Require(primary.Background is Microsoft.UI.Xaml.Media.SolidColorBrush accent &&
                close.Background is Microsoft.UI.Xaml.Media.SolidColorBrush neutral && accent.Color != neutral.Color,
                "Apply has a distinct accent fill");
            await CaptureAsync(Guidance()!, "satellite-guidance.png");
            details.IsExpanded = true;
            await Task.Delay(250);
            await CaptureAsync(Guidance()!, "satellite-guidance-details.png");
            details.IsExpanded = false;
            PressGuidance(false);
            await (Task)Get("_layerWriteTail")!;
            Require(Guidance() is null, "Keep closes guidance");
            await Wait(() => (int)Get("_revision")! > initialRevision && Presented() && (bool)Get("_documentEnabled")!, "Satellite complete map presentation");
            await Task.Delay(2000);
            var operationError = (InfoBar)Get("OperationError")!;
            Require(!operationError.IsOpen, "Satellite rendering has no UI error: " + operationError.Title + " " + operationError.Message);
            using (var capture = File.Create(Path.Combine(Path.GetDirectoryName(ResultPath)!, "native-satellite.png")))
                await web.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, capture.AsRandomAccessStream());
            invoker.Invoke();
            await Wait(() => Guidance() is { IsLoaded: true }, "Offer to restore terrain after Skip");
            Require(Layer("satellite"), "Imagery remains enabled until exit choice");
            Require(Guidance()!.PrimaryButtonText == UiLanguage.Text("SatelliteGuidance_RestoreLayers") &&
                Guidance()!.CloseButtonText == UiLanguage.Text("SatelliteGuidance_KeepLayers"), "Exit offers Restore and Keep");
            PressGuidance(true);
            await Wait(() => !Snapshot().GetProperty("layers").GetProperty("satellite").GetBoolean(), "Disable satellite");
            await (Task)Get("_layerWriteTail")!;
            foreach (var item in original.EnumerateObject())
                Require(Layer(item.Name) == item.Value.GetBoolean(), "Restore after Skip: " + item.Name);

            var themeTask = SetTheme("satellite");
            await Wait(() => Guidance() is { IsLoaded: true }, "Theme selection opens guidance");
            Require(!Snapshot().GetProperty("layers").GetProperty("satellite").GetBoolean(), "Theme alone preserves satellite switch");
            var optional = new[] { "railway", "metro", "traffic" }.ToDictionary(key => key,
                key => Snapshot().GetProperty("layers").GetProperty(key).GetBoolean());
            PressGuidance(true);
            await Wait(() => themeTask.IsCompleted, "Apply recommended settings");
            await themeTask;
            Require(Guidance() is null, "Apply does not reopen guidance");
            foreach (var key in new[] { "satellite", "road", "poi", "label" })
                Require(Snapshot().GetProperty("layers").GetProperty(key).GetBoolean(), "Recommended enabled: " + key);
            foreach (var key in new[] { "terrain", "water", "building", "built_area", "land_use", "poi_area", "procedural_objects" })
                Require(!Snapshot().GetProperty("layers").GetProperty(key).GetBoolean(), "Recommended disabled: " + key);
            foreach (var (key, enabled) in optional)
                Require(Snapshot().GetProperty("layers").GetProperty(key).GetBoolean() == enabled, "Optional layer preserved: " + key);
            var sameTheme = SetTheme("satellite");
            await Wait(() => sameTheme.IsCompleted, "Reselect same theme without guidance");
            await sameTheme;
            Require(Guidance() is null, "Same theme has no duplicate guidance");
            await Wait(() => Presented() && (bool)Get("_documentEnabled")!, "Recommended satellite presentation");
            Require(!operationError.IsOpen, "Recommended satellite has no UI error: " + operationError.Title + " " + operationError.Message);
            using (var capture = File.Create(Path.Combine(Path.GetDirectoryName(ResultPath)!, "native-satellite-warm.png")))
                await web.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, capture.AsRandomAccessStream());

            await SetLayer("water", true);
            await SetLayer("water", false);
            var exit = SetLayer("satellite", false);
            await Wait(() => Guidance() is { IsLoaded: true }, "Restore after theme entry");
            PressGuidance(true);
            await exit;
            Require(Snapshot().GetProperty("theme").GetString() == originalTheme, "Theme entry restores the original theme");
            Require(!Layer("satellite") && !Layer("water") && Layer("terrain"), "Restore respects manual water changes");

            await SetLayer("terrain", false);
            var entry = SetLayer("satellite", true);
            await Wait(() => Guidance() is { IsLoaded: true }, "Skip suggestions with terrain initially off");
            PressGuidance(false);
            await entry;
            exit = SetLayer("satellite", false);
            await Wait(() => exit.IsCompleted || Guidance() is { IsLoaded: true }, "Unchanged settings exit immediately");
            Require(Guidance() is null, "No exit dialog when nothing was changed automatically");
            await exit;
            Require(!Layer("satellite") && !Layer("terrain"), "Skipped session preserves disabled terrain");

            entry = SetLayer("satellite", true);
            await Wait(() => Guidance() is { IsLoaded: true }, "Apply recommendations from the layer switch");
            PressGuidance(true);
            await entry;
            exit = SetLayer("satellite", false);
            await Wait(() => Guidance() is { IsLoaded: true }, "Keep current layers on exit");
            PressGuidance(false);
            await exit;
            Require(!Layer("satellite") && !Layer("terrain") && Snapshot().GetProperty("theme").GetString() == "satellite",
                "Keep closes imagery and retains the recommended settings");

            var nextTheme = originalTheme == "dark" ? "modern" : "dark";
            foreach (var restoreLayers in new[] { true, false })
            {
                await SetLayer("terrain", true);
                entry = SetLayer("satellite", true);
                await Wait(() => Guidance() is { IsLoaded: true }, "Enable imagery for theme exit");
                PressGuidance(false);
                await entry;
                var selectedTheme = Snapshot().GetProperty("theme").GetString() == nextTheme ? originalTheme! : nextTheme;
                var themeExit = SetTheme(selectedTheme);
                await Wait(() => Guidance() is { IsLoaded: true }, "Theme switch offers to restore layers");
                Require(Layer("satellite") && !Layer("terrain"), "Theme exit waits for the restore choice");
                Require(((TextBlock)Guidance()!.Content).Text == UiLanguage.Text("SatelliteGuidance_ExitThemeBody"),
                    "Theme exit explains that the selected theme will be applied");
                PressGuidance(restoreLayers);
                await themeExit;
                Require(!Layer("satellite") && Layer("terrain") == restoreLayers &&
                    Snapshot().GetProperty("theme").GetString() == selectedTheme, "Theme exit applies the selected theme and layer choice");
            }

            entry = SetLayer("satellite", true);
            await Wait(() => Guidance() is { IsLoaded: true }, "Enable imagery with no automatic layer changes");
            PressGuidance(false);
            await entry;
            var beforeDirectExit = (int)Get("_revision")!;
            var directExit = SetTheme(nextTheme);
            await Wait(() => directExit.IsCompleted || Guidance() is { IsLoaded: true }, "Theme exit without layer changes");
            Require(Guidance() is null, "Theme exit skips the prompt when there is nothing to restore");
            await directExit;
            Require(!Layer("satellite") && !Layer("terrain") && Snapshot().GetProperty("theme").GetString() == nextTheme,
                "Direct theme exit turns off imagery and applies the selected theme");
            await Wait(() => (int)Get("_revision")! > beforeDirectExit && Presented() &&
                (bool)Get("_documentEnabled")!, "Selected theme presentation before opening the next map");

            var paletteMap = Path.Combine(directory, "palette-only.cmm.json");
            using (var archive = ZipFile.OpenRead(source))
            using (var city = archive.GetEntry("city.json")!.Open())
            {
                var data = JsonNode.Parse(city)!.AsObject();
                data.Remove("satellite");
                File.WriteAllText(paletteMap, data.ToJsonString());
            }
            await (Task)type.GetMethod("OpenPathAsync", flags)!.Invoke(window, new object[] { paletteMap })!;
            await Wait(() => Snapshot().GetProperty("sourceFile").GetString() == paletteMap &&
                (bool)Get("_documentEnabled")! && Presented(), "Open city without satellite imagery");
            await SetTheme(originalTheme!);
            await SetLayer("terrain", true);
            themeTask = SetTheme("satellite");
            await Wait(() => Guidance() is { IsLoaded: true }, "Palette-only theme guidance");
            Require(!Guidance()!.IsPrimaryButtonEnabled && !button.IsEnabled, "Imagery actions disabled without data");
            PressGuidance(false);
            await themeTask;
            Require(Snapshot().GetProperty("theme").GetString() == "satellite" && Layer("terrain") && !Layer("satellite"),
                "Palette-only theme preserves terrain and keeps imagery off");
            File.AppendAllText(ResultPath, "PASS\n");
        }
        finally
        {
            type.GetField("_viewerReady", flags)?.SetValue(window, false);
            type.GetField("_allowMainClose", flags)?.SetValue(window, true);
            window.Close();
        }
    }
}
