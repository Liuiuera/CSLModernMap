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
