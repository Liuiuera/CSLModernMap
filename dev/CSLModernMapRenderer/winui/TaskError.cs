// 保存错误摘要及可复制诊断，不以异常名称推断修复建议。
using System.ComponentModel;
using System.Reflection;
using System.Text.Json;

namespace CSLModernMapWinUI;

internal sealed class TaskError : InvalidOperationException
{
    internal string Details { get; }
    internal JsonElement? Payload { get; }

    internal string? Category { get; }
    internal bool IsMemoryFailure => Category == "memory";
    internal bool HasFileFailure => Category is "input" or "city_json" or "permission" or "missing_file";

    internal TaskError(string message, string details, JsonElement? payload = null, string? category = null) : base(message)
    {
        Details = details;
        Payload = payload;
        Category = category ?? (payload is { } data && data.TryGetProperty("category", out var value) &&
            value.ValueKind == JsonValueKind.String ? value.GetString() : null);
    }

    internal TaskError WithDetails(string details) => new(Message, details, Payload, Category);

    internal static TaskError FromPayload(JsonElement payload) => new(
        payload.TryGetProperty("message", out var message) && payload.TryGetProperty("category", out _)
            ? message.GetString() ?? UiLanguage.Text("Failure_Internal") : UiLanguage.Text("Failure_Internal"),
        string.Join("\n\n", payload.EnumerateObject().Select(field => $"{field.Name}: {field.Value}")), payload.Clone());

    internal static TaskError FromException(Exception error, string operation = "", string stage = "")
    {
        if (error is TaskError failure) return failure;
        var category = error switch
        {
            _ when IsAllocationFailure(error) => "memory",
            UnauthorizedAccessException => "permission",
            FileNotFoundException or DirectoryNotFoundException => "missing_file",
            _ => "internal",
        };
        var reason = category switch
        {
            "memory" => "Failure_Memory",
            "permission" => "Failure_Permission",
            "missing_file" => "Failure_MissingFile",
            _ => "Failure_Internal",
        };
        return new((string.IsNullOrWhiteSpace(operation) ? UiLanguage.Text("Failure_Operation") : operation) + "。" + UiLanguage.Text(reason),
            $"Version: {Assembly.GetExecutingAssembly().GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion}\nOperation: {operation}\nStage: {stage}\nException: {error.GetType().FullName}\nHRESULT: 0x{error.HResult:X8}\n{error}", category: category);
    }

    private static bool IsAllocationFailure(Exception? error)
    {
        for (; error is not null; error = error.InnerException)
        {
            if (error is OutOfMemoryException || (uint)error.HResult is 0x80070008 or 0x8007000E or 0x800705AF ||
                error is Win32Exception { NativeErrorCode: 8 or 14 or 1455 }) return true;
        }
        return false;
    }

    internal static TaskError EngineStopped(string detail, int? exitCode) => new(
        UiLanguage.Text(IsMemoryExit(exitCode) ? "Failure_Memory" : "Failure_EngineStopped"),
        FromException(new IOException(detail), stage: "engineExit").Details,
        category: IsMemoryExit(exitCode) ? "memory" : null);

    // STATUS_NO_MEMORY and STATUS_COMMITMENT_LIMIT can be reported as process exit codes.
    internal static bool IsMemoryExit(int? exitCode) => (uint?)exitCode is 0xC0000017 or 0xC000012D;
}
