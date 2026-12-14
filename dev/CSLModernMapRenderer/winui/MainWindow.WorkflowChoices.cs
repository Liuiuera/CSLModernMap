namespace CSLModernMapWinUI;

public sealed partial class MainWindow
{
    private MapWorkflowDialog? _workflowDialog;
    private readonly Dictionary<MapWorkflow, bool?> _workflowChoices = new();
    private bool CanChooseDraft => CommandEnabled("map.edit_city", _commands["map.edit_city"]);

    private async Task<bool?> ChooseWorkflowAsync(MapWorkflow workflow)
    {
        if (_workflowDialog is not null || _openingArtwork) return null;
        if (!_workflowChoices.TryGetValue(workflow, out var saved))
            _workflowChoices[workflow] = saved = UserData.ReadWorkflowChoice(_ribbonLayoutDirectory, workflow);
        if (saved is false) return false;
        var available = CanChooseDraft;
        if (saved is true && available) return true;

        var generation = _documentGeneration;
        var context = _context;
        var dialog = new MapWorkflowDialog(workflow) { XamlRoot = Root.XamlRoot, RequestedTheme = Root.ActualTheme };
        dialog.SetDraftAvailable(available);
        _workflowDialog = dialog;
        try { await dialog.ShowAsync(); }
        finally { _workflowDialog = null; }
        if (_closing || _allowMainClose || generation != _documentGeneration || context != _context ||
            dialog.UseDraft is not bool useDraft || useDraft && !CanChooseDraft) return null;
        if (dialog.RememberChoice)
        {
            UserData.RememberWorkflowChoice(_ribbonLayoutDirectory, workflow, useDraft);
            _workflowChoices[workflow] = useDraft;
        }
        return useDraft;
    }

    private async Task ChooseThemeEditorAsync()
    {
        if (_artworkEditor is not null) { await EditThemeAsync(); return; }
        switch (await ChooseWorkflowAsync(MapWorkflow.Theme))
        {
            case true: await ExecuteCommandAsync("map.edit_city"); break;
            case false: await EditThemeAsync(); break;
        }
    }

    private async Task ChooseExportAsync(string? format = null, string? context = null)
    {
        if (_cityArtwork) { await ShowExportAsync(format); return; }
        if (_exportWindow is { } existing) { existing.Activate(); return; }
        switch (await ChooseWorkflowAsync(MapWorkflow.Export))
        {
            case true: await ExecuteCommandAsync("map.edit_city"); break;
            case false: await ShowExportAsync(format, context); break;
        }
    }
}
