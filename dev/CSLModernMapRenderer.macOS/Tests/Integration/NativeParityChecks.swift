import AppKit

@MainActor private final class PreviewSettingsProbe: NSObject {
    var visited = false
    private func tabs(_ view: NSView) -> NSTabView? {
        if let tabs = view as? NSTabView { return tabs }
        for child in view.subviews { if let match = tabs(child) { return match } }
        return nil
    }
    @objc func inspect(_ timer: Timer) {
        guard let view = NSApp.modalWindow?.contentView else { return }
        timer.invalidate()
        if let tab = tabs(view), tab.numberOfTabViewItems == 2 {
            tab.selectTabViewItem(at:1)
            view.layoutSubtreeIfNeeded()
            visited = tab.contentRect.height > 250 && tab.contentRect.width > 480
        }
        NSApp.stopModal(withCode:.alertSecondButtonReturn)
    }
}

@MainActor extension NativeSmoke {
    func inspectMacParity() async throws {
        owner.execute("城市概览与建筑列表")
        try await awaitSettings("Building catalog failed to load", timeout:15) { self.owner.buildingList?.rows.isEmpty == false }
        guard let list = owner.buildingList else { throw AppFailure(message:"Building list closed") }
        for order in 0..<6 {
            list.sort.selectItem(at:order); list.sortChanged()
            let key = ["name","categoryName","id"][order / 2]
            let sorted = zip(list.visible,list.visible.dropFirst()).allSatisfy { lhs,rhs in
                let result = textValue(lhs[key]).localizedStandardCompare(textValue(rhs[key]))
                return result != (order % 2 == 0 ? .orderedDescending : .orderedAscending)
            }
            try requireLayout(sorted, "Building sort \(order)")
        }
        list.table.selectRowIndexes(IndexSet(integer:0), byExtendingSelection:false)
        try await awaitSettings("Missing building details", timeout:15) { list.details.sections.contains { $0.key == "building.technical" } }
        list.search.stringValue = UUID().uuidString
        list.filter()
        try requireLayout(!list.outside.isHidden && list.visible.isEmpty, "Filtered building notice")
        list.clearFilters()
        try requireLayout(list.outside.isHidden && list.table.selectedRow == 0, "Restore building after filter")
        if let group = list.rows.first(where: { ($0["memberIds"] as? [Int] ?? []).count > 1 }),
           let member = (group["memberIds"] as? [Int])?.first(where: { $0 != group["id"] as? Int }) {
            list.synchronize(["properties":["buildingId":member]])
            try await awaitSettings("Missing building members", timeout:15) { list.details.sections.contains { $0.key == "building.members" } }
            try requireLayout(list.visible[list.table.selectedRow]["id"] as? Int == group["id"] as? Int, "Resolve child to root")
        }
        list.synchronize([:])
        try requireLayout(list.table.selectedRow == -1 && list.details.sections.isEmpty, "Clear map selection")
        list.window.close()
        checks.append("building-sort-details-and-filter")

        let probe = PreviewSettingsProbe()
        let timer = Timer(timeInterval:0.1, target:probe, selector:#selector(PreviewSettingsProbe.inspect(_:)), userInfo:nil, repeats:true)
        RunLoop.main.add(timer,forMode:.modalPanel)
        defer { timer.invalidate() }
        try await owner.previewSettings()
        try requireLayout(probe.visited, "Quality and POI tabs are accessible")
        let png = try await poiPolicy("png","normal")
        let transit = try await poiPolicy("preview","transit")
        let current = try await poiPolicy("preview","normal")
        let editor = PoiPolicyForm(profile:current, defaults:current, scope:.preview)
        _ = try setting(editor.form,"children_min_zoom")
        try requireLayout(!editor.form.fields.contains { $0.view.identifier?.rawValue == "png_internal_buildings" }, "PNG field in preview")
        let overlap = try setting(editor.form,"overlap_avoidance")
        (overlap.view as? NSButton)?.performClick(nil)
        let changes = try editor.changes()
        try requireLayout(changes.count == 1 && changes["overlap_avoidance"] is Bool, "Preview policy patch")
        owner.update("setPoiPolicy",["side":"preview","view":"normal","changes":changes])
        try await owner.flushFieldWrites()
        let updated = try await poiPolicy("preview","normal")
        let samePNG = try await poiPolicy("png","normal")
        let sameTransit = try await poiPolicy("preview","transit")
        try requireLayout(updated["overlap_avoidance"] as? Bool == changes["overlap_avoidance"] as? Bool &&
            (png as NSDictionary).isEqual(to:samePNG) && (transit as NSDictionary).isEqual(to:sameTransit), "Preview policy isolation")
        checks.append("preview-policy-scope-and-fields")
        if owner.snapshot["outsideTerrainAvailable"] as? Bool == true {
            let original = owner.snapshot["previewOutsideTerrain"] as? Bool == true
            for value in [!original, original] {
                owner.update("setPreviewOutsideTerrain", ["enabled":value])
                try await owner.flushFieldWrites()
                try requireLayout(owner.snapshot["previewOutsideTerrain"] as? Bool == value, "Preview terrain flag")
            }
            checks.append("outside-terrain-toggle")
        }

        try await settleSettingsWrites()
        owner.context = "transit"
        owner.rebuildBand()
        try await owner.loadTransitSettings()
        let options = owner.currentTransitOptions(false)
        let types = (options["types"] as? [String]) ?? []
        guard let first = types.first, let second = types.dropFirst().first else {
            throw AppFailure(message:"Missing transit types")
        }
        let icons = options["facilities_enabled"] as? Bool == true
        for key in [first,second] {
            owner.update("setTransitSettings",["key":key,"enabled":false,"draft":false])
        }
        for value in [icons,!icons] {
            owner.update("setTransitSettings",["key":"facilities_enabled","value":value,"draft":false])
        }
        owner.update("setTransitSettings",["key":"line_width","value":"invalid","draft":false])
        try await settleSettingsWrites()
        let saved = owner.currentTransitOptions(false)
        try requireLayout(saved["facilities_enabled"] as? Bool == !icons &&
            textValue(saved["line_width"]) == textValue(options["line_width"]) &&
            Set(saved["types"] as? [String] ?? []) == Set(types.dropFirst(2)), "Batch retains valid transit fields")
        let snapshot = try await owner.engine.request("getSnapshot")
        try requireLayout((saved as NSDictionary).isEqual(to:object(snapshot["transitOptions"])), "Transit state readback")
        checks.append("transit-batch-and-warning-recovery")
        owner.context = "map"
        owner.rebuildBand()
        try await settleSettingsWrites()
        owner.showPhoneShare(networks: [])
        guard let offline = owner.phoneShare else { throw AppFailure(message:"Missing offline phone window") }
        try await awaitSettings("Phone window did not offer offline save") { offline.save.isEnabled }
        let offlineFile = output.appendingPathComponent("phone-offline.html")
        offline.saveHTML(to: offlineFile)
        try await awaitSettings("Offline phone export did not complete", timeout:120) { offline.saved != nil || offline.save.isEnabled }
        try requireLayout(offline.saved == offlineFile, "Phone HTML saved offline " + offline.status.stringValue)
        try requireLayout(try String(contentsOf: offlineFile, encoding: .utf8).contains("data-cmm-chunk=\"tile:0\""),
                          "Offline phone save contains MVT")
        offline.window.close()
        try await awaitSettings("Offline phone window did not close") { self.owner.phoneShare == nil }
        checks.append("phone-html-saves-without-a-network")
        let address = ProcessInfo.processInfo.environment["CSLMM_TEST_PHONE_ADDRESS"] ?? "127.0.0.1"
        owner.showPhoneShare(networks:[PhoneNetwork(address:address,prefix:address == "127.0.0.1" ? 8 : 24,name:"test")])
        guard let share = owner.phoneShare else { throw AppFailure(message:"Missing phone window") }
        try await awaitSettings("Phone map generation timed out",timeout:120) { !share.code.stringValue.isEmpty || share.send.isEnabled }
        try requireLayout(share.qr.image != nil && share.code.stringValue.count == 6,
                          "Phone handshake " + share.status.stringValue)
        let client = URLSession(configuration: .ephemeral)
        defer { client.invalidateAndCancel() }
        let endpoint = URL(string: "http://\(address):6868")!
        let (info, _) = try await client.data(from: endpoint.appendingPathComponent("info"))
        let mapInfo = object(try JSONSerialization.jsonObject(with: info))
        try requireLayout(mapInfo["androidVersion"] as? String == "1.0" && mapInfo["iosVersion"] as? String == "1.0",
                          "Phone release metadata")
        let (payload, response) = try await client.data(from: endpoint.appendingPathComponent("map"))
        let html = String(decoding: payload, as: UTF8.self)
        try requireLayout((response as? HTTPURLResponse)?.statusCode == 200 &&
                          html.contains("data-cmm-chunk=\"tile:0\"") && html.contains("\"htmlQuality\":\"smooth\""),
                          "Phone download is a standalone smooth MVT map")
        try payload.write(to: output.appendingPathComponent("phone-map.html"))
        checks.append("phone-html-http-download-and-mvt")
        share.window.close()
        try await awaitSettings("Phone window did not close") { self.owner.phoneShare == nil }
        let stopped = try await owner.engine.request("phoneShareStatus")
        try requireLayout(stopped["state"] as? String == "cancelled", "Phone share stops on close")
        checks.append("phone-share-stops-on-close")
        try await settleSettingsWrites()
        owner.showThemeEditor()
        try await awaitSettings("Theme editor did not open") { self.owner.themeEditor != nil }
        guard let theme = owner.themeEditor else { throw AppFailure(message:"Missing editor") }
        try requireLayout(!theme.canDeleteTheme, "Built-ins cannot be deleted")
        guard let new = theme.replaceTheme("newThemeDraft",["baseTheme":"dark"]), await new.value else {
            throw AppFailure(message:"New theme failed")
        }
        try requireLayout(!theme.canDeleteTheme, "Unsaved themes cannot be deleted")
        guard let save = theme.applyCurrentTheme(), await save.value else {
            throw AppFailure(message:"Save personal theme failed " + theme.operationStatus.stringValue)
        }
        let personal = textValue(theme.draft["theme"])
        try requireLayout(theme.canDeleteTheme && !theme.deleteItem.isHidden, "Personal theme deletion unavailable")
        try requireLayout(theme.deleteSavedTheme(personal, revision:"stale") == nil, "Stale delete accepted")
        theme.confirmDeleteTheme()
        try await clickSheetButton("取消",parent:theme.window)
        try await awaitSettings("Cancel delete failed") { theme.window.attachedSheet == nil }
        try requireLayout(owner.currentTheme?.id == personal, "Cancel changed active theme")
        theme.confirmDeleteTheme()
        try await clickSheetButton("删除主题",parent:theme.window)
        try await awaitSettings("Delete did not restore base",timeout:20) { self.owner.currentTheme?.id == "dark" && !theme.window.saving }
        try requireLayout(!theme.canDeleteTheme && !owner.themes.contains { $0.id == personal }, "Deleted theme still present")
        theme.window.close()
        try await Task.sleep(nanoseconds:300_000_000)
        checks.append("personal-theme-confirm-cancel-delete-fallback")
    }
}
