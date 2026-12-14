using System;
using System.Collections;
using System.Threading;
using CSLModernMap.Exporter;
using UnityEngine;

namespace CSLModernMap.UI
{
    internal delegate void ExportCompleted(ExportSummary summary, Exception error);

    internal sealed class ExportTaskRunner : MonoBehaviour
    {
        private static ExportTaskRunner instance;
        private CSLModernMapExporter exporter;
        private ExportProgress progress;
        private ExportCompleted completion;
        private volatile bool workerDone;
        private SimulationCaptureGate captureGate;
        private Exception failure;
        private bool writing;

        internal static void Begin(CSLModernMapExporter exporter, ExportProgress progress, ExportCompleted completion)
        {
            ExportTaskRunner runner = Ensure();
            if (runner.exporter != null) throw new InvalidOperationException("An export is already running");
            runner.exporter = exporter; runner.progress = progress; runner.completion = completion;
            runner.failure = null; runner.writing = false; runner.workerDone = false;
            runner.captureGate = new SimulationCaptureGate();
            try
            {
                runner.captureGate.Begin();
                runner.StartCoroutine(runner.Capture());
            }
            catch (Exception ex) { runner.captureGate.Release(); runner.failure = ex; runner.Finish(); }
        }

        internal static ExportTaskRunner Ensure()
        {
            if (instance == null)
            {
                GameObject tasks = new GameObject("CSLModernMap Export Tasks");
                DontDestroyOnLoad(tasks);
                instance = tasks.AddComponent<ExportTaskRunner>();
            }
            return instance;
        }

        internal static void CancelCapture()
        {
            SatelliteExport.Cancel();
            if (instance == null || instance.exporter == null || instance.writing) return;
            instance.StopAllCoroutines();
            instance.captureGate.Release();
            instance.failure = new OperationCanceledException("City unloaded during capture");
            instance.Finish();
        }

        private IEnumerator Capture()
        {
            IEnumerator steps = exporter.CaptureSteps(captureGate.PreviousPause, progress);
            try
            {
                while (!captureGate.Ready) yield return null;
                while (Advance(steps)) yield return null;
            }
            finally
            {
                try { ((IDisposable)steps).Dispose(); }
                finally { captureGate.Release(); }
            }
            if (failure == null) StartWriter();
            if (!writing) Finish();
        }

        private bool Advance(IEnumerator capture)
        {
            try { return capture.MoveNext(); }
            catch (Exception ex) { failure = ex; return false; }
        }

        private void StartWriter()
        {
            MapSnapshot captured = exporter.CapturedSnapshot;
            try
            {
                Thread worker = new Thread(delegate()
                {
                    try { exporter.WriteSnapshot(captured, progress); }
                    catch (Exception ex) { failure = ex; }
                    finally { workerDone = true; }
                });
                worker.IsBackground = true; worker.Name = "CSLModernMap CMM Writer";
                writing = true;
                worker.Start();
            }
            catch (Exception ex) { writing = false; failure = ex; }
        }

        private void Finish()
        {
            ExportCompleted callback = completion; completion = null;
            callback(exporter.Summary, failure);
            exporter = null; writing = false;
        }

        public void Update()
        {
            if (writing && workerDone) Finish();
            ExportActions.RefreshProgressUI();
        }

        public void OnDestroy()
        {
            SatelliteExport.Cancel();
            if (captureGate != null) captureGate.Release();
        }
    }
}
