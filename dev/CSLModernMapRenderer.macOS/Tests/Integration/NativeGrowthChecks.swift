import AppKit
import WebKit

@MainActor extension NativeSmoke {
    func startGrowthChecks(unavailable: Bool) {
        owner.run { [self] in
            try await inspectGrowth(unavailable: unavailable)
            finish(true, nil)
        }
    }

    private func waitForGrowth(_ description: String, timeout: TimeInterval = 60, until predicate: () -> Bool) async throws {
        let deadline = ProcessInfo.processInfo.systemUptime + timeout
        while !predicate() {
            guard ProcessInfo.processInfo.systemUptime < deadline else { throw AppFailure(message: description) }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
    }

    private func inspectGrowth(unavailable: Bool) async throws {
        owner.window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        let growth = owner.cityGrowth
        try await waitForGrowth("Map is unavailable for growth") { growth.canOpen }
        guard let command = owner.commandButtons.first(where: { $0.identifier?.rawValue == "城市生长" }) else {
            throw AppFailure(message: "Home is missing the City Growth command")
        }
        command.performClick(nil)
        if unavailable {
            try await waitForGrowth("Missing growth data left the timeline open") { !growth.isActive }
            try requireLayout(owner.status.stringValue == localized("这张地图缺少建造顺序。请用新版 Mod 重新导出城市。"), "Missing growth data notice")
            checks.append("growth-unavailable-legacy-stays-in-map")
            return
        }
        growth.close()
        try await waitForGrowth("Cannot reopen after cancelling preparation") { growth.canOpen }
        command.performClick(nil)
        try await waitForGrowth("WebKit did not prepare the growth timeline") { growth.canExport }
        checks.append("growth-cancel-and-retry")
        try await inspectGrowthTimeline(growth)
        try await inspectGrowthExports(growth)
        growth.close()
        try await waitForNavigation("document.querySelector('input[name=explore]')?.closest('fieldset').hidden === false", "Returning to present did not re-enable 3D")
        try requireLayout(growth.view.isHidden && !growth.isActive, "Timeline closes")
        checks.append("growth-close-restores-present")
    }

    private func inspectGrowthTimeline(_ growth: CityGrowthController) async throws {
        growth.slider.integerValue = 0
        growth.sliderChanged()
        growth.slider.integerValue = 34
        growth.sliderChanged()
        try await waitForGrowth("WebKit did not acknowledge the final slider position") {
            growth.canExport && growth.presentedStage == 34
        }
        let historical = try await owner.viewer.view.evaluateJavaScript("document.querySelector('input[name=explore]')?.closest('fieldset').hidden") as? Bool
        try requireLayout(historical == true, "3D unavailable at a historical stage")
        checks.append("growth-webkit-serial-seek-34")
        try await capture("growth-timeline")

        growth.togglePlayback()
        try await waitForGrowth("WebKit did not present the final playback stage") {
            growth.canExport && growth.presentedStage == 100
        }
        checks.append("growth-playback-to-present")
    }

    private func inspectGrowthExports(_ growth: CityGrowthController) async throws {
        growth.slider.integerValue = 34
        growth.sliderChanged()
        try await waitForGrowth("Historical stage not ready to export") { growth.canExport && growth.presentedStage == 34 }
        growth.export()
        try await waitForGrowth("Growth export window did not open") { owner.activeExport != nil }
        guard let export = owner.activeExport else { throw AppFailure(message: "Growth export window missing") }
        try requireLayout(export.profile["formats"] as? [String] == ["PNG", "GIF"], "Growth export formats")
        export.autoOpen = false

        try await inspectGrowthExport(export, format: "PNG")
        export.changeFormat("GIF")
        try requireLayout(export.poiView == "normal" && export.output["size"] as? Int == 1024,
                          "growth GIF uses map places and engine default size")
        export.changeSize(2048)
        export.changeFormat("PNG")
        try requireLayout(export.output["size"] as? Int == 512, "growth PNG size preserved across GIF switch")
        try await inspectGrowthExport(export, format: "GIF")
        let current = try await owner.engine.request("getExportProfile", ["context": "normal"])
        let before = object(export.profile["output"]), after = object(current["output"])
        try requireLayout(before["size"] as? Int == after["size"] as? Int &&
                          before["elementScale"] as? Double == after["elementScale"] as? Double,
                          "growth export leaves normal size and scale unchanged")
        checks.append("growth-format-switch-and-profile-isolation")
        export.window.close()
    }

    private func inspectGrowthExport(_ export: ExportController, format: String) async throws {
        export.changeFormat(format)
        let target = output.appendingPathComponent("growth." + format.lowercased())
        export.target = target
        export.changeSize(512)
        try await export.submit()
        try await waitForGrowth("Growth " + format + " export did not complete", timeout: 180) {
            !export.window.saving && FileManager.default.fileExists(atPath: target.path)
        }
        checks.append("growth-native-" + format.lowercased() + "-export")
    }
}
