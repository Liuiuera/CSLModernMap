using System;
using System.Globalization;
using CSLModernMap.Settings;

namespace CSLModernMap.Systems
{
    internal sealed class ExportResult
    {
        internal ExportResult(
            string path,
            DateTime localTime,
            int nodeCount,
            int networkCount,
            int buildingCount,
            int stopCount,
            int lineCount,
            int issueCount,
            string firstIssue)
        {
            Path = path;
            LocalTime = localTime;
            NodeCount = nodeCount;
            NetworkCount = networkCount;
            BuildingCount = buildingCount;
            StopCount = stopCount;
            LineCount = lineCount;
            IssueCount = issueCount;
            FirstIssue = firstIssue;
        }

        internal string Path { get; }

        internal DateTime LocalTime { get; }

        internal int NodeCount { get; }

        internal int NetworkCount { get; }

        internal int BuildingCount { get; }

        internal int StopCount { get; }

        internal int LineCount { get; }

        internal int IssueCount { get; }

        internal string FirstIssue { get; }

        internal string FileName => System.IO.Path.GetFileName(Path);
    }

    /// <summary>记录导出状态并生成结果文案</summary>
    internal static class ExportReport
    {
        private const string Writing = "CSLModernMap.UI.ExportProgress.Writing";
        private static string s_Stage;
        private static volatile int s_Progress;
        private static string s_Failure;
        private static ExportResult s_Last;
        private static string s_ViewerWarning;
        private static string s_PreviousFile;

        internal static bool IsBusy => s_Stage != null;

        internal static void ResetDirectory()
        {
            s_Last = null;
            s_Failure = null;
            s_PreviousFile = null;
        }

        internal static void MarkQueued() => s_Stage = "CSLModernMap.UI.ExportProgress.Waiting";

        internal static void MarkRunning(string statusKey = "CSLModernMap.UI.ExportReport.StatusText.EA8EE21FF0")
            => s_Stage = statusKey;

        internal static void BeginWriting()
        {
            s_Progress = 0;
            s_Stage = Writing;
        }

        internal static void ReportProgress(int percent) => s_Progress = percent;

        internal static void MarkSucceeded(ExportResult result, string viewerWarning)
        {
            s_Stage = null;
            s_Failure = null;
            s_Last = result;
            s_ViewerWarning = viewerWarning;
        }

        internal static void MarkFailed(string reason)
        {
            s_Stage = null;
            s_Failure = reason;
        }

        internal static string StatusText
        {
            get
            {
                if (s_Stage == Writing)
                    return string.Format(CultureInfo.InvariantCulture, ModText.Get(Writing), s_Progress);
                if (IsBusy) return ModText.Get(s_Stage);
                if (s_Failure != null) return FailureNotice(s_Failure);
                if (s_Last == null) return ModText.Get("CSLModernMap.UI.ExportReport.StatusText.82C55B1779");

                var summary = s_Last.IssueCount == 0
                    ? ModText.Get("CSLModernMap.UI.ExportReport.StatusText.5603E01058")
                    : string.Format(CultureInfo.InvariantCulture, ModText.Get("CSLModernMap.UI.ExportReport.StatusText.365411E7D4"),
                        s_Last.IssueCount, s_Last.FirstIssue);
                return WithViewerWarning(summary);
            }
        }

        internal static string LastExportText
        {
            get
            {
                if (s_Last != null) return FormatFile(s_Last.FileName, s_Last.LocalTime);
                s_PreviousFile ??= ExportPaths.FindNewestExport() is { } file
                    ? FormatFile(file.FileName, file.LocalTime) : "";
                return s_PreviousFile.Length > 0 ? s_PreviousFile
                    : ModText.Get("CSLModernMap.UI.ExportReport.LastExportText.74BA37514F");
            }
        }

        private static string FormatFile(string name, DateTime time) =>
            time.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + " · " + name;

        internal static string CountsText => s_Last == null ? "—" :
            string.Format(CultureInfo.InvariantCulture, ModText.Get("CSLModernMap.UI.ExportReport.CountsText.0DA09FCB63"),
                s_Last.NodeCount, s_Last.NetworkCount, s_Last.BuildingCount, s_Last.StopCount, s_Last.LineCount);

        internal static string NoticeTitle => ModText.Get("CSLModernMap.UI.ExportReport.NoticeTitle.5E5DE0524E");

        internal static string StartNotice =>
            ModText.Get("CSLModernMap.UI.ExportReport.StartNotice.D8426601FD");

        private static string WithViewerWarning(string message) =>
            s_ViewerWarning == null ? message : message + "\n" + s_ViewerWarning;

        internal static string ResultNotice(ExportResult result)
        {
            if (result.IssueCount > 0)
            {
                return WithViewerWarning(string.Format(CultureInfo.InvariantCulture,
                    ModText.Get("CSLModernMap.UI.ExportReport.ResultNotice.7978DA43CD"),
                    result.IssueCount, result.FirstIssue, result.FileName));
            }

            return WithViewerWarning(string.Format(CultureInfo.InvariantCulture,
                ModText.Get("CSLModernMap.UI.ExportReport.ResultNotice.B802072C00"),
                result.FileName, result.NodeCount, result.NetworkCount,
                result.BuildingCount, result.StopCount, result.LineCount));
        }

        internal static string FailureNotice(string reason) =>
            ModText.Get("CSLModernMap.UI.ExportReport.FailureNotice.C55E9D64E5") + reason;

        internal static string NoCityReason =>
            ModText.Get("CSLModernMap.UI.ExportReport.NoCityReason.232E5446BE");

        internal static string OpenFailed(string directory) =>
            string.Format(CultureInfo.InvariantCulture, ModText.Get("CSLModernMap.UI.ExportReport.OpenFailed.AA6D1F5DC8"), directory);

        internal static string ShortReason(Exception e)
        {
            var message = e.Message.Replace("\r", " ").Replace("\n", " ").Trim();
            if (e is System.IO.IOException || e is UnauthorizedAccessException)
            {
                var directory = ExportPaths.ExportDirectory;
                return string.IsNullOrEmpty(directory) || message.Contains(directory) ? message : message + "\n" + directory;
            }

            if (message.Length > 80) message = message.Substring(0, 80) + "…";
            return message.Length == 0 ? e.GetType().Name : e.GetType().Name + ": " + message;
        }
    }
}
