// 更新主窗口的状态与进度提示。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private readonly MapTaskState _mapTask = new();
    private bool _externalExporting;

    private int BeginMapTask(MapTaskPhase phase, string title, bool canCancel = true, string? requestId = null, bool waitForScene = true, bool background = false)
    {
        _awaitingScene = waitForScene;
        var generation = _mapTask.Begin(phase, title, canCancel, requestId, background);
        _previewWait?.Cancel();
        _fullSceneCompiled = _previewWaitDismissed = _previewSlow = false;
        if (!_mapTask.HasMap) SetDocumentEnabled(false);
        ApplyMapTaskState();
        return generation;
    }

    private void ApplyMapTaskState()
    {
        BrowseSettingsPanel.Visibility = _cityArtwork ? Visibility.Collapsed : Visibility.Visible;
        ArtworkSettingsPlaceholder.Visibility = _cityArtwork ? Visibility.Visible : Visibility.Collapsed;
        UpdateArtworkSaveState();
        ViewerToolbar.Visibility = _cityArtwork ? Visibility.Collapsed : Visibility.Visible;
        _artworkToolbar.Visibility = _cityArtwork ? Visibility.Visible : Visibility.Collapsed;
        var cityLoading = _cityArtworkUpdating || _artworkEntryPreparing;
        var cityPreparing = _artworkEntryPreparing || _cityArtworkUpdating && _cityArtworkOperation?.Kind == "initial";
        var cityTitle = EditorText(cityPreparing ? "LoadingEnter" : "LoadingUpdate");
        var detail = cityLoading ? CityArtworkProgressText() : _mapTask.Detail;
        MapOverlayDetail.Text = detail;
        MapOverlayDetail.Visibility = string.IsNullOrWhiteSpace(detail) ? Visibility.Collapsed : Visibility.Visible;
        var step = string.IsNullOrWhiteSpace(detail) ? _mapTask.Title : detail;
        var layerRefreshing = _layerRefreshes > 0 ||
            _compatibilityPreview && _compatibilityLayerRefresh && _compatibilityRequestId is not null ||
            _cityArtworkUpdating && _cityArtworkOperation?.LayerRefresh == true;
        var layerWaiting = _layerDelay is not null;
        StatusText.Text = layerRefreshing || layerWaiting
            ? UiLanguage.Text(layerRefreshing ? "Layers_Refreshing" : "Layers_WaitingToRefresh")
            : cityLoading
            ? cityTitle + " · " + detail
            : _cityArtworkExporting ? UiLanguage.Text("Artwork_Export") + "…"
            : _mapTask.Active
            ? (_mapTask.Background && !string.IsNullOrWhiteSpace(detail) ? _mapTask.Title + " · " : "") + step
                + (_mapTask.Percent is { } percent ? $" {percent:0}%" : "")
            : (_exportWindow?.IsBusy == true || _externalExporting)
                ? UiLanguage.Text("MainWindow_Status_ApplyMapTaskState_C8921F1516")
                : _buildingListLoading ? UiLanguage.Text("BuildingList_Open") + " · " + UiLanguage.Text("MapTaskState_Status_D04FCBDA73") : _mapTask.Status;
        PreviewLoadingNotice.Message = detail
            + (!cityLoading && _mapTask.Percent is { } loadingPercent ? $"（{loadingPercent:0}%）" : "");
        StatusSpinner.IsActive = layerRefreshing || _mapTask.Active || _buildingListLoading || cityLoading || _cityArtworkExporting;
        StatusSpinner.Visibility = StatusSpinner.IsActive ? Visibility.Visible : Visibility.Collapsed;
        PreviewLoadingNotice.IsOpen = cityLoading && !cityPreparing || _mapTask.Active && _mapTask.Background;
        PreviewLoadingNotice.Title = cityLoading ? cityTitle : UiLanguage.Text("MainWindow_Status_ApplyMapTaskState_75306678A9");
        PreviewLoadingNotice.Severity = cityLoading ? InfoBarSeverity.Informational : InfoBarSeverity.Warning;
        MapOverlay.Visibility = cityPreparing || _mapTask.ShowOverlay || CanOpenRecentExport ? Visibility.Visible : Visibility.Collapsed;
        EmptyMapActions.Visibility = CanOpenRecentExport ? Visibility.Visible : Visibility.Collapsed;
        MapOverlayText.Text = cityPreparing ? cityTitle :
            _context == "metro" && !_mapTask.Active ? RmpText("EmptyWorkspace") : _mapTask.Title;
        var percentValue = cityLoading ? _cityArtworkOperation?.Percent : _mapTask.Percent;
        MapOverlaySpinner.IsActive = cityPreparing && percentValue is null || !cityLoading && _mapTask.Active && percentValue is null;
        MapOverlaySpinner.Visibility = MapOverlaySpinner.IsActive ? Visibility.Visible : Visibility.Collapsed;
        Progress.Visibility = cityLoading || _mapTask.Active ? Visibility.Visible : Visibility.Collapsed;
        Progress.IsIndeterminate = percentValue is null;
        Progress.Value = percentValue ?? 0;
        MapOverlayCancel.Visibility = _cityArtwork && cityPreparing || _mapTask.Active && _mapTask.CanCancel ? Visibility.Visible : Visibility.Collapsed;
        MapView.IsHitTestVisible = !cityPreparing && (!_mapTask.Active || _mapTask.Background);
        ApplyPreviewStatus();
        TryShowSimplifiedRibbonIntro();
        TryShowMapInteractionGuide();
    }

    private void CompleteMapTask(int generation)
    {
        if (!_mapTask.Complete(generation)) return;
        _previewRecovering = false;
        _previewWait?.Cancel();
        _previewSlow = false;
        _fullSceneCompiled = false;
        _awaitingScene = false;
        SetDocumentEnabled(_snapshot.ValueKind == JsonValueKind.Object && _snapshot.GetProperty("hasDocument").GetBoolean());
        ApplyMapTaskState();
    }

    private void ShowNotice(string message)
    {
        OperationError.Severity = InfoBarSeverity.Informational;
        OperationError.Message = message;
        OperationError.IsOpen = true;
    }

    private void UpdateMapReadNotice(JsonElement warnings)
    {
        var items = warnings.EnumerateArray().Select(warning => warning.GetString()).ToArray();
        if (MapReadItems.ItemsSource is string[] previous && items.SequenceEqual(previous)) return;
        MapReadItems.ItemsSource = items;
        MapReadNotice.Title = UiLanguage.Text("MapRead_NoticeTitle");
        MapReadNotice.IsOpen = items.Length > 0;
    }

    private void UpdateMapProgress(JsonElement payload)
    {
        if (payload.TryGetProperty("format", out _) ||
            payload.TryGetProperty("documentEpoch", out var epoch) && epoch.GetInt32() != _engineDocumentEpoch) return;
        var requestId = payload.TryGetProperty("requestId", out var id) && id.ValueKind == JsonValueKind.String ? id.GetString() : null;
        double? percent = payload.TryGetProperty("percent", out var raw) && raw.TryGetDouble(out var value) ? value : null;
        if (_mapTask.Progress(percent, payload.GetProperty("message").GetString() ?? "", requestId)) ApplyMapTaskState();
    }

    private Task CompilePreviewAsync() =>
        _previewStarting || _previewRecovering ? Task.CompletedTask : CompilePreviewCoreAsync();

    private async Task CompilePreviewCoreAsync(bool force = true)
    {
        if (_compatibilityPreview) { QueueCompatibilityPreview(); return; }
        if (!_viewerReady) { await RetryPreviewAsync(); return; }
        var generation = BeginMapTask(MapTaskPhase.Generating, _context == "transit" ? UiLanguage.Text("MainWindow_Status_CompilePreviewAsync_058E698B71") : UiLanguage.Text("MainWindow_Status_CompilePreviewAsync_A8A3F1C48A"));
        var instance = _previewInstance;
        try
        {
            var result = await _engine.RequestAsync("compilePreview", new { force });
            if (generation != _mapTask.Generation || result.GetProperty("started").GetBoolean()) return;
            var message = UiLanguage.Text("MainWindow_Status_CompilePreviewAsync_BA6C957739");
            if (_previewRecovering) await FailPreviewAsync(new InvalidOperationException(message), "sceneCompile");
            else SetError(message);
        }
        catch (Exception) when (!IsCurrentPreview(instance)) { }
    }
}
