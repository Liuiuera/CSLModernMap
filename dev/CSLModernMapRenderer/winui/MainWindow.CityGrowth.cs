using System.Diagnostics;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private DispatcherTimer? _growthTimer;
    private readonly Stopwatch _growthClock = new();
    private GrowthPlayback _growthPlayback = GrowthPlayback.Default;
    private bool _growthPlaying, _growthPending, _growthProgrammatic;
    private int _growthShown = 100, _growthSent = 100;
    private string? _growthJob;
    private CancellationTokenSource? _growthPreparation;
    private TaskCompletionSource<bool>? _growthReady;
    private bool GrowthOpen => GrowthBar?.Visibility == Visibility.Visible;
    private int GrowthTarget => (int)GrowthSlider.Value;
    private bool CanExportGrowthFrame => !_growthPlaying && !_growthPending && GrowthTarget == _growthShown;

    private async Task OpenGrowthAsync()
    {
        if (GrowthOpen) { GrowthSlider.Focus(FocusState.Keyboard); return; }
        if (_growthPreparation != null) return;
        var generation = _documentGeneration;
        var result = await _engine.RequestAsync("getCityGrowth", new { documentEpoch = _engineDocumentEpoch });
        if (_closing || generation != _documentGeneration || _context != "map" || _cityArtwork) return;
        if (!result.GetProperty("available").GetBoolean()) { ShowNotice(UiLanguage.Text("Growth_Missing")); return; }
        if (!await PrepareGrowthAsync()) return;
        if (_growthTimer is null)
        {
            _growthTimer = new DispatcherTimer();
            _growthTimer.Tick += async (_, _) =>
            {
                _growthTimer.Stop();
                await RunAsync(AdvanceGrowthAsync);
            };
        }
        GrowthBar.Visibility = Visibility.Visible;
        GrowthExport.Content = UiLanguage.Text("ContextRibbon_Export");
        GrowthLimits.Text = UiLanguage.Text("Growth_Limits");
        SetGrowthLabel(GrowthSettings, UiLanguage.Text("Growth_PlaybackSettings"));
        SetGrowthLabel(GrowthClose, UiLanguage.Text("ContextRibbon_Close"));
        SetGrowthLabel(GrowthSlider, UiLanguage.Text("Growth_Help"));
        UpdateGrowthBar();
        if (_growthShown != GrowthTarget && !_growthPending) ScheduleGrowth(1);
    }

    private async Task<bool> PrepareGrowthAsync()
    {
        if (_growthPreparation != null) return false;
        var generation = _documentGeneration;
        var epoch = _engineDocumentEpoch;
        using var cancel = new CancellationTokenSource();
        _growthPreparation = cancel;
        ResetGrowthPlayback();
        _growthTimer?.Stop();
        ContentDialog? dialog = null;
        bool ready = false, dismissing = false;
        string? job = null;
        var bar = new ProgressBar { Minimum = 0, Maximum = 100, HorizontalAlignment = HorizontalAlignment.Stretch };
        var status = new TextBlock { TextWrapping = TextWrapping.Wrap };
        try
        {
            while (!ready)
            {
                var state = await _engine.RequestAsync("prepareCityGrowth", new { documentEpoch = epoch }, cancel.Token);
                job = state.GetProperty("job").GetString()!;
                cancel.Token.ThrowIfCancellationRequested();
                var progress = state.GetProperty("progress").GetInt32();
                if (dialog == null && (progress < 100 || _growthJob != job))
                {
                    var body = new StackPanel { Spacing = 12, MinWidth = 300 };
                    body.Children.Add(status);
                    body.Children.Add(bar);
                    body.Children.Add(new TextBlock { Text = UiLanguage.Text(HasCs2Document ? "Growth_ApproximateCs2" : "Growth_Approximate"), TextWrapping = TextWrapping.Wrap });
                    dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = UiLanguage.Text("Growth_Preparing"),
                        Content = body, CloseButtonText = UiLanguage.Text("Artwork_Cancel") };
                    dialog.Closing += (_, _) => { if (!dismissing) cancel.Cancel(); };
                    _ = dialog.ShowAsync();
                }
                _growthJob = job;
                while (progress < 100)
                {
                    bar.Value = progress;
                    var step = state.GetProperty("step").GetString();
                    status.Text = $"{progress}% · {LayerTitle(step == "labels" ? "label" : "railway")}";
                    await Task.Delay(180, cancel.Token);
                    state = await _engine.RequestAsync("cityGrowthProgress", new { documentEpoch = epoch, job }, cancel.Token);
                    if (state.TryGetProperty("cancelled", out _)) return false;
                    progress = state.GetProperty("progress").GetInt32();
                }
                bar.Value = 100;
                status.Text = UiLanguage.Text("Growth_Display");
                _growthPending = true;
                _growthSent = GrowthTarget;
                if (GrowthOpen) UpdateGrowthBar();
                _growthReady = new(TaskCreationOptions.RunContinuationsAsynchronously);
                SendViewer(new { type = "prepareGrowth", sceneId = _sceneId, revision = _revision, job,
                    assets = state.GetProperty("assets"), growthLayers = state.GetProperty("layers"), stage = _growthSent });
                try
                {
                    ready = await _growthReady.Task.WaitAsync(TimeSpan.FromSeconds(45), cancel.Token);
                }
                catch (Exception error) when (error is TimeoutException or InvalidOperationException)
                {
                    ReportGrowthDisplayFailure(error.Message);
                    return false;
                }
                _growthReady = null;
            }
            return true;
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested) { return false; }
        finally
        {
            dismissing = true;
            dialog?.Hide();
            try
            {
                if (!ready && generation == _documentGeneration && !_closing)
                {
                    SendViewer(new { type = "closeGrowth", sceneId = _sceneId, revision = _revision });
                    ResetGrowth();
                    _growthJob = null;
                    if (job != null) await _engine.RequestAsync("cancelCityGrowth", new { documentEpoch = epoch, job });
                }
            }
            finally { _growthReady = null; _growthPreparation = null; }
        }
    }

    private static void SetGrowthLabel(FrameworkElement control, string label)
    {
        ToolTipService.SetToolTip(control, label);
        AutomationProperties.SetName(control, label);
    }

    private void UpdateGrowthBar()
    {
        var present = GrowthTarget == 100 ? UiLanguage.Text("Growth_Present") : $"{GrowthTarget}%";
        GrowthProgress.Text = GrowthTarget == _growthShown && !_growthPending ? present : present + " …";
        GrowthExport.IsEnabled = CanExportGrowthFrame;
        GrowthSatelliteNote.Visibility = LayerVisible("satellite") ? Visibility.Visible : Visibility.Collapsed;
        GrowthPlayIcon.Symbol = _growthPlaying ? Symbol.Pause : Symbol.Play;
        SetGrowthLabel(GrowthPlay, UiLanguage.Text(_growthPlaying ? "Growth_Pause" : "Growth_Play"));
    }

    private void ScheduleGrowth(int delay)
    {
        _growthTimer!.Stop();
        _growthTimer.Interval = TimeSpan.FromMilliseconds(delay);
        _growthTimer.Start();
    }

    private void GrowthSliderChanged(object sender, RangeBaseValueChangedEventArgs args)
    {
        if (!GrowthOpen || _growthProgrammatic) return;
        ResetGrowthPlayback();
        UpdateGrowthBar();
        ScheduleGrowth(1);
    }

    private void SetGrowthTarget(int stage)
    {
        _growthProgrammatic = true;
        try { GrowthSlider.Value = stage; }
        finally { _growthProgrammatic = false; }
    }

    private void GrowthPlayClick(object sender, RoutedEventArgs args)
    {
        _growthPlaying = !_growthPlaying;
        if (!_growthPlaying) _growthClock.Stop();
        else if (_growthClock.Elapsed == TimeSpan.Zero) SetGrowthTarget(_growthPlayback.Start);
        UpdateGrowthBar();
        ScheduleGrowth(1);
    }

    private async void GrowthSettingsClick(object sender, RoutedEventArgs args) =>
        await RunAsync(async () =>
        {
            var generation = _documentGeneration;
            _growthPlaying = false;
            _growthClock.Stop();
            UpdateGrowthBar();
            var fields = new GrowthPlaybackFields(_growthPlayback);
            var dialog = new ContentDialog
            {
                XamlRoot = Root.XamlRoot,
                Title = UiLanguage.Text("Growth_PlaybackSettings"),
                Content = fields,
                PrimaryButtonText = UiLanguage.Text("ThemeEditor_Save"),
                CloseButtonText = UiLanguage.Text("Artwork_Cancel"),
                DefaultButton = ContentDialogButton.Primary,
            };
            fields.Changed += () => dialog.IsPrimaryButtonEnabled = fields.Value.HasValue;
            if (await dialog.ShowAsync() == ContentDialogResult.Primary && generation == _documentGeneration &&
                GrowthOpen && fields.Value is { } playback)
            {
                _growthPlayback = playback;
                ResetGrowthPlayback();
            }
        });

    private Task AdvanceGrowthAsync()
    {
        if (!GrowthOpen || _closing || _growthPreparation != null) return Task.CompletedTask;
        if (_growthPending && _growthSent == GrowthTarget) return Task.CompletedTask;
        if (GrowthTarget == _growthShown && !_growthPending)
        {
            if (!_growthPlaying) return Task.CompletedTask;
            _growthClock.Start();
            SetGrowthTarget(_growthPlayback.StageAt(_growthClock.Elapsed));
            if (GrowthTarget == _growthShown)
            {
                ScheduleGrowth(20);
                return Task.CompletedTask;
            }
        }
        _growthSent = GrowthTarget;
        _growthPending = true;
        UpdateGrowthBar();
        SendViewer(new { type = "seekGrowth", sceneId = _sceneId, revision = _revision, job = _growthJob, stage = _growthSent });
        return Task.CompletedTask;
    }

    private void GrowthPresented(int stage)
    {
        _growthShown = stage;
        if (_growthPending && stage != _growthSent) return;
        _growthPending = false;
        if (!GrowthOpen) return;
        if (stage == _growthPlayback.End && GrowthTarget == stage) ResetGrowthPlayback();
        UpdateGrowthBar();
        if (GrowthTarget != stage || _growthPlaying) ScheduleGrowth(1);
    }

    private async Task GrowthDisplayFailedAsync(string? message)
    {
        if (_growthReady != null) _growthReady.TrySetException(new InvalidOperationException(message));
        else if (GrowthOpen)
        {
            await CloseGrowthAsync();
            ReportGrowthDisplayFailure(message);
        }
    }

    private void ReportGrowthDisplayFailure(string? message)
    {
        StartupTrace.Write("City growth display failed: " + message);
        ShowNotice(UiLanguage.Text("Growth_DisplayFailed"));
    }

    private void ResetGrowthPlayback()
    {
        _growthPlaying = false;
        _growthClock.Reset();
    }

    private void ResetGrowth()
    {
        _growthPreparation?.Cancel();
        _growthTimer?.Stop();
        GrowthBar.Visibility = Visibility.Collapsed;
        _growthPending = false;
        ResetGrowthPlayback();
        _growthShown = _growthSent = 100;
        SetGrowthTarget(100);
    }

    private Task CloseGrowthAsync()
    {
        if (GrowthOpen || _growthPreparation != null)
        {
            ResetGrowth();
            SendViewer(new { type = "closeGrowth", sceneId = _sceneId, revision = _revision });
        }
        return Task.CompletedTask;
    }

    private async void GrowthCloseClick(object sender, RoutedEventArgs args) => await RunAsync(CloseGrowthAsync);

    private async void GrowthExportClick(object sender, RoutedEventArgs args)
    {
        if (!CanExportGrowthFrame) return;
        await RunAsync(() => ShowExportAsync("PNG", "normal", growthStage: _growthShown));
    }
}
