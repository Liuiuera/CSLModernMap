using System;
using System.Collections;
using System.Diagnostics;
using Cinemachine;
using Colossal.UI;
using Game.Rendering;
using Game.SceneFlow;
using Game.Simulation;
using Unity.Entities;
using Unity.Mathematics;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.HighDefinition;
using Object = UnityEngine.Object;

namespace CSLModernMap.Systems
{
    internal sealed class SatelliteCapture : IDisposable
    {
        internal const int ImageSize = 4096;
        private const float CaptureFov = 60f;
        private const float MinimumCaptureLod = 0.5f;
        private const int WarmupFrames = 8;
        private const int StableFrames = 6;
        private const int MaxWaitFrames = 150;
        private const double MaxWaitSeconds = 45;

        private readonly Camera camera;
        private readonly HDAdditionalCameraData hdrp;
        private readonly CameraUpdateSystem cameraSystem;
        private readonly RenderingSystem rendering;
        private readonly BatchMeshSystem batchMeshes;
        private readonly IGameCameraController controller;
        private readonly CinemachineBrain brain;
        private readonly UIView view;
        private readonly bool controllerEnabled, brainEnabled, viewEnabled, wasPhysical, wasOrtho, wasOcclusion;
        private readonly bool wasDynamic, wasCustomSettings, originalHideOverlay;
        private readonly float originalAspect, originalNear, originalFar, originalSize, originalFov, originalFocal;
        private readonly float originalLod;
        private readonly RenderTexture originalTarget;
        private readonly Vector3 originalPosition;
        private readonly Quaternion originalRotation;
        private readonly Matrix4x4 originalProjection, originalCulling;
        private readonly HDAdditionalCameraData.AntialiasingMode originalAA;
        private readonly FrameSettings originalSettings;
        private readonly FrameSettingsOverrideMask originalMask;
        private readonly float2 center;
        private readonly float span, seaLevel, terrainMin, terrainMax;
        private bool entered, customAspect, customProjection, customCulling;
        private int renderedFrames, overlayMismatchFrames;
        private RenderTexture target;
        private byte[] png;
        private float CaptureAltitude => Mathf.Max(terrainMax + 1500f, seaLevel + 3800f);

        internal sealed class Image
        {
            internal readonly float4 Bounds;
            internal readonly byte[] Png;

            internal Image(float4 bounds, byte[] png)
            {
                Bounds = bounds;
                Png = png;
            }
        }

        internal SatelliteCapture(World world, GameManager game)
        {
            cameraSystem = world.GetExistingSystemManaged<CameraUpdateSystem>();
            camera = cameraSystem.activeCamera;
            if (camera == null || !camera.isActiveAndEnabled || !camera.TryGetComponent(out hdrp))
                throw new InvalidOperationException("No active HDRP game camera.");
            rendering = world.GetExistingSystemManaged<RenderingSystem>();
            batchMeshes = world.GetExistingSystemManaged<BatchMeshSystem>();
            originalHideOverlay = rendering.hideOverlay;
            originalLod = rendering.levelOfDetail;
            controller = cameraSystem.activeCameraController;
            controllerEnabled = controller != null && controller.controllerEnabled;
            brain = camera.GetComponent<CinemachineBrain>();
            brainEnabled = brain != null && brain.enabled;
            view = game.userInterface.view;
            viewEnabled = view.enabled;

            originalPosition = camera.transform.position;
            originalRotation = camera.transform.rotation;
            originalTarget = camera.targetTexture;
            originalAspect = camera.aspect;
            originalNear = camera.nearClipPlane;
            originalFar = camera.farClipPlane;
            originalSize = camera.orthographicSize;
            originalFov = camera.fieldOfView;
            originalFocal = camera.focalLength;
            originalProjection = camera.projectionMatrix;
            originalCulling = camera.cullingMatrix;
            wasPhysical = camera.usePhysicalProperties;
            wasOrtho = camera.orthographic;
            wasOcclusion = camera.useOcclusionCulling;
            wasDynamic = hdrp.allowDynamicResolution;
            wasCustomSettings = hdrp.customRenderingSettings;
            originalAA = hdrp.antialiasing;
            originalSettings = hdrp.renderingPathCustomFrameSettings;
            originalMask = hdrp.renderingPathCustomFrameSettingsOverrideMask;

            var terrain = world.GetExistingSystemManaged<TerrainSystem>();
            var area = terrain.playableArea;
            var offset = terrain.playableOffset;
            if (!math.all(math.isfinite(area)) || !math.all(math.isfinite(offset))
                || area.x <= 0 || math.abs(area.x - area.y) > 0.01f)
                throw new InvalidOperationException("Satellite capture requires valid square playable bounds.");
            span = area.x;
            center = offset + area * 0.5f;
            var data = terrain.GetHeightData(true);
            if (!data.isCreated || data.heights.Length == 0 || data.scale.y <= 0)
                throw new InvalidOperationException("Terrain elevations are unavailable.");
            ushort min = ushort.MaxValue, max = 0;
            foreach (ushort height in data.heights)
            {
                if (height < min) min = height;
                if (height > max) max = height;
            }
            terrainMin = min / data.scale.y - data.offset.y;
            terrainMax = max / data.scale.y - data.offset.y;
            seaLevel = world.GetExistingSystemManaged<WaterSystem>().SeaLevel;
        }

        internal IEnumerator RunExport()
        {
            Enter();
            return Capture();
        }

        internal Image GetImage() => new Image(WorldBounds(center, span), png);

        private static float4 WorldBounds(float2 at, float width) =>
            new float4(at - width / 2, at + width / 2);

        private void Enter()
        {
            entered = true;
            camera.ResetAspect();
            customAspect = !Mathf.Approximately(originalAspect, camera.aspect);
            camera.ResetProjectionMatrix();
            customProjection = originalProjection != camera.projectionMatrix;
            if (customProjection)
                camera.projectionMatrix = originalProjection;
            camera.ResetCullingMatrix();
            customCulling = originalCulling != camera.cullingMatrix;

            if (controller != null)
                controller.controllerEnabled = false;
            if (brainEnabled)
                brain.enabled = false;
            view.enabled = false;
            camera.useOcclusionCulling = false;
            camera.usePhysicalProperties = false;
            hdrp.allowDynamicResolution = false;
            hdrp.antialiasing = HDAdditionalCameraData.AntialiasingMode.SubpixelMorphologicalAntiAliasing;
            RenderPipelineManager.endCameraRendering += OnEndCameraRendering;
        }

        private IEnumerator Capture()
        {
            var altitude = CaptureAltitude;
            var lod = Mathf.Max(originalLod, MinimumCaptureLod);
            if (ImageSize > SystemInfo.maxTextureSize)
                throw new NotSupportedException("Resolution exceeds the GPU texture size limit.");

            target = new RenderTexture(ImageSize, ImageSize, 24, RenderTextureFormat.ARGB32,
                RenderTextureReadWrite.sRGB);
            if (!target.Create())
                throw new InvalidOperationException("Unable to allocate the capture render texture.");

            camera.targetTexture = target;
            camera.aspect = 1f;
            var position = new Vector3(center.x, altitude, center.y);
            camera.transform.SetPositionAndRotation(position, Quaternion.Euler(90, 0, 0));
            camera.orthographic = true;
            camera.orthographicSize = span / 2f;
            camera.nearClipPlane = 1;
            camera.farClipPlane = altitude - Mathf.Min(terrainMin, seaLevel) + 1024;
            // CS2 still uses FOV for LOD selection in an orthographic view.
            camera.fieldOfView = CaptureFov;
            camera.ResetProjectionMatrix();
            camera.ResetCullingMatrix();
            var requestedMatrix = camera.projectionMatrix;
            var requestedCulling = camera.cullingMatrix;

            var settings = originalSettings;
            var mask = wasCustomSettings ? originalMask : default;
            Disable(ref settings, ref mask, FrameSettingsField.AtmosphericScattering);
            Disable(ref settings, ref mask, FrameSettingsField.VolumetricClouds);
            Disable(ref settings, ref mask, FrameSettingsField.DepthOfField);
            Disable(ref settings, ref mask, FrameSettingsField.MotionBlur);
            Disable(ref settings, ref mask, FrameSettingsField.PaniniProjection);
            hdrp.customRenderingSettings = true;
            hdrp.renderingPathCustomFrameSettings = settings;
            hdrp.renderingPathCustomFrameSettingsOverrideMask = mask;
            // Same render flag used by Photo Mode, without changing the active tool or input.
            rendering.hideOverlay = true;
            rendering.levelOfDetail = lod;
            renderedFrames = 0;
            overlayMismatchFrames = 0;
            var warmup = Stopwatch.StartNew();
            var frameWait = new WaitForEndOfFrame();
            int stableFrames = 0, previousMeshCount = -1, previousRenderedFrames = 0;
            for (int frame = 1; frame <= MaxWaitFrames; frame++)
            {
                yield return frameWait;
                int meshCount = batchMeshes.loadedMeshCount;
                if (renderedFrames > previousRenderedFrames && batchMeshes.loadingRemaining == 0
                    && meshCount == previousMeshCount
                    && Mathf.Abs(rendering.frameLod - lod) <= 0.0005f)
                    stableFrames++;
                else
                    stableFrames = 0;
                previousMeshCount = meshCount;
                previousRenderedFrames = renderedFrames;
                if (frame >= WarmupFrames && (stableFrames >= StableFrames
                    || warmup.Elapsed.TotalSeconds >= MaxWaitSeconds))
                    break;
            }

            var hd = HDCamera.GetOrCreate(camera);
            bool projectionPreserved = camera.projectionMatrix == requestedMatrix;
            bool cullingPreserved = camera.cullingMatrix == requestedCulling;
            bool posePreserved = camera.transform.position == position
                && camera.transform.rotation == Quaternion.Euler(90, 0, 0);
            if (!projectionPreserved || !cullingPreserved || !posePreserved || !camera.orthographic)
                throw new InvalidOperationException("The game changed the satellite camera projection or position.");
            if (stableFrames < StableFrames)
                throw new InvalidOperationException("City rendering did not settle in time for satellite capture.");
            if (renderedFrames == 0 || cameraSystem.activeCamera != camera || camera.targetTexture != target
                || !target.IsCreated())
                throw new InvalidOperationException("The active camera did not render to the capture texture.");
            if (overlayMismatchFrames != 0 || !rendering.hideOverlay)
                throw new InvalidOperationException("The game changed the overlay state during the capture.");
            if (hd.actualWidth != ImageSize || hd.actualHeight != ImageSize)
                throw new InvalidOperationException("The camera rendered at a different resolution than requested.");

            var pixels = new Texture2D(ImageSize, ImageSize, TextureFormat.RGB24, false);
            try
            {
                var previousTarget = RenderTexture.active;
                try
                {
                    RenderTexture.active = target;
                    pixels.ReadPixels(new Rect(0, 0, ImageSize, ImageSize), 0, 0, false);
                }
                finally
                {
                    RenderTexture.active = previousTarget;
                }
                png = ImageConversion.EncodeToPNG(pixels);
                if (png == null || png.Length == 0)
                    throw new InvalidOperationException("Unity returned no PNG data.");
            }
            finally
            {
                Object.Destroy(pixels);
            }
        }

        private void OnEndCameraRendering(ScriptableRenderContext context, Camera renderedCamera)
        {
            if (renderedCamera != camera)
                return;
            renderedFrames++;
            if (!rendering.hideOverlay)
                overlayMismatchFrames++;
        }

        private static void Disable(ref FrameSettings settings, ref FrameSettingsOverrideMask mask,
            FrameSettingsField field)
        {
            settings.SetEnabled(field, false);
            mask.mask[(uint)field] = true;
        }

        private void ReleaseTarget()
        {
            if (target == null)
                return;
            camera.targetTexture = originalTarget;
            target.Release();
            Object.Destroy(target);
            target = null;
        }

        public void Dispose()
        {
            if (entered)
            {
                RenderPipelineManager.endCameraRendering -= OnEndCameraRendering;
                ReleaseTarget();
                camera.transform.SetPositionAndRotation(originalPosition, originalRotation);
                camera.useOcclusionCulling = wasOcclusion;
                camera.orthographic = wasOrtho;
                camera.orthographicSize = originalSize;
                camera.nearClipPlane = originalNear;
                camera.farClipPlane = originalFar;
                camera.usePhysicalProperties = wasPhysical;
                if (wasPhysical)
                    camera.focalLength = originalFocal;
                else
                    camera.fieldOfView = originalFov;
                camera.ResetAspect();
                if (customAspect)
                    camera.aspect = originalAspect;
                camera.ResetProjectionMatrix();
                if (customProjection)
                    camera.projectionMatrix = originalProjection;
                camera.ResetCullingMatrix();
                if (customCulling)
                    camera.cullingMatrix = originalCulling;
                hdrp.customRenderingSettings = wasCustomSettings;
                hdrp.renderingPathCustomFrameSettings = originalSettings;
                hdrp.renderingPathCustomFrameSettingsOverrideMask = originalMask;
                hdrp.allowDynamicResolution = wasDynamic;
                hdrp.antialiasing = originalAA;
                rendering.hideOverlay = originalHideOverlay;
                rendering.levelOfDetail = originalLod;
                if (controller != null)
                    controller.controllerEnabled = controllerEnabled;
                if (brainEnabled)
                    brain.enabled = true;
                view.enabled = viewEnabled;
                entered = false;
            }
        }
    }
}
