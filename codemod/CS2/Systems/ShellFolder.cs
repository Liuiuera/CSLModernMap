using System.Diagnostics;
using System.Runtime.InteropServices;

namespace CSLModernMap.Systems
{
    internal static class ShellFolder
    {
        internal static void Open(string directory)
        {
            var start = RuntimeInformation.IsOSPlatform(OSPlatform.Windows)
                ? new ProcessStartInfo(directory) { UseShellExecute = true }
                : new ProcessStartInfo(RuntimeInformation.IsOSPlatform(OSPlatform.OSX) ? "open" : "xdg-open",
                    "\"" + directory.Replace("\"", "\\\"") + "\"") { UseShellExecute = false };
            Process.Start(start)?.Dispose();
        }
    }
}
