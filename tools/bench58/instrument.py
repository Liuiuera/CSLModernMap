"""Stage timing hooks in disposable Windows build inputs only."""
from pathlib import Path
import shutil

def stage(client):
    def insert(name, needle, extra, before=False):
        path=client/name
        s=path.read_text(encoding='utf-8')
        assert s.count(needle)==1, (name,needle,s.count(needle))
        path.write_text(s.replace(needle,extra+needle if before else needle+extra),encoding='utf-8')
    shutil.copyfile(Path(__file__).with_name('Probe.cs'),client/'Bench58.cs')
    insert('App.xaml.cs','var window = await CreateMainWindowAsync(arguments);','_ = Perf58.Now;\n        ',True)
    insert('App.xaml.cs','ShowWindow(window);','\n        _ = window.RunPerf58Async();')
    insert('MainWindow.xaml.cs','_documentLoaded = true;', ' Perf58.Document = Perf58.Now;')
    insert('MainWindow.xaml.cs','case "sceneLoaded":','\n                    if (frame.GetProperty("completion").GetString()=="complete" && Perf58.Scene<0) Perf58.Scene=Perf58.Now;')
    cmd='MainWindow.Commands.cs'
    insert(cmd,'var window = _exportWindow = new ExportWindow','Perf58.Mark("profile");\n        ',True)
    insert(cmd,'if (fromDraft) window.BusyChanged', 'Perf58.Mark("constructed");\n        ',True)
    preview='ExportWindow.Preview.cs'
    insert(preview,'private async Task LoadRangeOverviewAsync()\n    {','\n        Perf58.Mark("loaded");')
    insert(preview,'await _rangeCanvas.LoadAsync(range,','Perf58.Mark("range");\n            ',True)
    insert('MapRangeControls.cs','HasMap = true;\n            loaded();\n            Draw();','\n            Perf58.ImageBound();')
