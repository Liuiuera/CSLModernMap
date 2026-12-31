import AppKit

let layerKeys = ["卫星影像":"satellite", "地形":"terrain", "林区":"forest", "水域":"water", "道路":"road", "建筑":"building", "自然景观":"natural_landscape", "铁路":"railway", "建成区":"built_area", "功能片区":"poi_area", "路况":"traffic", "公共交通":"metro", "行政区划":"district", "功能区划":"zone", "水印":"watermark"]
    .merging(Dictionary(uniqueKeysWithValues: MapSymbolCategory.allCases.map { ($0.title, $0.rawValue) })) { current, _ in current }

extension InterfaceController {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        buildMenus(); buildWindow(); window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        rmpKeyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self else { return event }
            return self.routeMetroKey(event)
        }
        engine.event = { [weak self] name, payload in self?.engineEvent(name, payload) }
        engine.failed = { [weak self] error in
            guard let self = self else { return }
            self.engineReady = false; self.engineBusy = false; self.pendingCityEditors = nil
            self.phoneShare?.window.close()
            self.cityGrowth.close()
            self.fieldQueue.removeAll(); self.toolTasks.removeAll()
            self.previewLayerWrites.removeAll()
            self.dismissStatus()
            self.showMapState(.unavailable("地图预览不可用"))
            self.rmp.fail(error)
            self.activeExport?.failed(error)
            self.updateCommands()
        }
        viewer.event = { [weak self] frame in self?.viewerEvent(frame) }
        viewer.failed = { [weak self] error in
            guard let self = self else { return }
            self.cityDraft?.previewFailed()
            if self.staticMode { self.showError(error) }
            else { self.showPreviewError(error, forceUnavailable: true) }
        }
        let args = CommandLine.arguments
        #if CMM_INTEGRATION_CHECKS
        smoke = NativeSmoke(owner: self, arguments: args)
        #endif
        run { [self] in
            try engine.start()
            let protocolVersion = 1.1
            let hello = try await engine.request("hello", ["protocolVersion": protocolVersion])
            guard hello["protocolVersion"] as? Double == protocolVersion else { throw AppFailure(message: "引擎协议不兼容") }
            metadata = try await engine.request("getUiMetadata")
            engineReady = true; try await refreshSnapshot(); applyLanguage()
            do { try await startInteractivePreview(); showStatus(localized("请打开城市")) }
            catch { showPreviewError(error, forceUnavailable: true) }
            #if CMM_INTEGRATION_CHECKS
            if let smoke { smoke.start(); return }
            #endif
            if let i = args.firstIndex(of: "--open"), args.indices.contains(i + 1) {
                try await openCity(URL(fileURLWithPath: args[i + 1]))
            } else if args.dropFirst().first == "gui", args.count > 2 {
                try await openCity(URL(fileURLWithPath: args[2]))
            }
        }
    }
    func run(_ action: @escaping @MainActor () async throws -> Void) {
        Task { @MainActor in
            guard !terminating else { return }
            do { try await action() }
            catch is CancellationError {}
            catch { if !terminating { showError(error) } }
        }
    }
    func showPreviewError(_ error: Error, forceUnavailable: Bool = false) {
        cityGrowth.close()
        let command = "重新启动交互预览"
        let wasLoading: Bool
        if case .loading = mapPlaceholder.state { wasLoading = true } else { wasLoading = false }
        let canvasUnavailable = !staticMode && (forceUnavailable || wasLoading)
        if canvasUnavailable { pendingQuality = nil }
        let canRetry = commandEnabled(command)
        if canvasUnavailable {
            let message = "地图预览不可用"
            showMapState(engineReady && context != "metro" && cityDraft == nil
                         ? .previewFailed(message) : .unavailable(message))
            mapPlaceholder.enableRetry(canRetry)
        }
        let retry: (() -> Void)? = canRetry ? { [weak self] in self?.execute(command) } : nil
        showError(error, retry: retry)
    }
    func showError(_ error: Error, retry: (() -> Void)? = nil) {
        let details = (error as? AppFailure)?.details ?? error.localizedDescription
        FileHandle.standardError.write(Data((details + "\n").utf8))
        lastFailureDetails = details
        showStatus(localized("操作未完成"))
        #if CMM_INTEGRATION_CHECKS
        if let smoke { smoke.fail(error); return }
        #endif
        let parent = NSApp.keyWindow ?? window!
        guard parent.attachedSheet == nil else { return }
        let alert = NSAlert()
        alert.messageText = localized("操作未完成")
        alert.alertStyle = .warning
        alert.addButton(withTitle: localized(retry == nil ? "关闭" : "重试"))
        alert.addButton(withTitle: localized("查看报错"))
        if retry != nil { alert.addButton(withTitle: localized("关闭")).keyEquivalent = "\u{1b}" }
        alert.beginSheetModal(for: parent) { [weak self] response in
            if response == .alertFirstButtonReturn { retry?() }
            else if response == .alertSecondButtonReturn { self?.showTextWindow("报错详情", details) }
        }
    }
    func refreshSnapshot() async throws {
        let state = try await engine.request("getSnapshot")
        applySnapshot(state)
    }
    func applySnapshot(_ state: JSON) {
        guard (state["documentEpoch"] as? Int ?? 0) >= epoch else { return }
        var state = state
        // A snapshot requested before the statistics event may arrive after it.
        if let mapStatistics, state["documentEpoch"] as? Int == epoch, object(state["stats"])["available"] as? Bool == false {
            state["stats"] = mapStatistics
        }
        let previousTheme = currentTheme
        let incomingThemes = array(state["themes"]).compactMap(MapTheme.init)
        let themesChanged = themes != incomingThemes
        let layerAvailabilityChanged = textValue(snapshot["sourceGame"]) != textValue(state["sourceGame"])
        let overviewChanged = snapshot["documentEpoch"] as? Int != state["documentEpoch"] as? Int
            || snapshot["hasDocument"] as? Bool != state["hasDocument"] as? Bool
            || textValue(object(snapshot["cityInfo"])["name"]) != textValue(object(state["cityInfo"])["name"])
            || !(object(snapshot["stats"]) as NSDictionary).isEqual(to: object(state["stats"]))
        snapshot = state; themes = incomingThemes
        for theme in incomingThemes where pendingAppearancePreviews[theme.id] != nil {
            if let image = theme.thumbnail, let (view, placeholder) = pendingAppearancePreviews.removeValue(forKey: theme.id) {
                view.image = image
                placeholder.removeFromSuperview()
            }
        }
        if let generation = state["documentEpoch"] as? Int { epoch = generation }
        let info = object(state["cityInfo"]); window.title = textValue(info["name"]).isEmpty ? localized("城市地图") : textValue(info["name"])
        engineBusy = state["busy"] as? Bool ?? false
        if overviewChanged, selectedObject == nil, cityDraft == nil, context != "metro" { buildInspector() }
        if layerAvailabilityChanged { table.reloadData() }
        syncLayerCheckboxes()
        if themesChanged || previousTheme != currentTheme { gallery?.close(); rebuildBand() }
        else { updateCommands() }
        presentThemeUpdateIfNeeded()
    }
    private func updateMapReadNotice(_ warnings: [String]?) {
        guard let warnings, warnings != mapReadWarnings else { return }
        mapReadWarnings = warnings
        if warnings.isEmpty {
            mapReadNotice?.window?.close()
            mapReadNotice = nil
        } else if let notice = mapReadNotice, notice.window?.isVisible == true {
            notice.string = warnings.joined(separator: "\n\n")
        } else {
            mapReadNotice = showTextWindow("文件读取提示", warnings.joined(separator: "\n\n"))
        }
    }
    func engineEvent(_ name: String, _ payload: JSON) {
        let taskID = textValue(payload["requestId"])
        if let task = toolTasks[taskID] {
            guard task.epoch == epoch else { toolTasks.removeValue(forKey: taskID); return }
            switch name {
            case "exportDone", "externalExportDone":
                toolTasks.removeValue(forKey: taskID)
                showStatus(String(format: localized("已完成：%@"), task.target))
            case "exportCancelled":
                toolTasks.removeValue(forKey: taskID)
                showStatus(localized("导出已取消"))
            case "error":
                toolTasks.removeValue(forKey: taskID)
                showError(AppFailure(payload: payload))
            default: break
            }
        }
        rmp.engineEvent(name, payload)
        if let value = payload["documentEpoch"] as? Int, name != "documentOpening", value != epoch { return }
        activeExport?.event(name, payload)
        phoneShare?.event(name, payload)
        previewOutput(name, payload)
        cityDraft?.engineEvent(name, payload)
        themeEditor?.event(name, payload)
        switch name {
        case "documentOpening":
            updateMapReadNotice([])
            mapStatistics = nil
            cityGrowth.close()
            closeApprovedEditors(pendingCityEditors ?? [])
            pendingCityEditors = []
            epoch = payload["documentEpoch"] as? Int ?? epoch
            snapshot["hasDocument"] = false
            snapshot.removeValue(forKey: "cityInfo")
            snapshot.removeValue(forKey: "stats")
            window.title = localized("城市地图")
            sceneID = ""; revision = 0
            presentedScene = nil; completePreviewScene = nil
            previewLayerWrites.removeAll(); pendingQuality = nil
            selectedBounds = nil; selectedObject = nil
            if !staticMode, let url = viewer.view.url { viewer.load(url) }
            rmp.hasProject = false; rmp.dirty = false; rmp.path = nil; rmp.state = [:]; rmp.projectID = UUID().uuidString
            metroAppliedFingerprint = nil; sidebarNavigation.requestID = UUID()
            sidebarNavigation.positions.removeAll()
            context = "map"; rmp.hide(); staticPreview.isHidden = false; viewer.view.isHidden = false
            mapPlaceholder.clearProgress()
            showMapState(.loading("正在绘制地图…"))
            staticPreview.image = nil
            phoneShare?.window.close()
            buildingList?.window.close(); staticRefreshPending = false; staticPreviewID = nil
            staticPreview.removeFromSuperview(); cityDraft = nil
            buildSidebar(); buildInspector(); rebuildBand()
        case "documentOpenFailed":
            finishCityRead()
            showMapState(.empty("尚未打开城市"))
            showError(AppFailure(payload: payload))
        case "busy":
            let wasBusy = busy
            engineBusy = payload["value"] as? Bool ?? false
            if busy != wasBusy { updateCommands() }
            drainFieldQueue()
        case "progress":
            guard cityDraft?.working != true, payload["format"] == nil else { break }
            let stage = textValue(payload["message"])
            if let percent = (payload["percent"] as? NSNumber)?.doubleValue, percent.isFinite, (0...100).contains(percent) {
                if taskID.isEmpty { mapPlaceholder.showProgress(percent, stage: stage) }
                showStatus("\(Int(percent))%  \(stage)", kind: .progress)
            } else if !stage.isEmpty { showStatus(stage, kind: .progress) }
        case "mapStatistics":
            mapStatistics = payload["stats"] as? JSON
            if snapshot["documentEpoch"] as? Int == epoch, let mapStatistics,
               !(mapStatistics as NSDictionary).isEqual(to: object(snapshot["stats"])) {
                snapshot["stats"] = mapStatistics
                if selectedObject == nil, cityDraft == nil, context != "metro" { buildInspector() }
            }
        case "meta", "themeThumbnailReady":
            if name == "meta", textValue(payload["source"]) == "open" {
                finishCityRead()
                updateMapReadNotice(payload["warnings"] as? [String] ?? object(payload["info"])["fileWarnings"] as? [String])
                run { _ = try await self.engine.request("getMapStatistics") }
            }
            run {
                try await self.refreshSnapshot()
                if name == "meta", self.staticMode, self.staticPreview.superview == nil, self.staticPreviewID == nil, !self.busy { try await self.renderStaticPreview() }
            }
        case "sceneReady":
            let incoming = payload["revision"] as? Int ?? 0
            let scene = textValue(payload["sceneId"])
            guard !staticMode, !scene.isEmpty, incoming >= revision else { return }
            if scene != sceneID || incoming != revision {
                cityGrowth.close()
                presentedScene = nil
                completePreviewScene = nil
                sceneID = scene; revision = incoming
                previewLayerWrites.removeAll()
            } else if payload["completion"] as? String == "base", completePreviewScene == previewIdentity {
                return
            }
            updateMapReadNotice(payload["warnings"] as? [String])
            viewer.send(["type":"loadScene", "manifestUrl":payload["manifestUrl"] ?? "", "sceneId":sceneID,
                         "revision":revision, "preserveArtwork":cityDraft != nil])
            #if CMM_INTEGRATION_CHECKS
            if smoke != nil, CommandLine.arguments.contains("--settings-probe") { smoke?.settingsSceneReady(payload) }
            #endif
        case "sceneError" where textValue(payload["requestId"]).isEmpty && !staticMode:
            showPreviewError(AppFailure(payload: payload))
        case "sceneDetailError" where textValue(payload["sceneId"]) == sceneID && payload["revision"] as? Int == revision:
            showStatus(textValue(payload["notice"] ?? payload["message"]))
        case "error", "sceneError", "protocolError":
            if textValue(payload["requestId"]).isEmpty {
                if case .loading = mapPlaceholder.state { showMapState(.unavailable("地图预览不可用")) }
                showError(AppFailure(payload: payload))
            }
        default: break
        }
        #if CMM_INTEGRATION_CHECKS
        smoke?.engineEvent(name, payload)
        #endif
    }
    func viewerEvent(_ frame: JSON) {
        let type = textValue(frame["type"])
        if ["growthReady", "growthPresented", "growthError"].contains(type) {
            cityGrowth.receive(type, frame)
            return
        }
        let scene = previewIdentity
        if ["sceneLoaded", "scenePresentationReady", "selectionChanged", "selectionCleared",
            "objectSelected", "objectSelectionCleared"].contains(type) {
            guard !staticMode, !scene.scene.isEmpty, textValue(frame["sceneId"]) == scene.scene,
                  frame["revision"] as? Int == scene.revision else { return }
        }
        let wasComplete = completePreviewScene == scene
        if type == "sceneLoaded" {
            if let bundle = frame["bundleId"] as? String {
                run { [self] in
                    _ = try await engine.request("previewPresented", ["bundleId": bundle, "revision": scene.revision,
                        "completion": frame["completion"] ?? "complete", "performance": frame["performance"] ?? [:]])
                }
            }
            if frame["completion"] as? String == "base" {
                if wasComplete { return }
            } else { completePreviewScene = scene }
        }
        if scene.isPresented(by: frame), presentedScene != scene || (!wasComplete && completePreviewScene == scene) {
            presentedScene = scene
            if cityDraft == nil, case .loading = mapPlaceholder.state { showMapState(.ready) }
            if completePreviewScene == scene, cityDraft == nil, context != "metro" {
                showStatus(localized("就绪"), kind: .ready)
            }
            cityDraft?.deliver()
            updateCommands()
        }
        switch type {
        case "ready": viewer.send(["type":"setLanguage","language":metadata["language"] ?? "zh-CN"]);updateViewerAppearance();sendPreviewUiState(force: true)
        case "previewQualityApplied": previewQualityApplied(frame)
        case "requestLeaveArtwork": if frame["documentEpoch"] as? Int == epoch { cityDraft?.leave() }
        case "artworkSnapshotNeeded": cityDraft?.supplySnapshot(frame)
        case "artworkPresented": cityDraft?.acknowledge(frame)
        case "artworkViewChanged": cityDraft?.observationChanged(frame)
        case "artworkFailed":
            if let draft = cityDraft, frame["artworkRevision"] as? Int == draft.revision {
                if case .loading = mapPlaceholder.state { showMapState(.unavailable("地图预览不可用")) }
                draft.previewFailed(); showError(AppFailure(message: textValue(frame["message"])))
            }
        case "sceneLoaded":
            run { [self] in
                guard scene == previewIdentity, !staticMode else { return }
                try await applySceneState(presentation: frame["completion"] as? String ?? "complete")
                #if CMM_INTEGRATION_CHECKS
                guard scene == previewIdentity, !staticMode else { return }
                smoke?.sceneLoaded(frame)
                #endif
            }
        case "selectionChanged":
            selectedBounds = frame["bounds"] as? [Double]
        case "selectionCleared":
            selectedBounds = nil
        case "objectSelected": if let draft = cityDraft { draft.pickStyle(frame); return }; selectedObject = frame; buildingList?.synchronize(frame); run { try await self.showObject(frame) }
        case "objectSelectionCleared":
            if let draft = cityDraft { draft.clearPickedStyle(); return }
            selectedObject = nil; buildingList?.synchronize([:]); buildInspector()
        case "requestLayerVisibility": requestPreviewLayer(frame)
        case "requestMapRotation": requestMapRotation(frame)
        case "sceneDiscarded" where frame["outcome"] as? String == "stale": break
        case "sceneDetailError", "renderError", "sceneDiscarded":
            if frame["sceneId"] != nil && (textValue(frame["sceneId"]) != sceneID || frame["revision"] as? Int != revision) { return }
            if type == "sceneDetailError" || frame["fatal"] as? Bool == false { showStatus(textValue(frame["message"])); return }
            let error = AppFailure(payload: frame)
            if staticMode { showError(error) }
            else { showPreviewError(error) }
        default: break
        }
    }
    func applySceneState(theme suppliedTheme: JSON? = nil, waitForPaint: Bool = false, presentation: String? = nil) async throws {
        let scene = previewIdentity, targetContext = context, version = snapshotVersion
        func current() -> Bool {
            scene == previewIdentity && targetContext == context && cityDraft == nil && !staticMode
                && !(presentation == "base" && completePreviewScene == scene)
        }
        guard current() else { return }
        let theme: JSON
        if let suppliedTheme { theme = suppliedTheme }
        else { theme = try await engine.request("getPreviewTheme", ["map":targetContext == "map"]) }
        guard current() else { return }
        if presentation != nil {
            let state = try await engine.request("getSnapshot")
            guard current(), state["documentEpoch"] as? Int == epoch else { return }
            // Match WinUI: refresh scene settings without rebuilding the window or overwriting a newer edit.
            if snapshotVersion == version { snapshot = state }
        }
        var commands: [JSON] = [["type":"applyTheme","theme":theme,"sceneId":sceneID,"revision":revision]]
        for (key,value) in viewerLayers() {
            commands.append(["type":"setLayerVisibility","layer":key,"visible":value,"sceneId":sceneID,"revision":revision])
        }
        if context != "metro" {
            commands.append(["type": "setContextMode", "mode": context,
                         "options": object(snapshot[context == "transit" ? "transitOptions" : "mapTransitOptions"])])
        }
        commands.append(["type":"setOutputRotation","rotation":object(snapshot["output"])["rotation"] ?? 0])
        if waitForPaint {
            try await viewer.applyAndPresent(commands)
            guard current() else { return }
        } else {
            for command in commands { viewer.send(command) }
        }
        sendPreviewUiState(force: true)
        if presentation != nil { sendMapLabelVisibility() }
    }
    func viewerLayers() -> JSON {
        var layers = object(snapshot["layers"])
        if layers["label"] as? Bool == false || (context == "map" && !defaultVisibility(MapSymbolCategory.icons.title)) {
            layers["poi"] = false
        }
        return layers
    }
    func updateViewerAppearance() {
        if rmp.initialized { run { try await self.rmp.setAppearance() } }
        guard viewer.ready else { return }
        let dark=root.effectiveAppearance.bestMatch(from:[.darkAqua,.aqua]) == .darkAqua
        viewer.send(["type":"setUiAppearance","appearance":dark ? "dark":"light"])
    }
    func update(_ method: String, _ params: JSON, refresh: Bool = true, previewScene: PreviewSceneIdentity? = nil) {
        guard engineReady else { return }
        transitEditDeadline = method == "setTransitSettings" ? ProcessInfo.processInfo.systemUptime + 0.3 : 0
        fieldQueue.append(FieldUpdate(method: method, params: params, refresh: refresh, epoch: epoch, previewScene: previewScene, context: context))
        drainFieldQueue()
    }
    func drainFieldQueue() {
        guard !fieldWriting, !busy, !fieldQueue.isEmpty else { return }
        fieldWriting = true; updateCommands()
        let task = Task { @MainActor [self] in
            var completedPreviewWrites: [(String, PreviewSceneIdentity)] = []
            var transitRefresh: (draft: CityDraft, reservation: Int)?
            defer {
                if let transitRefresh { transitRefresh.draft.clearUnusedTransitRefresh(transitRefresh.reservation) }
                for (layer, identity) in completedPreviewWrites where previewLayerWrites[layer] == identity { previewLayerWrites.removeValue(forKey: layer) }
                fieldWriteTask = nil
                fieldWriting = false; updateCommands(); drainFieldQueue()
            }
            let generation = epoch
            var needsPreview = false
            var labelVisibilityChanged = false
            var updatedLayer: String?
            var satelliteChanged = false
            var satelliteVisible = object(snapshot["layers"])["satellite"] as? Bool == true
            var selectedTheme = textValue(snapshot["theme"])
            var viewerLayerCommands: [JSON] = []
            var needsSnapshot = false
            var finalSnapshot: JSON?
            var warnings: [String] = []
            while let write = try await nextFieldUpdate(snapshot:finalSnapshot ?? snapshot) {
                // Release the slice's consumed entries as soon as the batch drains.
                if fieldQueue.isEmpty { fieldQueue = [] }
                if ["setLayerVisibility", "setLabelChild"].contains(write.method), let identity = write.previewScene {
                    completedPreviewWrites.append((textValue(write.params["key"]), identity))
                }
                guard write.epoch == epoch else { continue }
                if let identity = write.previewScene, identity != previewIdentity || write.context != context { continue }
                var request = write.params; request["documentEpoch"] = write.epoch
                do {
                    let key = textValue(request["key"] ?? array(request["edits"]).last?["key"])
                    let rotating = write.method == "setOutputOption" && key == "rotationDelta"
                    if rotating && !previewRotationEnabled { continue }
                    let visibility = write.method == "setLayerVisibility"
                    if transitRefresh == nil, context == "transit", write.refresh, request["draft"] as? Bool == true,
                       let draft = cityDraft {
                        transitRefresh = (draft, draft.reserveTransitRefresh())
                    }
                    if transitRefresh == nil && (visibility || ["setTransitSettings", "setTransitOption", "setTransitType", "setLabelChild"].contains(write.method)) {
                        let title = layerKeys.first { $0.value == key }?.key ?? textValue(schema(key)["label"])
                        let option = title.isEmpty ? textValue(object(transitSchema[key])["label"]) : title
                        let operation = visibility ? (request["enabled"] as? Bool == true ? "正在显示" : "正在隐藏") : "正在更新"
                        let name = option.isEmpty ? NativePresentation.identifier(key) : localized(option)
                        updatedLayer = name
                        showStatus(localized(operation) + " · " + name, kind: .progress)
                    }
                    guard let (method, result, updatedTheme) = try await dispatchDisplayWrite(write.method, request,
                            in: write.context, selectedTheme: selectedTheme, imageryVisible: satelliteVisible),
                          write.epoch == epoch else { continue }
                    if rotating, write.previewScene == previewIdentity, write.context == context, let angle = result["rotation"] as? Int {
                        finalSnapshot = nil
                        applyMapRotation(angle)
                        activeExport?.mapRotationChanged(angle)
                        continue
                    }
                    needsSnapshot = true
                    finalSnapshot = nil
                    if method == "setLayerVisibility" {
                        let layerKey = visibility ? key : "satellite"
                        if !visibility { updatedLayer = localized("卫星影像") }
                        let layers = object(result["mapLayers"])
                        for (layer, value) in layers where layerKey == "satellite" || layer == layerKey || (layerKey == "label" && layer == "poi") {
                            viewerLayerCommands.append(["type":"setLayerVisibility", "layer":layer, "visible":value, "sceneId":sceneID, "revision":revision])
                        }
                        needsPreview = needsPreview || cityDraft != nil || staticMode || ["satellite", "label", "poi"].contains(layerKey)
                        if layerKey == "satellite" {
                            satelliteChanged = true
                            satelliteVisible = layers["satellite"] as? Bool ?? satelliteVisible
                            if let updatedTheme { selectedTheme = updatedTheme }
                        }
                    } else if write.context == "map", context == "map", !staticMode, cityDraft == nil,
                              viewer.ready, !sceneID.isEmpty,
                              method == "setLabelChild" || (method == "setField" && key == "road.game_names") {
                        labelVisibilityChanged = true
                    } else {
                        needsPreview = needsPreview || write.refresh
                        if method == "setTransitSettings" {
                            finalSnapshot = result
                            for warning in array(result["contextWriteWarnings"]) {
                                warnings.append(textValue(warning["label"]) + " · " + textValue(warning["reason"]))
                            }
                        } else if method == "setTheme" || method == "applySatelliteRecommendations" {
                            finalSnapshot = result["snapshot"] as? JSON
                            let resultSnapshot = finalSnapshot ?? [:]
                            selectedTheme = resultSnapshot["theme"] as? String ?? selectedTheme
                            satelliteVisible = object(resultSnapshot["layers"])["satellite"] as? Bool ?? satelliteVisible
                            if method == "applySatelliteRecommendations" { satelliteChanged = true }
                        }
                    }
                } catch {
                    fieldQueue.removeAll()
                    previewLayerWrites.removeAll()
                    try await refreshSnapshot()
                    if generation == epoch && labelVisibilityChanged { sendMapLabelVisibility() }
                    throw error
                }
            }
            if let finalSnapshot { applySnapshot(finalSnapshot) }
            else if needsSnapshot { try await refreshSnapshot() }
            guard generation == epoch else { return }
            if !staticMode {
                if satelliteChanged {
                    for command in viewerLayerCommands { viewer.send(command) }
                } else {
                    try await viewer.applyAndPresent(viewerLayerCommands)
                }
            }
            guard generation == epoch else { return }
            if labelVisibilityChanged { sendMapLabelVisibility() }
            let waitingForScene = needsPreview ? try await refreshMapPreview(waitForPaint: updatedLayer != nil && !satelliteChanged) : false
            guard generation == epoch else { return }
            if !warnings.isEmpty { showStatus(warnings.joined(separator:"\n")) }
            else if let updatedLayer, !waitingForScene { showStatus(localized("已更新") + " · " + updatedLayer, kind: .ready) }
        }
        fieldWriteTask = task
        run { try await task.value }
    }
    func flushFieldWrites() async throws {
        transitEditDeadline = 0
        drainFieldQueue()
        while let task = fieldWriteTask { try await task.value }
        guard engineReady, fieldQueue.isEmpty else {
            throw AppFailure(message: localized("请等待当前操作完成。"))
        }
    }
    func openCity(_ url: URL) async throws {
        if fieldWriting || !fieldQueue.isEmpty { try await flushFieldWrites() }
        await themeEditor?.waitForAction()
        guard let editors = editorsPermittingReplacement() else { return }
        pendingCityEditors = editors
        var started = false
        defer { if !started { finishCityRead() } }
        guard try await rmp.permitReplacement() else { return }
        rmp.syncHost()
        updateCommands()
        showStatus(localized("正在读取城市…") + " " + url.lastPathComponent, kind: .progress)
        let result = try await engine.request("openDocument", ["path":url.path])
        guard result["started"] as? Bool == true else { throw AppFailure(message: "未能开始加载城市") }
        started = true
    }
    func finishCityRead() {
        pendingCityEditors = nil
        rmp.syncHost()
        updateCommands()
        drainFieldQueue()
    }
    func closeEditors() async -> Bool {
        await themeEditor?.waitForAction()
        guard let editors = editorsPermittingReplacement() else { return false }
        closeApprovedEditors(editors)
        return true
    }
    private func editorsPermittingReplacement() -> [EditorWindow]? {
        guard cityDraft == nil else { return nil }
        let editors = panels.compactMap { $0 as? EditorWindow }.filter { $0.isVisible }
        return editors.allSatisfy { $0.permitClose() } ? editors : nil
    }
    private func closeApprovedEditors(_ editors: [EditorWindow]) {
        for editor in editors where editor.isVisible { editor.dirty = false; editor.close() }
    }
    func cancelTask() {
        if let activeExport, activeExport.exporting { activeExport.cancel(); return }
        if rmp.cancelGeneration() { return }
        run { [self] in
            if pendingCityEditors != nil {
                let document = epoch
                let result = try await engine.request("cancelDocumentOpen")
                if document == epoch, result["cancelled"] as? Bool == true {
                    finishCityRead()
                    showMapState(.empty("尚未打开城市"))
                    showStatus(localized("任务已取消"), kind: .ready)
                }
                return
            }
            guard activeExport?.exporting != true else { return }
            let result = try await engine.request("cancel")
            showStatus(result["cancelled"] as? Bool == true ? localized("任务已取消") : textValue(result["message"]))
            if result["cancelled"] as? Bool == true {
                if case .loading = mapPlaceholder.state { showMapState(.empty("预览已取消")) }
                toolTasks.removeAll()
            }
            try await refreshSnapshot()
        }
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminating { return .terminateNow }
        if terminationPending { return .terminateCancel }
        terminationPending = true
        run { [self] in
            defer { terminationPending = false }
            guard !draftSettingsOpen, !draftWorkflowOpen else { return }
            if let draft = cityDraft, try await !draft.finish(leaving: true) { return }
            await themeEditor?.waitForAction()
            guard pendingCityEditors == nil, !rmp.busy, !rmp.placing,
                  let editors = editorsPermittingReplacement(), try await rmp.permitReplacement() else { return }
            closeApprovedEditors(editors)
            terminating = true
            viewer.dispose(); rmp.host.dispose()
            await engine.shutdown()
            sender.terminate(nil)
        }
        // Finish asynchronous saves outside the termination modal loop.
        return .terminateCancel
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool { NSApp.terminate(nil); return false }
    func defaultVisibility(_ name: String) -> Bool {
        guard let layer = layerKeys[name] else { return false }
        if let category = MapSymbolCategory(rawValue: layer) {
            let source = category.usesSymbolVisibility ? "mapSymbolVisibility" : "fields"
            return object(snapshot[source])[category.visibilityKey] as? Bool ?? false
        }
        return object(snapshot["layers"])[layer] as? Bool ?? false
    }
    func changeLayerVisibility(_ layer: String, enabled: Any, previewScene: PreviewSceneIdentity? = nil) {
        update(MapSymbolCategory(rawValue: layer) == nil ? "setLayerVisibility" : "setLabelChild",
               ["key":layer, "enabled":enabled], previewScene: previewScene)
    }
    @objc func changeCheck(_ sender: NSButton) {
        guard let key = sender.identifier?.rawValue, key.hasPrefix("layer:"), let layer = layerKeys[String(key.dropFirst(6))] else { return }
        changeLayerVisibility(layer, enabled: sender.state == .on)
    }
}
