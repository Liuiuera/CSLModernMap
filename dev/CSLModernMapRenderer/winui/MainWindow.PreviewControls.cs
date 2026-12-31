// 将预览器快捷操作接入宿主设置与首次引导。
using System.Text.Json;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private bool _mapInteractionGuideSeen, _mapGuideOpen, _mapGuideOffered;
    private bool _draftWelcomeSeen, _draftWelcomeOpen;
    private (string Scene, int Revision)? _presentedGuideScene, _appliedGuideScene;

    private void SendPreviewUiState()
    {
        if (!_viewerReady || _snapshot.ValueKind != JsonValueKind.Object) return;
        SendViewer(new { type = "setPreviewUiState", layers = _snapshot.GetProperty("layers").EnumerateObject().ToDictionary(item => item.Name, item => LayerVisible(item.Name)),
            pendingLayers = _layerIntents.Keys.Where(layer => !CanPaintLayerImmediately(layer)).ToArray(),
            lockedLayers = TerrainLayerLocked ? new[] { "terrain" } : Array.Empty<string>(),
            immersive = _immersive,
            enabled = _documentEnabled && _context == "map", guideAvailable = !_draftWelcomeOpen && _simplifiedRibbonIntro?.IsOpen != true,
            sceneId = _sceneId, revision = _revision });
    }

    private async Task RequestPreviewLayerAsync(JsonElement frame)
    {
        var scene = frame.GetProperty("sceneId").GetString();
        var revision = frame.GetProperty("revision").GetInt32();
        if (scene != _sceneId || revision != _revision) return;
        var layer = frame.GetProperty("layer").GetString()!;
        var visible = frame.GetProperty("visible").GetBoolean();
        if (!_layerButtons.ContainsKey(layer)) throw new InvalidDataException($"未知图层：{layer}");
        if (!_documentEnabled || _context != "map") { SendPreviewUiState(); return; }
        await QueueLayerVisibilityAsync(layer, visible);
    }

    private async Task ApplyPresentedSceneStateAsync(string scene, int revision)
    {
        var instance = _previewInstance;
        bool Current() => IsCurrentPreview(instance) && scene == _sceneId && revision == _revision;
        var previous = _snapshot;
        var theme = await _engine.RequestAsync("getPreviewTheme");
        if (!Current()) return;
        var state = await _engine.RequestAsync("getSnapshot");
        if (!Current() || state.GetProperty("documentEpoch").GetInt32() != _engineDocumentEpoch) return;
        // 从发起读取开始，任一等待期间若已有其他快照应用，保留最新状态。
        if (_snapshot.Equals(previous)) _snapshot = state;
        SendViewer(new { type = "applyTheme", theme, sceneId = scene, revision });
        foreach (var item in _snapshot.GetProperty("layers").EnumerateObject())
            SendViewer(LayerVisibilityCommand.Create(item.Name, LayerVisible(item.Name), scene, revision));
        ApplyContext(newScene: true);
        await RefreshBuildingCatalogAsync();
        if (!Current()) return;
        if (SettingsPanel.Children.Count == 0) ShowMapOverview();
        _appliedGuideScene = (scene, revision);
        SendPreviewUiState();
        SendLabelVisibility();
        TryShowMapInteractionGuide();
    }

    private void TryShowMapInteractionGuide()
    {
        if (_mapGuideOpen || _draftWelcomeOpen || _openingArtwork || _cityArtwork || _closing || !_viewerReady ||
            !_documentEnabled || _context == "metro" || _mapTask.Active || _engineBusy || _engineUnavailable ||
            OperationError.IsOpen && OperationError.Severity == InfoBarSeverity.Error || _simplifiedRibbonIntro?.IsOpen == true ||
            _presentedGuideScene != (_sceneId, _revision) || _appliedGuideScene != (_sceneId, _revision)) return;
        if (!_draftWelcomeSeen && CommandEnabled("map.edit_city", _commands["map.edit_city"]))
        {
            if (VisualTreeHelper.GetOpenPopupsForXamlRoot(Root.XamlRoot).FirstOrDefault() is { } popup)
            {
                popup.Closed -= RetryAfterPopup;
                popup.Closed += RetryAfterPopup;
                return;
            }
            _ = RunAsync(ShowDraftWelcomeAsync);
            return;
        }
        // 读图提示可能一直保留，手机导出仍然可用。
        if (_mapInteractionGuideSeen || _mapGuideOffered || MapReadNotice.IsOpen)
        {
            TryShowPhoneTip();
            return;
        }
        if (OperationError.IsOpen) return;
        _mapGuideOffered = _mapGuideOpen = true;
        SendViewer(new { type = "showMapInteractionGuide", sceneId = _sceneId, revision = _revision });
    }

    private void RetryAfterPopup(object? sender, object args)
    {
        ((Microsoft.UI.Xaml.Controls.Primitives.Popup)sender!).Closed -= RetryAfterPopup;
        Root.DispatcherQueue.TryEnqueue(TryShowMapInteractionGuide);
    }

    private async Task ShowDraftWelcomeAsync()
    {
        var generation = _documentGeneration;
        _draftWelcomeOpen = true;
        try
        {
            SendPreviewUiState();
            var dialog = new DraftWelcomeDialog { XamlRoot = Root.XamlRoot, RequestedTheme = Root.ActualTheme };
            var choice = await dialog.ShowAsync();
            if (_closing || _allowMainClose || generation != _documentGeneration) return;
            _draftWelcomeSeen = true;
            // 关闭欢迎页后直接交还地图；本次会话仍可从地图帮助手动打开操作提示。
            _mapGuideOffered = true;
            UserData.MarkDraftWelcomeSeen(_ribbonLayoutDirectory);
            if (choice == ContentDialogResult.Primary) await ExecuteCommandAsync("map.edit_city");
        }
        finally
        {
            _draftWelcomeOpen = false;
            if (!_closing)
            {
                SendPreviewUiState();
                if (_draftWelcomeSeen) Root.DispatcherQueue.TryEnqueue(TryShowMapInteractionGuide);
            }
        }
    }
}
