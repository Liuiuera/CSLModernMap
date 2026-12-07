// 主窗口拥有对象、分类以及编辑会话的选择顺序。
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private enum InspectorWorkspace { PersonalTheme, CityDraft, TransitDraft }
    private InspectorWorkspace _inspectorWorkspace;
    private int _inspectorRequest, _inspectorSession;
    private JsonElement? _inspectorSelection, _inspectorModel;
    private string? _inspectorCategory, _mapInspectorFeatureId;
    private ObjectInspectorPanel? _objectInspector;
    private readonly Dictionary<string, Dictionary<string, bool>> _inspectorExpansion = new();

    private void InspectorSizeChanged(object sender, SizeChangedEventArgs args)
    {
        InspectorFactsScroll.MaxHeight = args.NewSize.Height * 0.40;
    }

    private void UpdateInspectorHeading()
    {
        var building = _objectInspector is { } panel && ObjectInspectorPanel.IsBuildingModel(panel.Model) ? panel : null;
        InspectorCategoryHeading.Text = building?.BuildingStyleTitle ?? UiLanguage.Text("Inspector_Category");
        InspectorCategoryHeading.TextTrimming = building is null ? TextTrimming.None : TextTrimming.CharacterEllipsis;
        InspectorCategoryHeading.MaxLines = building is null ? 0 : 2;
        ToolTipService.SetToolTip(InspectorCategoryHeading, building?.BuildingStyleTitle);
        InspectorCategoryIcon.Visibility = building is null ? Visibility.Visible : Visibility.Collapsed;
        InspectorBuildingHistory.Content = building?.BuildingHistory;
        InspectorBuildingHistory.Visibility = building is null ? Visibility.Collapsed : Visibility.Visible;
        InspectorScope.Text = "";
        InspectorTarget.Text = "";
        if (_snapshot.ValueKind == JsonValueKind.Object)
        {
            if (_snapshot.TryGetProperty("theme", out var theme) && _snapshot.TryGetProperty("themes", out var themes))
            {
                foreach (var item in themes.EnumerateArray())
                    if (item.GetProperty("id").GetString() == theme.GetString())
                    {
                        InspectorScope.Text = UiLanguage.Text("Inspector_PersonalTheme");
                        InspectorTarget.Text = item.GetProperty("name").GetString();
                        break;
                    }
            }
        }
    }

    private void ChangeInspectorContext(bool retainObject = false)
    {
        ++_inspectorSession;
        _mapInspectorFeatureId = null;
        _inspectorWorkspace = !_cityArtwork ? InspectorWorkspace.PersonalTheme :
            IsTransitDraft ? InspectorWorkspace.TransitDraft : InspectorWorkspace.CityDraft;
        SendInspectorSession();
        if (!retainObject || _inspectorSelection is null)
        {
            _inspectorCategory = null;
            ClearInspectorObject();
            return;
        }
        ++_inspectorRequest;
        _objectInspector = null;
        if (_inspectorWorkspace == InspectorWorkspace.PersonalTheme && _inspectorModel is { } model)
        {
            var request = _inspectorRequest;
            _inspectorCategory = model.GetProperty("stylePath").GetString();
            BindInspectorFields(_inspectorSelection.Value, model, () => !_closing && request == _inspectorRequest);
        }
        RenderInspectorCategory();
    }

    private void SendInspectorSession() => SendViewer(new { type = "setInspectorSession", inspectorSession = _inspectorSession });

    private bool AcceptInspectorEvent(JsonElement frame) =>
        _context != "metro" && !_loadingDocument && !_compatibilityPreview &&
        frame.TryGetProperty("inspectorSession", out var session) && session.GetInt32() == _inspectorSession &&
        (_cityArtwork ? _artworkEditor is not null && frame.TryGetProperty("artworkRevision", out _) && MatchesCityArtwork(frame)
                      : !frame.TryGetProperty("artworkRevision", out _));

    private void ClearInspectorObject(bool clearHighlight = true)
    {
        _mapInspectorFeatureId = null;
        ++_inspectorRequest;
        if (_artworkEditor is not null) CancelInspectorCloseup();
        _inspectorSelection = _inspectorModel = null;
        _objectInspector = null;
        _buildingList?.SelectBuilding(null);
        _buildingList?.ClearDetails();
        SetBuildingInspectorHeader(null);
        InspectorFacts.Children.Clear();
        InspectorFacts.Children.Add(InspectorNote("Inspector_NoObject"));
        if (clearHighlight) SendViewer(new { type = "clearObjectSelection", sceneId = _sceneId, revision = _revision });
        RenderInspectorCategory();
    }

    private static TextBlock InspectorNote(string key) => new() { Text = UiLanguage.Text(key), TextWrapping = TextWrapping.Wrap };

    private void SelectInspectorCategory(string path)
    {
        if (_artworkEditor is { } editor)
        {
            if (!editor.SelectCategoryPath(path)) return;
            _artworkPages!.SelectedItem = _artworkStylesTab;
        }
        else
        {
            _inspectorCategory = path;
            ClearInspectorObject();
        }
        _inspectorOpen = true;
        InspectorCategoryScroll.ChangeView(null, 0, null, true);
        UpdateScaleAndLayout();
    }

    private void SelectEditorCategory(ThemeEditorDialog editor)
    {
        _inspectorCategory = editor.CurrentStylePath;
        ClearInspectorObject();
    }

    private void RenderInspectorCategory()
    {
        UpdateInspectorHeading();
        if (_artworkEditor is not null) { ShowArtworkProperties(); return; }
        if (_inspectorWorkspace != InspectorWorkspace.PersonalTheme) { ClearLayerPanel(InspectorPanel); return; }
        if (_objectInspector is { } fields)
        {
            ClearLayerPanel(InspectorPanel);
            InspectorPanel.Children.Add(fields);
        }
        else if (_inspectorCategory is { } path)
        {
            if (_snapshot.GetProperty("styleCategories").TryGetProperty(path, out var category))
            {
                ShowThemeCategory(path, category);
                return;
            }
            var layer = path.Split('.')[0] switch {
                "roads" => "road", "buildings" => "building", "labels" => "label",
                "poi_icons" => "poi", "transports" => "metro", var section => section
            };
            ShowThemeSection(layer, path);
        }
        else
        {
            ClearLayerPanel(InspectorPanel);
            InspectorPanel.Children.Add(InspectorNote("Inspector_NoCategory"));
            AddInspectorHome();
        }
    }

    private static IEnumerable<string> CategoryBindings(JsonElement snapshot, string path)
    {
        foreach (var group in snapshot.GetProperty("styleCategories").EnumerateObject())
        {
            if (group.Name.StartsWith(path + ".")) yield return group.Name;
            if (group.Name != path) continue;
            foreach (var field in group.Value.GetProperty("fields").EnumerateObject())
            {
                yield return field.Value.GetProperty("path").GetString()!;
                yield return field.Value.GetProperty("scope").GetString()!;
            }
        }
    }

    private void ShowThemeSection(string layer, string path)
    {
        var panel = InspectorPanel;
        ClearLayerPanel(panel);
        panel.Children.Add(new TextBlock { Text = LayerTitle(layer), FontSize = 18,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        if (_snapshot.ValueKind != JsonValueKind.Object) return;
        if (layer != "poi_area")
        {
            AddThemeHistory(panel);
            var edit = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_33A982C362") };
            edit.Click += async (_, _) => await RunAsync(() => EditThemeAsync(path));
            panel.Children.Add(edit);
        }
    }

    private void ShowThemeCategory(string categoryPath, JsonElement category)
    {
        var panel = InspectorPanel;
        ClearLayerPanel(panel); AddThemeHistory(panel);
        panel.Children.Add(new TextBlock { Text = category.GetProperty("label").GetString(), FontSize = 18,
            FontWeight = Microsoft.UI.Text.FontWeights.SemiBold });
        if (categoryPath.StartsWith("buildings.")) panel.Children.Add(new TextBlock { Text = UiLanguage.Text("BuildingCategory_Help"),
            FontSize = 12, TextWrapping = TextWrapping.Wrap });
        var epoch = _engineDocumentEpoch;
        var fields = category.GetProperty("fields").EnumerateObject();
        var commonScope = ThemeFieldRow.CommonScope(fields.Select(entry => entry.Value));
        if (commonScope is not null && commonScope != category.GetProperty("label").GetString())
            panel.Children.Add(new TextBlock { Text = commonScope, TextWrapping = TextWrapping.Wrap, FontSize = 12, Opacity = .72 });
        foreach (var entry in fields)
        {
            LayerBinding? binding = null;
            var meta = entry.Value;
            var revision = _snapshot.GetProperty("themeRevision").GetString();
            var row = new ThemeFieldRow(meta, meta.GetProperty("value"), meta.GetProperty("path").GetString()!,
                meta.GetProperty("label").GetString()!, () => binding is not null && IsCurrent(binding),
                value => CommitLayerBindingAsync(binding!, async () =>
                {
                    await _engine.RequestAsync("setField", new { category = categoryPath, key = entry.Name, value,
                        documentEpoch = epoch, settingsRevision = revision });
                    await RefreshLivePreviewAsync();
                }), fonts: _snapshot.GetProperty("fonts"), showScope: commonScope is null);
            panel.Children.Add(row);
            binding = BindLayerControl(row, panel, () =>
            {
                if (row.PickerOpen || !_snapshot.GetProperty("styleCategories").TryGetProperty(categoryPath, out var fresh)) return;
                revision = _snapshot.GetProperty("themeRevision").GetString();
                row.Read(fresh.GetProperty("fields").GetProperty(entry.Name).GetProperty("value"));
            });
        }
        var reset = new Button { Content = UiLanguage.Text("ObjectInspectorPanel_Render_A4B438D7DA") };
        var resetBinding = BindLayerControl(reset, panel, () => { });
        reset.Click += async (_, _) => await CommitLayerBindingAsync(resetBinding, async () =>
        {
            await _engine.RequestAsync("resetFields", new { category = categoryPath, documentEpoch = epoch, settingsRevision = _snapshot.GetProperty("themeRevision").GetString() });
            await RefreshLivePreviewAsync();
        });
        panel.Children.Add(reset);
    }

    private void AddThemeHistory(StackPanel panel)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        foreach (var (action, available, label) in new[] {
            ("undoEdit", "canUndoTheme", "ObjectInspectorPanel_Render_926A50B98E"),
            ("redoEdit", "canRedoTheme", "ObjectInspectorPanel_Render_03717B6F10") })
        {
            var button = new Button { Content = UiLanguage.Text(label) };
            Microsoft.UI.Xaml.Automation.AutomationProperties.SetAutomationId(button, action);
            var binding = BindLayerControl(button, panel, () => { },
                () => _snapshot.TryGetProperty(available, out var enabled) && enabled.GetBoolean());
            button.Click += async (_, _) => await CommitLayerBindingAsync(binding, async () => {
                if (_themeEditor is { } editor && !await editor.FlushForExportAsync()) return;
                await _engine.RequestAsync(action, new { documentEpoch = _engineDocumentEpoch,
                    settingsRevision = _snapshot.GetProperty("themeRevision").GetString() });
                await RefreshLivePreviewAsync();
            });
            row.Children.Add(button);
        }
        panel.Children.Add(row);
    }

    private void EditSelectedMapObject(JsonElement frame)
    {
        if (!AcceptInspectorEvent(frame) || _cityArtwork || _mapInspectorFeatureId is null ||
            frame.GetProperty("featureId").GetString() != _mapInspectorFeatureId) return;
        SetImmersiveMode(false);
        _inspectorOpen = true;
        UpdateScaleAndLayout();
    }

    private async Task ShowObjectInspectorAsync(JsonElement frame, bool locate = false)
    {
        _mapInspectorFeatureId = !locate && !_cityArtwork ? frame.GetProperty("featureId").GetString() : null;
        var request = ++_inspectorRequest;
        var generation = _documentGeneration;
        var session = _inspectorSession;
        var scene = (_sceneId, _revision);
        var context = _context;
        var epoch = _snapshot.GetProperty("documentEpoch").GetInt32();
        bool Current() => !_closing && request == _inspectorRequest && generation == _documentGeneration &&
            epoch == _engineDocumentEpoch && session == _inspectorSession && context == _context;

        if (_artworkEditor is not null) CancelInspectorCloseup();
        _inspectorSelection = _inspectorModel = null;
        _objectInspector = null;
        _buildingList?.ClearDetails();
        SetBuildingInspectorHeader(null);
        UpdateInspectorHeading();
        InspectorFacts.Children.Clear();
        InspectorFacts.Children.Add(InspectorNote("MainWindow_Inspector_ShowObjectInspectorAsync_49DC129433"));
        if (_artworkEditor is null) ClearLayerPanel(InspectorPanel);
        if (locate || _cityArtwork)
        {
            _inspectorOpen = true;
            UpdateScaleAndLayout();
        }
        var selection = frame.Clone();
        var props = selection.GetProperty("properties");
        int? buildingId = props.TryGetProperty("buildingId", out var building) ? building.GetInt32() : null;
        if (buildingId is null && props.TryGetProperty("sourceKind", out var sourceKind) && sourceKind.GetString() == "building"
            && props.TryGetProperty("sourceId", out var source) && int.TryParse(source.ToString(), out var sourceId)) buildingId = sourceId;
        JsonElement model;
        try
        {
            if (buildingId is > 0)
            {
                selection = await _engine.RequestAsync("getBuildingSelection", new { buildingId, documentEpoch = epoch });
                if (!Current()) return;
            }
            model = await _engine.RequestAsync("getObjectInspector", new { @object = selection, context, documentEpoch = epoch });
        }
        catch (InvalidOperationException) when (!Current()) { return; }
        catch
        {
            if (Current()) ClearInspectorObject();
            throw;
        }
        if (!Current()) return;
        var category = model.GetProperty("stylePath").GetString()!;
        if (_artworkEditor is { } editor)
        {
            if (!editor.FocusObjectStyle(category))
            {
                _inspectorCategory = editor.CurrentStylePath;
                ClearInspectorObject();
                return;
            }
            _artworkPages!.SelectedItem = _artworkStylesTab;
        }
        _inspectorSelection = selection;
        _inspectorModel = model;
        _inspectorCategory = category;
        if (buildingId is > 0)
            SendViewer(new { type = "selectCatalogBuilding", selection, locate, sceneId = _sceneId, revision = _revision });
        else if (scene != (_sceneId, _revision)) RestoreInspectorSelection();
        SyncBuildingList(selection);
        ShowInspectorFacts(selection, model);
        InspectorFactsScroll.ChangeView(null, 0, null, true);
        InspectorCategoryScroll.ChangeView(null, 0, null, true);
        if (_inspectorWorkspace == InspectorWorkspace.PersonalTheme)
            BindInspectorFields(selection, model, Current);
        RenderInspectorCategory();
    }

    private void ShowInspectorFacts(JsonElement selection, JsonElement model)
    {
        _buildingList?.ShowDetails(model, selection);
        InspectorFacts.Children.Clear();
        void Clear() { if (selection.Equals(_inspectorSelection)) ClearInspectorObject(); }
        void Locate() { if (selection.Equals(_inspectorSelection)) SendViewer(new { type = "locateObject", sceneId = _sceneId, revision = _revision }); }
        if (ObjectInspectorPanel.IsBuildingModel(model))
        {
            SetBuildingInspectorHeader(ObjectInspectorPanel.CreateBuildingHeader(model, Clear, Locate));
            var facts = ObjectInspectorPanel.CreateBuildingFacts(model);
            InspectorFacts.Children.Add(facts);
            if (facts.Children.Count == 0) InspectorFactsScroll.Visibility = Visibility.Collapsed;
            return;
        }
        SetBuildingInspectorHeader(null);
        Expander? memberList = null;
        if (selection.TryGetProperty("members", out var members) && members.GetArrayLength() > 0)
        {
            var children = new StackPanel { Spacing = 6 };
            foreach (var member in members.EnumerateArray())
            {
                var id = member.GetProperty("id").GetInt32();
                var name = member.GetProperty("name").GetString();
                var row = new StackPanel();
                row.Children.Add(ExportDesign.Text(string.IsNullOrWhiteSpace(name) ? UiLanguage.Text("BuildingList_Unnamed") : name));
                row.Children.Add(ObjectInspectorPanel.FactRow(member.GetProperty("categoryName").GetString()!, ExportDesign.Text($"ID {id}")));
                children.Children.Add(row);
            }
            memberList = ObjectInspectorPanel.Disclosure("building", UiLanguage.Text("BuildingList_Members"), children, members.GetArrayLength());
        }
        InspectorFacts.Children.Add(ObjectInspectorPanel.CreateFacts(model, Clear, Locate, memberList));
    }

    private void SetBuildingInspectorHeader(Grid? header)
    {
        var building = header is not null;
        InspectorBorder.Style = (Style)Root.Resources[building ? "BuildingInspectorSurfaceStyle" : "InspectorSurfaceStyle"];
        InspectorBuildingHeader.Content = header;
        InspectorBuildingHeader.Visibility = building ? Visibility.Visible : Visibility.Collapsed;
        InspectorObjectHeading.Visibility = InspectorObjectIcon.Visibility = InspectorClose.Visibility =
            building ? Visibility.Collapsed : Visibility.Visible;
        InspectorBuildingClose.Visibility = building ? Visibility.Visible : Visibility.Collapsed;
        InspectorFactsScroll.Visibility = Visibility.Visible;
    }

    private void BindInspectorFields(JsonElement selection, JsonElement model, Func<bool> Current)
    {
        var kind = model.GetProperty("objectType").GetString()!;
        if (!_inspectorExpansion.TryGetValue(kind, out var expansion))
            _inspectorExpansion[kind] = expansion = new();
        var epoch = _engineDocumentEpoch;
        var context = _context;
        var panel = new ObjectInspectorPanel(model, async (action, key, value, revision) =>
        {
            if (!Current()) throw new InvalidOperationException(UiLanguage.Text("MainWindow_Inspector_ShowObjectInspectorAsync_2175C1B4DC"));
            if (action == "getObjectInspector") return await _engine.RequestAsync(action,
                new { @object = selection, context, documentEpoch = epoch });
            JsonElement result = default;
            var previous = _layerWriteTail;
            async Task Write()
            {
                await previous;
                if (!Current()) throw new InvalidOperationException(UiLanguage.Text("MainWindow_Inspector_ShowObjectInspectorAsync_2175C1B4DC"));
                result = await _engine.RequestAsync(action, new { @object = selection, context,
                    documentEpoch = epoch, settingsRevision = revision, key, value, group = key });
                if (!Current()) return;
                await RefreshLivePreviewAsync();
                if (!Current()) return;
                await RefreshSnapshotAsync();
                if (!Current()) return;
                await ApplyContextAsync(refresh: false);
                foreach (var item in _snapshot.GetProperty("layers").EnumerateObject())
                    SendViewer(LayerVisibilityCommand.Create(item.Name, LayerVisible(item.Name), _sceneId, _revision));
            }
            _layerWriteTail = Write();
            // 即使当前请求失败，也保持共享队列可用。
            var operation = _layerWriteTail;
            _layerWriteTail = operation.ContinueWith(_ => { }, TaskScheduler.Default);
            await operation;
            return result;
        }, Current, section => _ = RunAsync(() => EditThemeAsync(section, reveal: kind == "building")), expansion);
        panel.ModelChanged += updated =>
        {
            _inspectorModel = updated;
            _inspectorCategory = updated.GetProperty("stylePath").GetString();
            ShowInspectorFacts(selection, updated);
            if (kind == "building") UpdateInspectorHeading();
        };
        panel.SetAvailable(_documentEnabled && context is "map" or "transit");
        _objectInspector = panel;
    }

    private void RestoreInspectorSelection()
    {
        if (_inspectorSelection is { } selection)
            SendViewer(new { type = "restoreObjectSelection", selection, sceneId = _sceneId, revision = _revision });
    }
}
