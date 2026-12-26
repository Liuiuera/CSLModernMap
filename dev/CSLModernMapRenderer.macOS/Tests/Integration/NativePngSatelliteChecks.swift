import AppKit

@MainActor extension NativeSmoke {
    func startPngAndSatelliteChecks(draft: Bool) {
        owner.run { [self] in
            owner.window.makeKeyAndOrderFront(nil)
            if draft {
                try await inspectDraftPngPlacePolicy()
            } else {
                try await inspectPngPlacePolicy()
                try await inspectSatelliteRestore()
                try await inspectSatelliteKeepOnThemeSwitch()
            }
            finish(true, nil)
        }
    }

    private func awaitSettings(_ failure: String, timeout: TimeInterval = 90, until condition: () -> Bool) async throws {
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        while !condition() {
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw AppFailure(message: failure) }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    private func findControl<T: NSControl>(in view: NSView?, where matches: (T) -> Bool) -> T? {
        guard let view else { return nil }
        if let control = view as? T, matches(control) { return control }
        for child in view.subviews {
            if let match = findControl(in: child, where: matches) { return match }
        }
        return nil
    }

    private func clickSheetButton(_ title: String, parent: NSWindow) async throws {
        func matches(_ button: NSButton) -> Bool {
            button.title == localized(title) && button.isEnabled
        }
        func sheetButton() -> NSButton? {
            guard let sheet = parent.attachedSheet else { return nil }
            if let alert = satelliteAlert, alert.window === sheet { return alert.buttons.first(where: matches) }
            return findControl(in: sheet.contentView, where: matches)
        }
        try await awaitSettings("Sheet is missing " + title) { sheetButton() != nil }
        let button = sheetButton()
        if parent === owner.window { satelliteAlert = nil }
        button?.performClick(nil)
    }

    private func poiPolicy(_ side: String, _ view: String) async throws -> JSON {
        let settings = try await owner.engine.request("getPoiPolicy", ["side": side, "view": view, "documentEpoch": owner.epoch])
        return object(settings["profile"])
    }

    private func inspectPngPlacePolicy() async throws {
        let preview = try await poiPolicy("preview", "normal")
        let transit = try await poiPolicy("png", "transit")
        let initial = try await poiPolicy("png", "normal")
        let key = MapWorkflow.preferenceKey
        let previous = UserDefaults.standard.object(forKey: key)
        defer { UserDefaults.standard.set(previous, forKey: key) }
        UserDefaults.standard.set(["export": false], forKey: key)
        owner.execute("导出…")
        let export = try await togglePngInternalBuildings()
        let updated = try await poiPolicy("png", "normal")
        let updatedPreview = try await poiPolicy("preview", "normal")
        let updatedTransit = try await poiPolicy("png", "transit")
        try requireLayout(updated["png_internal_buildings"] as? Bool == !(initial["png_internal_buildings"] as? Bool ?? false),
                          "PNG policy updated independently")
        let previewUnchanged = try jsonString(preview) == jsonString(updatedPreview)
        let transitUnchanged = try jsonString(transit) == jsonString(updatedTransit)
        try requireLayout(previewUnchanged && transitUnchanged, "Other place profiles remained unchanged")
        checks.append("png-place-settings-native-sheet-isolated")
        try await inspectPngFile(export)
    }

    private func togglePngInternalBuildings() async throws -> ExportController {
        try await awaitSettings("PNG export window did not open") { self.owner.activeExport != nil }
        guard let export = owner.activeExport, let places = findControl(in: export.form, where: { (button: ActionButton) in
            button.identifier?.rawValue == "地点显示"
        }) else { throw AppFailure(message: "PNG place settings button missing") }
        places.performClick(nil)
        try await awaitSettings("PNG place settings sheet did not open") { export.window.attachedSheet != nil }
        guard let toggle = findControl(in: export.window.attachedSheet?.contentView, where: { (button: NSButton) in
            button.identifier?.rawValue == "png_internal_buildings"
        }) else { throw AppFailure(message: "PNG internal building setting missing") }
        toggle.performClick(nil)
        try await clickSheetButton("应用", parent: export.window)
        try await awaitSettings("PNG place settings did not save") { export.window.attachedSheet == nil }
        return export
    }

    private func inspectDraftPngPlacePolicy() async throws {
        try await awaitSettings("Interactive map could not start a draft") { self.owner.commandEnabled("创建地图草稿") }
        let initial = try await poiPolicy("png", "normal")
        let theme = try await owner.engine.request("getThemeDraft")
        try await owner.startCityDraft(theme: theme, options: [
            "longEdge": 512, "elementScale": 0.125,
            "region": ["source": "custom", "bounds": [-4000.0, -2000.0, 4000.0, 2000.0]]
        ])
        try await awaitSettings("Draft was not presented", timeout: 180) { (self.owner.cityDraft?.presented ?? 0) > 0 }
        owner.showExport()
        let export = try await togglePngInternalBuildings()
        let state = try await owner.engine.request("getCityArtworkState", ["documentEpoch": owner.epoch])
        let updated = object(object(state["config"])["poiProfile"])
        let inherited = initial["png_internal_buildings"] as? Bool ?? false
        let currentGlobal = try await poiPolicy("png", "normal")
        let globalUnchanged = try jsonString(initial) == jsonString(currentGlobal)
        try requireLayout(updated["png_internal_buildings"] as? Bool == !inherited && globalUnchanged,
                          "Draft PNG settings preserve the workspace PNG profile")
        checks.append("draft-png-place-settings-isolated")
        try await inspectPngFile(export)
    }

    private func inspectPngFile(_ export: ExportController) async throws {
        let target = output.appendingPathComponent("independent-places.png")
        export.target = target
        export.autoOpen = false
        export.changeSize(512)
        try await export.submit()
        try await awaitSettings("PNG file did not finish", timeout: 180) {
            !export.window.saving && FileManager.default.fileExists(atPath: target.path)
        }
        export.window.close()
        checks.append("isolated-place-settings-png-export")
    }

    private func inspectSatelliteRestore() async throws {
        try requireLayout(owner.snapshot["satelliteAvailable"] as? Bool == true, "Satellite imagery required")
        owner.update("setTheme", ["theme": "modern"])
        owner.changeLayerVisibility("terrain", enabled: true)
        owner.changeLayerVisibility("building", enabled: true)
        owner.changeLayerVisibility("water", enabled: true)
        try await awaitSettingsWrites()
        owner.changeLayerVisibility("satellite", enabled: true)
        try await clickSheetButton("应用推荐设置", parent: owner.window)
        try await awaitSettings("Satellite recommendations were not applied", timeout: 150) {
            let layers = object(self.owner.snapshot["layers"])
            return layers["satellite"] as? Bool == true && layers["building"] as? Bool == false && !self.owner.fieldWriting
        }
        owner.changeLayerVisibility("water", enabled: true)
        try await awaitSettingsWrites()
        owner.changeLayerVisibility("water", enabled: false)
        try await awaitSettingsWrites()
        owner.changeLayerVisibility("satellite", enabled: false)
        try await clickSheetButton("恢复进入前的图层", parent: owner.window)
        try await awaitSettingsWrites()
        let layers = object(owner.snapshot["layers"])
        try requireLayout(layers["satellite"] as? Bool == false && layers["terrain"] as? Bool == true
            && layers["building"] as? Bool == true && layers["water"] as? Bool == false
            && textValue(owner.snapshot["theme"]) == "modern", "Restore layers and theme while preserving the manual change")
        checks.append("satellite-exit-restores-and-keeps-manual-layer")
    }

    private func inspectSatelliteKeepOnThemeSwitch() async throws {
        owner.update("setTheme", ["theme": "satellite"])
        try await clickSheetButton("应用推荐设置", parent: owner.window)
        try await awaitSettingsWrites()
        owner.update("setTheme", ["theme": "vintage"])
        try await clickSheetButton("保留当前图层", parent: owner.window)
        try await awaitSettingsWrites()
        let layers = object(owner.snapshot["layers"])
        try requireLayout(layers["satellite"] as? Bool == false && layers["terrain"] as? Bool == false
            && layers["building"] as? Bool == false && textValue(owner.snapshot["theme"]) == "vintage",
            "Keep adjusted layers and use the selected theme")
        checks.append("satellite-theme-switch-keeps-current-layers")
    }

    private func awaitSettingsWrites() async throws {
        try await awaitSettings("Map settings did not settle", timeout: 150) {
            !self.owner.fieldWriting && self.owner.fieldQueue.isEmpty && !self.owner.busy
        }
    }
}

@MainActor extension NativeSmoke {
    func inspectExportLifecycle() async throws {
        func profile(_ context: String) async throws -> JSON {
            try await owner.engine.request("getExportProfile", ["context": context])
        }
        func wait(_ dialog: ExportController) async throws {
            try await awaitSettings("Export did not finish", timeout: 180) { !dialog.exporting }
            try requireLayout(dialog.requestID.isEmpty && dialog.indicator.isHidden, "terminal export state")
        }
        let initial = try await profile("normal")
        let transit = try await profile("transit")
        let dialog = ExportController(owner: owner, profile: initial, format: "PNG", rmp: false)
        owner.activeExport = dialog
        dialog.show()
        dialog.autoOpen = false
        try requireLayout(dialog.form.fields.contains { $0.values as? [Int] == [2048, 4096, 8192, -1] },
                          "PNG presets include custom edge")
        try requireLayout(dialog.poiView == "normal", "normal PNG place settings")
        dialog.changeSize(768)
        dialog.changeOption("rotation", 90)
        let file = output.appendingPathComponent("map.png")
        dialog.target = file
        try await dialog.submit()
        try requireLayout(dialog.exporting && dialog.canCancel && !dialog.indicator.isHidden, "running export")
        let id = dialog.requestID
        var frame: JSON = ["requestId": id, "documentEpoch": owner.epoch, "format":"PNG", "context":"normal",
                           "target": file.path, "percent": 35, "message": "test stage"]
        owner.engineEvent("progress", frame)
        try requireLayout(!dialog.indicator.isIndeterminate && dialog.indicator.doubleValue == 35, "determinate progress")
        frame["documentEpoch"] = owner.epoch - 1
        owner.engineEvent("exportCancelled", frame)
        frame["documentEpoch"] = owner.epoch
        frame["requestId"] = "other"
        owner.engineEvent("exportCancelled", frame)
        owner.showStatus(localized("就绪"), kind: .ready)
        try requireLayout(dialog.requestID == id && owner.status.stringValue == dialog.taskTitle,
                          "foreign events and late preview status cannot complete the export")
        try await wait(dialog)
        let bitmap = try NSBitmapImageRep(data: Data(contentsOf: file))
        try requireLayout(max(bitmap?.pixelsWide ?? 0, bitmap?.pixelsHigh ?? 0) == 768, "actual PNG long edge")
        let saved = object(try await profile("normal")["output"])
        let other = object(try await profile("transit")["output"])
        try requireLayout(saved["size"] as? Int == 768 && saved["rotation"] as? Int == 90 &&
                          saved["elementScale"] as? Double == 768.0 / 4096 &&
                          other["size"] as? Int == object(transit["output"])["size"] as? Int, "size, scale and rotation")
        checks.append("png-custom-size-scale-rotation-and-event-isolation")

        dialog.changeFormat("HTML")
        try requireLayout(dialog.poiView == nil && dialog.target == nil, "HTML hides PNG settings and clears target")
        dialog.changeOption("htmlQuality", "fine")
        let html = output.appendingPathComponent("map.html")
        dialog.target = html
        try await dialog.submit()
        try await wait(dialog)
        let quality = object(try await profile("normal")["output"])["htmlQuality"] as? String
        try requireLayout(quality == "fine" && FileManager.default.fileExists(atPath: html.path), "HTML file and quality")
        await dialog.resetOutputProfile()
        let restored = object(try await profile("normal")["output"])
        try requireLayout(restored["htmlQuality"] as? String == "standard" && restored["rotation"] as? Int == 0 &&
                          restored["size"] as? Int == 768 && restored["elementScale"] as? Double == 768.0 / 4096,
                          "reset only visible HTML fields")
        checks.append("html-quality-format-switch-and-scoped-reset")

        dialog.changeFormat("PNG")
        dialog.target = output.appendingPathComponent("cancel.png")
        dialog.changeSize(2048)
        try await dialog.submit()
        owner.cancelTask()
        try requireLayout(dialog.exporting && !dialog.canCancel && !dialog.requestID.isEmpty, "cancel waits for terminal event")
        try await wait(dialog)
        try requireLayout(dialog.progress.stringValue == localized("导出已取消") ||
                          FileManager.default.fileExists(atPath: dialog.target!.path), "cancel or concurrent completion")
        checks.append("targeted-cancel-and-terminal-race")

        dialog.changeSize(512)
        dialog.target = output.appendingPathComponent("map.png/invalid.png")
        do { try await dialog.submit() } catch { /* Synchronous rejection and worker failure both reach the dialog. */ }
        try await wait(dialog)
        try requireLayout(dialog.details?.isEmpty == false && !dialog.progress.stringValue.isEmpty, "inspectable failure")
        dialog.target = output.appendingPathComponent("retry.png")
        try await dialog.submit()
        try await wait(dialog)
        try requireLayout(FileManager.default.fileExists(atPath: dialog.target!.path), "retry writes a PNG")
        checks.append("export-error-details-and-retry")
        dialog.changeSize(8192)
        await dialog.resetOutputProfile()
        let reset = object(try await profile("normal")["output"])
        try requireLayout(reset["size"] as? Int == 4096 && dialog.output["elementScale"] as? Double == 1,
                          "PNG reset follows pending writes")
        checks.append("png-reset-after-pending-size-write")

        let preview = try await poiPolicy("preview", "normal")
        let normalPlaces = try await poiPolicy("png", "normal")
        let transitPlaces = try await poiPolicy("png", "transit")
        _ = try await togglePngInternalBuildings()
        let normalChanged = try await poiPolicy("png", "normal")
        let transitUnchanged = try await poiPolicy("png", "transit")
        try requireLayout(normalChanged["png_internal_buildings"] as? Bool != normalPlaces["png_internal_buildings"] as? Bool &&
                          (transitPlaces as NSDictionary).isEqual(to: transitUnchanged), "normal PNG leaves transit places unchanged")
        dialog.window.close()

        let bus = ExportController(owner: owner, profile: transit, format: "PNG", rmp: false)
        owner.activeExport = bus
        bus.show()
        try requireLayout(bus.poiView == "transit", "transit PNG place settings")
        _ = try await togglePngInternalBuildings()
        let transitChanged = try await poiPolicy("png", "transit")
        let normalUnchanged = try await poiPolicy("png", "normal")
        let previewUnchanged = try await poiPolicy("preview", "normal")
        try requireLayout(transitChanged["png_internal_buildings"] as? Bool != transitPlaces["png_internal_buildings"] as? Bool &&
                          (normalChanged as NSDictionary).isEqual(to: normalUnchanged) &&
                          (preview as NSDictionary).isEqual(to: previewUnchanged), "transit leaves map and preview places unchanged")
        bus.window.close()
        checks.append("map-transit-and-preview-place-isolation")
    }
}
