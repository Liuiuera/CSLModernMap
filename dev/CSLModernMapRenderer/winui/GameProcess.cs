using System.Diagnostics;

namespace CSLModernMapWinUI;

internal static class GameProcess
{
    private static readonly string[] Names = ["Cities", "Cities2"];

    internal static bool IsRunning()
    {
        foreach (var name in Names)
        {
            var processes = Process.GetProcessesByName(name);
            foreach (var process in processes) process.Dispose();
            if (processes.Length > 0) return true;
        }
        return false;
    }
}
