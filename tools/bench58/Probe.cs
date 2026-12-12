using System.Diagnostics;
using System.Text.Json;
using Microsoft.UI.Xaml.Media;
namespace CSLModernMapWinUI;

// Compiled only inside disposable runner worktrees.
internal static class Perf58
{
    internal static readonly Stopwatch Life = Stopwatch.StartNew();
    internal static double Document = -1, Scene = -1;
    internal static double Now => Life.Elapsed.TotalMilliseconds;
    internal static int Trial = -1;
    internal static double Start;
    internal static Dictionary<string,double> Times = new();
    internal static TaskCompletionSource<bool>? Done;
    internal static void Mark(string name) {
        if (Trial >= 0) Times.TryAdd(name, Math.Round(Now - Start, 3));
    }
    internal static void ImageBound() {
        var current = Done;
        if (current is null || Times.ContainsKey("bound")) return;
        Mark("bound");
        int count = 0;
        void Tick(object? sender, object args) {
            if (++count < 2) { Mark("rendering"); return; }
            CompositionTarget.Rendering -= Tick;
            Mark("nextFrame");
            current.TrySetResult(true);
        }
        CompositionTarget.Rendering += Tick;
    }
    internal static void Emit(object row) =>
        File.AppendAllText(Environment.GetEnvironmentVariable("CMM_BENCH_LOG")!, JsonSerializer.Serialize(row) + "\n");
}

public sealed partial class MainWindow
{
    internal async Task RunPerf58Async()
    {
        try {
            for (int i=0; i<1200 && (_documentLoaded!=true || _engineBusy); i++) await Task.Delay(100);
            if (_documentLoaded!=true) throw new Exception("Document failed to load");
            if (UserData.ReadAutoPreview(_ribbonLayoutDirectory))
                for (int i=0; i<450 && Perf58.Scene<0; i++) await Task.Delay(100);
            await Task.Delay(1400);
            Perf58.Emit(new { kind="startup", document=Perf58.Document, completeScene=Perf58.Scene, viewer=_viewerReady });
            for (int i=0;i<8;i++) {
                Perf58.Times=new();
                Perf58.Trial=i;
                Perf58.Done=new(TaskCreationOptions.RunContinuationsAsynchronously);
                Perf58.Start=Perf58.Now;
                var pending=ShowExportAsync("PNG");
                var winner=await Task.WhenAny(pending,Perf58.Done.Task,Task.Delay(25000));
                if (winner==pending) await pending;
                Perf58.Emit(new { kind="window", trial=i, marks=Perf58.Times, success=Perf58.Done.Task.IsCompletedSuccessfully });
                if (!Perf58.Done.Task.IsCompletedSuccessfully) throw new Exception("No frame after image binding");
                Perf58.Trial=-1;
                Perf58.Done=null;
                await Task.Delay(80);
                _exportWindow!.ForceClose();
                await pending.WaitAsync(TimeSpan.FromSeconds(10));
                await Task.Delay(300);
            }
            foreach (var format in new[]{"PNG","HTML"}) {
                var target=Path.Combine(UserData.DirectoryPath,"bench."+format.ToLowerInvariant());
                var requestId=Guid.NewGuid().ToString("N");
                var done=new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously);
                void Result(string name, JsonElement payload) {
                    if ((name=="exportDone" || name=="error" || name=="exportCancelled") &&
                        payload.TryGetProperty("requestId",out var id) && id.GetString()==requestId)
                        done.TrySetResult(name);
                }
                _engine.EventReceived+=Result;
                try {
                    var start=Perf58.Now;
                    var response=await _engine.RequestAsync("export",new { requestId,documentEpoch=_engineDocumentEpoch,
                        context="normal",format,target,auto_open=false,output=new { size=4096 } });
                    var state=response.GetProperty("started").GetBoolean() ? await done.Task.WaitAsync(TimeSpan.FromSeconds(150)) : "notStarted";
                    Perf58.Emit(new { kind="export",format,state,ms=Perf58.Now-start,bytes=File.Exists(target)?new FileInfo(target).Length:0L });
                } catch(Exception ex) { Perf58.Emit(new { kind="export",format,error=ex.Message }); }
                finally { _engine.EventReceived-=Result; }
            }
            await _engine.DisposeAsync();
            Environment.Exit(0);
        } catch (Exception ex) {
            Perf58.Emit(new { kind="failure", error=ex.ToString() });
            Environment.Exit(3);
        }
    }
}
