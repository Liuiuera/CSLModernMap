import AppKit

struct PreviewSceneIdentity: Equatable {
    let epoch: Int
    let scene: String
    let revision: Int

    func isPresented(by frame: JSON) -> Bool {
        guard !scene.isEmpty, frame["sceneId"] as? String == scene,
              frame["revision"] as? Int == revision else { return false }
        switch frame["type"] as? String {
        case "sceneLoaded":
            let completion = object(frame["performance"])["completion"] as? String
            return completion == "applied" || completion == "idle"
        case "scenePresentationReady": return true
        default: return false
        }
    }
}

struct FieldUpdate {
    let method: String
    let params: JSON
    let refresh: Bool
    let epoch: Int
    let previewScene: PreviewSceneIdentity?
    let context: String
}

extension InterfaceController {
    var previewIdentity: PreviewSceneIdentity { PreviewSceneIdentity(epoch: epoch, scene: sceneID, revision: revision) }
    private var previewControlsAvailable: Bool {
        cityDraft == nil && engineReady && !terminating && !busy && !sceneID.isEmpty && snapshot["hasDocument"] as? Bool == true
    }
    var previewControlsEnabled: Bool { context == "map" && previewControlsAvailable }
    var previewRotationEnabled: Bool {
        (context == "map" || context == "transit") && previewControlsAvailable && !staticMode && mapPlaceholder.state == .ready
    }

    func cancelMapLoading() {
        guard pendingCityEditors == nil, cityDraft == nil, !staticMode else { cancelTask(); return }
        let document = epoch
        run { [self] in
            guard document == epoch, case .loading = mapPlaceholder.state else { return }
            let result = try await engine.request("cancel", ["preview": true])
            guard document == epoch, case .loading = mapPlaceholder.state,
                  let next = result["previewRevision"] as? Int, next > revision else { return }
            // The engine advances the revision when it retires the current preview.
            sceneID = ""; revision = next
            presentedScene = nil; completePreviewScene = nil
            previewLayerWrites.removeAll()
            showMapState(.empty("预览已取消"))
            showStatus(localized("任务已取消"), kind: .ready)
            updateCommands()
        }
    }

    func sendMapLabelVisibility() {
        guard context == "map", cityDraft == nil, !staticMode, viewer.ready, !sceneID.isEmpty,
              var display = snapshot["mapPoiDisplay"] as? JSON else { return }
        let labels = object(snapshot["labelChildren"])
        let fields = object(snapshot["fields"])
        let transit = object(snapshot["mapTransitOptions"])
        display["type"] = "setLabelVisibility"
        display["sceneId"] = sceneID
        display["revision"] = revision
        display["road"] = labels["road_text"]
        display["district"] = labels["district_text"]
        display["gameNames"] = fields["road.game_names"]
        display["zone"] = defaultVisibility(MapSymbolCategory.iconText.title)
        display["options"] = ["facilities_enabled": transit["facilities_enabled"],
                              "station_name_placement": transit["station_name_placement"]].compactMapValues { $0 }
        viewer.send(display)
    }

    func sendPreviewUiState(force: Bool = false) {
        guard viewer.ready else { return }
        let symbols = Dictionary(uniqueKeysWithValues: MapSymbolCategory.allCases.map {
            ($0.rawValue, defaultVisibility($0.title))
        })
        let state: JSON = ["type": "setPreviewUiState", "layers": viewerLayers(), "symbolLayers": symbols,
                     "enabled": previewControlsEnabled, "rotationEnabled": previewRotationEnabled, "guideAvailable": !sceneID.isEmpty,
                     "pendingLayers": previewLayerWrites.filter { $0.value == previewIdentity }.map { $0.key }.sorted(),
                     "sceneId": sceneID, "revision": revision]
        if !force, let previous = lastPreviewUiState, (previous as NSDictionary).isEqual(to: state) { return }
        lastPreviewUiState = state
        viewer.send(state)
    }

    func requestPreviewLayer(_ frame: JSON) {
        guard textValue(frame["sceneId"]) == sceneID, frame["revision"] as? Int == revision else { return }
        let layer = textValue(frame["layer"])
        let knownLayer = MapSymbolCategory(rawValue: layer) != nil || object(snapshot["layers"])[layer] is Bool
        guard layer != "label", knownLayer, let visible = frame["visible"] as? Bool, previewControlsEnabled else {
            sendPreviewUiState(force: true)
            return
        }
        let identity = previewIdentity
        guard previewLayerWrites[layer] != identity else { return }
        previewLayerWrites[layer] = identity
        sendPreviewUiState()
        changeLayerVisibility(layer, enabled: visible, previewScene: identity)
    }

    func applyMapRotation(_ angle: Int) {
        var output = object(snapshot["output"])
        output["rotation"] = angle
        snapshot["output"] = output
        if staticMode {
            run { [self] in
                guard staticMode, object(snapshot["output"])["rotation"] as? Int == angle else { return }
                try await renderStaticPreview()
            }
        } else { viewer.send(["type": "setOutputRotation", "rotation": angle]) }
    }

    func requestMapRotation(_ frame: JSON) {
        guard previewRotationEnabled,
              textValue(frame["sceneId"]) == sceneID, frame["revision"] as? Int == revision,
              let delta = frame["delta"] as? Int, delta == -90 || delta == 90 else { return }
        update("setOutputOption", ["key": "rotationDelta", "value": delta], refresh: false, previewScene: previewIdentity)
    }
}
