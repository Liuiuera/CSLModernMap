// Keep the console separate from the windowless WinUI engine.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading.Tasks;

internal static class Launcher
{
    private static int Main(string[] args)
    {
        // Forward the original Windows quoting, including empty arguments and trailing backslashes.
        string command = Environment.CommandLine;
        int end = command.StartsWith("\"", StringComparison.Ordinal)
            ? command.IndexOf('"', 1) + 1 : command.IndexOfAny(new[] { ' ', '\t' });
        string engine = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "engine", "CSLModernMapEngine.exe");
        var start = new ProcessStartInfo(engine, "cli " + (end < 0 ? "" : command.Substring(end)))
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true
        };
        start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        start.EnvironmentVariables["CSLMM_CLI_CANCEL_PIPE"] = "1";
        var previous = Console.OutputEncoding;
        try
        {
            Console.OutputEncoding = new UTF8Encoding(false);
            using (var child = Process.Start(start))
            {
                ConsoleCancelEventHandler cancel = (sender, ev) =>
                {
                    ev.Cancel = true;
                    child.StandardInput.Close();
                };
                Console.CancelKeyPress += cancel;
                try
                {
                    var output = child.StandardOutput.BaseStream.CopyToAsync(Console.OpenStandardOutput());
                    var errors = child.StandardError.BaseStream.CopyToAsync(Console.OpenStandardError());
                    child.WaitForExit();
                    Task.WaitAll(output, errors);
                    return child.ExitCode;
                }
                finally { Console.CancelKeyPress -= cancel; }
            }
        }
        catch (Win32Exception)
        {
            if (Array.IndexOf(args, "--json") >= 0)
                Console.WriteLine("{\"schemaVersion\":1,\"ok\":false,\"error\":{\"code\":\"ENGINE_UNAVAILABLE\",\"message\":\"Cannot start CSLModernMap engine\"},\"warnings\":[]}");
            else
                Console.Error.WriteLine("Cannot start " + engine);
            return 1;
        }
        finally { Console.OutputEncoding = previous; }
    }
}
