using System;
using System.Collections.Generic;
using Colossal.Serialization.Entities;
using Game;
using Game.SceneFlow;
using Game.Simulation;
using CSLModernMap.Settings;
using UnityEngine;

namespace CSLModernMap.Systems
{
    public sealed partial class MapExportUISystem
    {
        private const float SatelliteDialogCloseDelaySeconds = 0.5f;
        private IEnumerator<object> m_SatelliteExport;

        internal static void StopSatelliteExport() => s_Instance?.CancelSatelliteExport();

        private void CancelSatelliteExportOnLoad(Purpose purpose, GameMode mode) => CancelSatelliteExport();

        private void CancelSatelliteExport()
        {
            var run = m_SatelliteExport;
            if (run == null)
                return;

            GameManager.instance?.StopCoroutine(run);
            run.Dispose();
        }

        private IEnumerator<object> RunSatelliteExport(GameManager game, string directory)
        {
            var steps = CaptureSatelliteExport(game, directory);
            game.onGamePreload += CancelSatelliteExportOnLoad;
            Exception failure = null;
            bool finished = false;
            try
            {
                while (true)
                {
                    try { finished = !steps.MoveNext(); }
                    catch (Exception error) { failure = error; break; }
                    if (finished) break;
                    yield return steps.Current;
                }
            }
            finally
            {
                game.onGamePreload -= CancelSatelliteExportOnLoad;
                m_SatelliteExport = null;
                steps.Dispose();
                if (!finished)
                    FailExport(failure ?? new OperationCanceledException(
                        ModText.Get("CSLModernMap.UI.ExportProgress.SatelliteCancelled")));
            }
        }

        private IEnumerator<object> CaptureSatelliteExport(GameManager game, string directory)
        {
            yield return new WaitForSecondsRealtime(SatelliteDialogCloseDelaySeconds);
            MarkExportStarted("CSLModernMap.UI.ExportProgress.CapturingSatellite");
            var simulation = World.GetExistingSystemManaged<SimulationSystem>();
            var previousSpeed = simulation.selectedSpeed;
            SatelliteCapture.Image satellite = null;
            (string Code, string Message)? satelliteIssue = null;
            ExportResult result;
            string[] text;
            (CmmTrees Trees, string AnRoadNames) attachments;
            try
            {
                using (var images = CaptureSatelliteImage(game, simulation, image => satellite = image))
                {
                    while (true)
                    {
                        try { if (!images.MoveNext()) break; }
                        catch (Exception error)
                        {
                            Mod.log.Warn("[export] Satellite capture failed. Continuing with city data: " + error);
                            satelliteIssue = ("SATELLITE_CAPTURE_FAILED",
                                ModText.Get("CSLModernMap.UI.ExportProgress.SatelliteSkipped"));
                            simulation.selectedSpeed = previousSpeed;
                            break;
                        }
                        yield return images.Current;
                    }
                }

                ExportReport.MarkRunning(satelliteIssue == null
                    ? "CSLModernMap.UI.ExportProgress.CapturingCity"
                    : "CSLModernMap.UI.ExportProgress.CapturingCityWithoutSatellite");
                // Give the UI time to repaint and Unity time to release the capture textures.
                yield return null;
                yield return null;

                result = CaptureCmmExport(out text, out attachments, directory, satellite, satelliteIssue);
            }
            finally
            {
                simulation.selectedSpeed = previousSpeed;
            }

            BeginExportWrite(result, text, attachments, satellite?.Png);
        }

        private IEnumerator<object> CaptureSatelliteImage(GameManager game, SimulationSystem simulation,
            Action<SatelliteCapture.Image> onCaptured)
        {
            simulation.selectedSpeed = 0;
            yield return null;
            yield return null;
            if (simulation.selectedSpeed != 0)
                throw new InvalidOperationException("Unable to pause the city for satellite capture.");

            SatelliteCapture.Image satellite;
            using (var capture = new SatelliteCapture(World, game))
            {
                using (var frames = capture.RunExport())
                    while (frames.MoveNext()) yield return frames.Current;
                satellite = capture.GetImage();
            }
            onCaptured(satellite);
        }
    }
}
