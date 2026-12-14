using System.Reflection;
using System.Text.Json;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using RibbonSpace.Controls;

namespace CSLModernMapWinUI;

internal sealed class RuntimeChecks : App
{
    [STAThread]
    public static int Main()
    {
        WinRT.ComWrappersSupport.InitializeComWrappers();
        Application.Start(_ =>
        {
            SynchronizationContext.SetSynchronizationContext(
                new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
            new RuntimeChecks();
        });
        return Environment.ExitCode;
    }

    protected override async void OnLaunched(LaunchActivatedEventArgs args)
    {
        var path = Path.Combine(UserData.DirectoryPath, "runtime.log");
        try
        {
            var command = Environment.GetCommandLineArgs();
            await using var engine = new EngineClient();
            await engine.StartAsync("python", "main.py engine", command[2]);
            UiLanguage.Configure(await engine.RequestAsync("hello", new { protocolVersion = 1.1 }));
            var loaded = new TaskCompletionSource<int>(TaskCreationOptions.RunContinuationsAsynchronously);
            engine.EventReceived += (name, data) =>
            {
                if (name == "meta" && data.GetProperty("source").GetString() == "open")
                    loaded.TrySetResult(data.GetProperty("documentEpoch").GetInt32());
                if (name == "documentOpenFailed") loaded.TrySetException(new IOException(data.ToString()));
            };
            await engine.RequestAsync("openDocument", new { path = command[1] });
            var epoch = await loaded.Task.WaitAsync(TimeSpan.FromSeconds(60));
            // Keep the window inactive to isolate host requests from WebView2 events.
            var window = new MainWindow([], engine, null);
            await window.CheckRuntimeAsync(epoch);
            File.WriteAllText(path, "PASS");
        }
        catch (Exception error)
        {
            File.WriteAllText(path, error.ToString());
            Environment.ExitCode = 1;
        }
        finally { Exit(); }
    }
}

public sealed partial class MainWindow
{
    internal async Task CheckRuntimeAsync(int epoch)
    {
        _engineDocumentEpoch = epoch;
        _documentLoaded = true;
        ConfigureAppearance(await _engine.RequestAsync("getUiMetadata"));
        await RefreshSnapshotAsync();
        var growth = await _engine.RequestAsync("getExportProfile", new { context = "normal", growthStage = 50 });
        await new ExportWindow(_engine, growth, null, "PNG", growthStage: 50).CheckFormatSwitchAsync();
        await BuildTransitRibbonAsync();
        var label = _layerButtons["label"];
        var name = AutomationProperties.GetName(label);
        AutomationProperties.SetName(label, "");
        var selectedPoi = _poiGallery!.SelectedItem;
        _poiGallery.SelectedItem = _poiChoices.First(item => !ReferenceEquals(item, selectedPoi));
        _compatibilityPreview = true;
        await RefreshSnapshotAsync();
        if (string.IsNullOrEmpty(name) || AutomationProperties.GetName(label) != name ||
            !ReferenceEquals(_poiGallery.SelectedItem, selectedPoi))
            throw new InvalidOperationException("An unchanged snapshot failed to restore layer and POI controls.");
        var edit = _commands["map.edit_city"].Controls.OfType<RibbonButton>().First();
        var foreground = (SolidColorBrush)edit.Resources["RibbonForegroundBrush"];
        var disabled = (SolidColorBrush)edit.Resources["RibbonDisabledForegroundBrush"];
        if (edit.IsEnabled || !foreground.Color.Equals(disabled.Color))
            throw new InvalidOperationException("Compatibility mode must use the disabled city editor color.");
        _compatibilityPreview = false;
        var serial = typeof(EngineClient).GetField("_serial", BindingFlags.Instance | BindingFlags.NonPublic)!;
        long Count() => (long)serial.GetValue(_engine)!;
        var firstRecent = _fileRecentMenu.Items[0];
        var firstTheme = _overviewTheme!.Items[0];
        var angle = _snapshot.GetProperty("output").GetProperty("rotation").GetInt32();
        var before = Count();
        await RotateMapAsync(-90);
        if (Count() - before != 2 || _snapshot.GetProperty("output").GetProperty("rotation").GetInt32() != (angle + 270) % 360)
            throw new InvalidOperationException("Rotation must use one write and one snapshot.");
        if (!ReferenceEquals(firstRecent, _fileRecentMenu.Items[0]) || !ReferenceEquals(firstTheme, _overviewTheme.Items[0]))
            throw new InvalidOperationException("Rotation rebuilt unchanged menus.");
        // Simulate another response reaching the UI before a pending snapshot read resumes.
        var newer = JsonSerializer.SerializeToElement(_snapshot);
        var presenting = ApplyPresentedSceneStateAsync(_sceneId, _revision);
        await ApplySnapshotAsync(newer);
        await presenting;
        if (_appliedGuideScene != (_sceneId, _revision))
            throw new InvalidOperationException("The current scene never finished applying.");
        if (!_snapshot.Equals(newer))
            throw new InvalidOperationException("A pending scene refresh replaced a more recent snapshot.");
        before = Count();
        await EnterTransitAsync();
        if (Count() - before != 2 || _context != "transit" || _refreshPublicTransitSettings is null)
            throw new InvalidOperationException("Transit entry needs only a snapshot and schema.");
        before = Count();
        await LeaveContextAsync();
        if (Count() - before != 1 || _context != "map")
            throw new InvalidOperationException("Leaving transit needs only one snapshot.");
    }
}

internal sealed partial class ExportWindow
{
    internal async Task CheckFormatSwitchAsync()
    {
        var loaded = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _format.Loaded += (_, _) => loaded.TrySetResult();
        var shown = ShowAsync();
        try
        {
            await loaded.Task.WaitAsync(TimeSpan.FromSeconds(10));
            foreach (var format in new[] { "GIF", "PNG", "GIF" })
            {
                var previous = SelectedFormat;
                _format.SelectedIndex = -1;
                if (SelectedFormat != previous) throw new InvalidOperationException("Lost export selection.");
                _format.SelectedItem = _format.Items.Cast<RadioButton>().Single(button => (string)button.Tag == format);
                if (SelectedFormat != format || (_gifSizePreset.Visibility == Visibility.Visible) != (format == "GIF"))
                    throw new InvalidOperationException("Export controls did not follow " + format);
            }
        }
        finally
        {
            await RequestCloseAsync();
            await shown;
        }
    }
}
