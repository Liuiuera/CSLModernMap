// 启动 WinUI 程序并配置进程级服务。
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace CSLModernMapWinUI;

public static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        var openWindow = args switch
        {
            [] or ["gui"] => true,
            [var path] => File.Exists(path),
            // 旧版 Mod 显式传入 gui 时，文件丢失仍由窗口提示。
            ["gui", var path] => !string.IsNullOrWhiteSpace(path) && (!path.StartsWith('-') || File.Exists(path)),
            _ => false,
        };
        if (!openWindow) return 2;
#if DEBUG
        DualBay.Configure(args);
#endif

        WinRT.ComWrappersSupport.InitializeComWrappers();
        Application.Start(_ =>
        {
            SynchronizationContext.SetSynchronizationContext(
                new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
            new App();
        });
        return 0;
    }
}
