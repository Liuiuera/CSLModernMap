using System.Diagnostics;

namespace CSLModernMapWinUI;

internal static class GameProcess
{
    private static readonly string[] Names = ["Cities", "Cities2"];

    internal static bool IsRunning()
    {
        try
        {
            foreach (var name in Names)
            {
                var processes = Process.GetProcessesByName(name);
                foreach (var process in processes) process.Dispose();
                if (processes.Length > 0) return true;
            }
        }
        catch (Exception error)
        {
            // The advice is optional; denied process access must not prevent opening a map.
            StartupTrace.Write("Game process detection skipped: " + error);
        }
        return false;
    }
}
