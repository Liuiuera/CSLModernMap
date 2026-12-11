import AppKit
import WebKit

struct MapTheme: Equatable {
    let id: String
    let name: String
    let preview: String?

    init?(_ record: JSON) {
        guard let id = record["id"] as? String, !id.isEmpty,
              let name = record["name"] as? String, !name.isEmpty else { return nil }
        self.id = id; self.name = name; self.preview = record["preview"] as? String
    }

    var thumbnail: NSImage? {
        let legacy = ["modern": "apple_maps", "bright": "amap", "warm_natural": "google"]
        if let raw = preview, let url = URL(string:raw), url.isFileURL, let image = NSImage(contentsOf:url) { return image }
        let key = preview ?? id
        return resourceImage(key, folder: "Themes") ?? legacy[key].flatMap { resourceImage($0, folder: "Themes") }
    }
}

extension InterfaceController {
    var currentTheme: MapTheme? { themes.first { $0.id == textValue(snapshot["theme"]) } }

    func presentThemeUpdateIfNeeded() {
        let notice = object(snapshot["themeUpdate"])
        let identity = textValue(notice["theme"]) + ":" + textValue(notice["revision"]) + ":" + textValue(notice["sourceDigest"])
        #if CMM_INTEGRATION_CHECKS
        guard smoke == nil else { return }
        #endif
        guard engineReady, !busy, !(fieldWriting && currentTheme?.id == "satellite"), !showingSatelliteGuidance, !notice.isEmpty,
              window.attachedSheet == nil, presentedThemeUpdate != identity else { return }
        presentedThemeUpdate = identity
        let alert = NSAlert()
        alert.messageText = localized("有可用的主题更新")
        alert.informativeText = localized("请查看预设的改动，再选择是否应用到当前主题。")
        let rows = array(notice["changes"])
        let detail = NSTextField(wrappingLabelWithString: rows.compactMap { row -> String? in
            guard let label = row["label"] as? String else { return nil }
            return label + ": " + textValue(row["beforeLabel"] ?? row["before"]) + " → " + textValue(row["afterLabel"] ?? row["after"])
        }.prefix(12).joined(separator: "\n"))
        detail.preferredMaxLayoutWidth = 440
        alert.accessoryView = detail
        alert.addButton(withTitle: localized("使用新版"))
        alert.addButton(withTitle: localized("保留当前设置"))
        let generation = epoch
        alert.beginSheetModal(for: window) { [weak self] response in
            guard let self = self else { return }
            self.run { [self] in
                guard self.epoch == generation, textValue(object(self.snapshot["themeUpdate"])["theme"]) == textValue(notice["theme"]) else { return }
                _ = try await self.engine.request("acknowledgeThemeUpdate", ["documentEpoch": generation, "apply": response == .alertFirstButtonReturn, "theme": notice["theme"] ?? "", "revision": notice["revision"] ?? "", "sourceDigest": notice["sourceDigest"] ?? ""])
                try await self.refreshSnapshot()
                if self.snapshot["hasDocument"] as? Bool == true {
                    _ = try await self.engine.request("refreshPreview")
                    try await self.applySceneState()
                }
            }
        }
    }
}

extension ThemeEditor {
    func updateThemeChoices() {
        themeChoice.removeAllItems()
        let choices = array(draft["themes"])
        for builtin in [false, true] {
            let group = choices.filter { $0["builtin"] as? Bool == builtin }
            guard !group.isEmpty || (!builtin && isNew) else { continue }
            let heading = NSMenuItem(title: localized(builtin ? "预设" : "我的主题"), action: nil, keyEquivalent: "")
            heading.isEnabled = false
            themeChoice.menu?.addItem(heading)
            for choice in group {
                let item = NSMenuItem(title: textValue(choice["name"]), action: nil, keyEquivalent: "")
                item.representedObject = choice["id"]
                item.indentationLevel = 1
                themeChoice.menu?.addItem(item)
                if !isNew, textValue(choice["id"]) == textValue(draft["theme"]) { themeChoice.select(item) }
            }
            if !builtin && isNew {
                let item = NSMenuItem(title: textValue(data["name"]), action: nil, keyEquivalent: "")
                item.indentationLevel = 1
                themeChoice.menu?.addItem(item)
                themeChoice.select(item)
            }
        }
    }

    @objc func selectedThemeChanged() {
        guard let identity = themeChoice.selectedItem?.representedObject as? String else { return }
        selectSavedTheme(identity)
    }

    @discardableResult func selectSavedTheme(_ identity: String) -> Task<Bool, Never>? {
        guard editable, isNew || identity != textValue(draft["theme"]),
              array(draft["themes"]).contains(where: { textValue($0["id"]) == identity }) else { return nil }
        return runThemeAction { [self] in
            defer { updateThemeChoices() }
            let generation = owner.epoch
            let result = try await owner.engine.request("setTheme", ["theme": identity, "documentEpoch": generation])
            guard !closed, !invalidated, generation == owner.epoch else { return false }
            let state = object(result["snapshot"])
            guard textValue(state["theme"]) == identity else { throw AppFailure(message: localized("主题未能应用，请重试。")) }
            let next = try await owner.engine.request("getThemeDraft")
            guard !closed, !invalidated, generation == owner.epoch, next["documentEpoch"] as? Int == generation else { return false }
            loadStandaloneDraft(next)
            owner.applySnapshot(state)
            needsMapRefresh = true
            await refreshCommittedTheme()
            return true
        }
    }

    func libraryMenu() -> NSPopUpButton {
        let menu = NSPopUpButton(frame: .zero, pullsDown: true)
        menu.addItem(withTitle: localized("个人主题"))
        let bases = NSMenu()
        for item in array(draft["themes"]) where item["builtin"] as? Bool == true {
            bases.addItem(ActionMenuItem(textValue(item["name"])) { [weak self] in
                self?.replaceTheme("newThemeDraft", ["baseTheme": item["id"] ?? "modern"])
            })
        }
        let create = NSMenuItem(title: localized("新建个人主题"), action: nil, keyEquivalent: "")
        create.submenu = bases
        menu.menu?.addItem(create)
        menu.menu?.addItem(ActionMenuItem(localized("复制主题")) { [weak self] in
            guard let self, flushInputs() else { return }
            replaceTheme("copyThemeDraft", ["data": data, "baseTheme": draft["baseTheme"] ?? NSNull()])
        })
        menu.menu?.addItem(ActionMenuItem(localized("重命名")) { [weak self] in
            guard let self, editable else { return }
            if isEmbedded {
                if let name = promptThemeName(textValue(data["name"])) { change("name", name); rebuild() }
                return
            }
            guard flushInputs() else { return }
            runThemeAction {
                guard let name = await self.promptValidatedThemeName(textValue(self.data["name"])), self.documentCurrent else { return false }
                self.change("name", name)
                self.updateThemeChoices()
                self.rebuild()
                return true
            }
        })
        menu.menu?.addItem(ActionMenuItem(localized("导入主题…")) { [weak self] in
            guard let self, editable else { return }
            let chooser = NSOpenPanel()
            chooser.allowedFileTypes = ["yml", "yaml"]
            if isEmbedded {
                if chooser.runModal() == .OK, let url = chooser.url { replaceTheme("importThemeDraft", ["path": url.path]) }
                return
            }
            chooser.beginSheetModal(for: window) { [weak self] response in
                if response == .OK, let url = chooser.url { self?.replaceTheme("importThemeDraft", ["path": url.path]) }
            }
        })
        menu.menu?.addItem(ActionMenuItem(localized("导出主题…")) { [weak self] in self?.saveAs() })
        return menu
    }

    func promptValidatedThemeName(_ suggested: String, creating: Bool = false) async -> String? {
        let sheet = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 420, height: creating ? 174 : 140),
                            styleMask: [.titled], backing: .buffered, defer: false)
        sheet.title = localized(creating ? "新建主题" : "主题名称")
        let field = NSTextField(string: suggested)
        field.identifier = NSUserInterfaceItemIdentifier("theme.name")
        field.setAccessibilityLabel(localized("主题名称"))
        let errorText = NSTextField(wrappingLabelWithString: "")
        errorText.identifier = NSUserInterfaceItemIdentifier("theme.name.error")
        errorText.textColor = .systemRed
        let cancel = ActionButton("取消") { [weak sheet] in
            if let sheet { sheet.sheetParent?.endSheet(sheet, returnCode: .cancel) }
        }
        let confirm = ActionButton(creating ? "创建并应用" : "保存") {}
        confirm.bezelColor = .controlAccentColor
        confirm.keyEquivalent = "\r"
        cancel.keyEquivalent = "\u{1b}"
        var validatedName: String?
        confirm.perform = { [weak self, weak sheet, weak confirm] in
            guard let self, let sheet, let confirm, let parent = sheet.sheetParent else { return }
            let name = field.currentEditor()?.string ?? field.stringValue
            var params: JSON = ["name": name]
            if !isNew && !isBuiltin { params["theme"] = draft["theme"] }
            confirm.isEnabled = false
            Task {
                defer { confirm.isEnabled = true }
                do {
                    let result = try await self.owner.engine.request("validateThemeName", params)
                    guard sheet.sheetParent === parent else { return }
                    validatedName = result["name"] as? String
                    parent.endSheet(sheet, returnCode: .OK)
                } catch {
                    guard sheet.sheetParent === parent else { return }
                    errorText.stringValue = NativePresentation.errorMessage(error.localizedDescription)
                    field.selectText(nil)
                }
            }
        }
        var views: [NSView] = [label("主题名称", 12), field, errorText, row([NSView(), cancel, confirm])]
        if creating { views.insert(label("预设主题的修改将保存为新的个人主题。", 13), at: 0) }
        let layout = column(views, gap: 8)
        for view in views { view.widthAnchor.constraint(equalTo: layout.widthAnchor).isActive = true }
        if let surface = sheet.contentView { pin(layout, in: surface, inset: 16) }
        sheet.initialFirstResponder = field
        return await withCheckedContinuation { continuation in
            window.beginSheet(sheet) { response in
                sheet.orderOut(nil)
                continuation.resume(returning: response == .OK ? validatedName : nil)
            }
        }
    }

    @discardableResult func replaceTheme(_ method: String, _ params: JSON) -> Task<Bool, Never>? {
        guard editable else { return nil }
        if let session = owner.cityDraft, session.editor === self {
            replaceArtworkTheme(method, params, session: session)
            return nil
        }
        return runThemeAction { [self] in
            let next = try await owner.engine.request(method, params)
            guard documentCurrent, next["documentEpoch"] as? Int == owner.epoch else { return false }
            loadStandaloneDraft(next)
            return true
        }
    }

    func promptThemeName(_ initial: String) -> String? {
        let alert = NSAlert()
        alert.messageText = localized("主题名称")
        let field = NSTextField(string: initial)
        field.frame.size.width = 260
        alert.accessoryView = field
        alert.addButton(withTitle: localized("确定"))
        alert.addButton(withTitle: localized("取消"))
        guard alert.runModal() == .alertFirstButtonReturn else { return nil }
        let name = field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        return name.isEmpty ? nil : name
    }

    private func replaceArtworkTheme(_ method: String, _ params: JSON, session: CityDraft) {
        guard flushInputs() else { return }
        if window.dirty {
            let alert = NSAlert()
            alert.messageText = localized("替换未保存的主题修改？")
            alert.addButton(withTitle: localized("取消"))
            alert.addButton(withTitle: localized("替换"))
            guard alert.runModal() == .alertSecondButtonReturn else { return }
        }
        window.saving = true
        owner.run { [self] in
            defer { window.saving = false; refreshAvailability() }
            let next = try await owner.engine.request(method, params)
            guard documentCurrent, owner.cityDraft === session, next["documentEpoch"] as? Int == owner.epoch else { return }
            cancelPreview()
            draft = next
            undoStack.removeAll(); redoStack.removeAll()
            savedData = ""; inputDirty = false
            sections = next["sections"] as? [String] ?? []
            section.removeAllItems(); section.addItems(withTitles: sections.map(sectionTitle))
            selectedSection = sections.first ?? ""; selectedStyleDetail = nil; window.saving = false
            session.show()
            schedulePreview(immediate: true)
        }
    }

    func loadStandaloneDraft(_ next: JSON) {
        draft = next
        savedData = (try? jsonString(next["savedData"] ?? data)) ?? ""
        undoStack.removeAll()
        redoStack.removeAll()
        inputDirty = false
        inputError = false
        inputRecoveryNotice = nil
        operationStatus.stringValue = ""
        sections = next["sections"] as? [String] ?? []
        section.removeAllItems()
        section.addItems(withTitles: sections.map(sectionTitle))
        if !sections.contains(selectedSection) {
            selectedSection = sections.first ?? ""
            selectedStyleDetail = nil
        }
        if let index = sections.firstIndex(of: selectedSection) { section.selectItem(at: index) }
        updateThemeChoices()
        rebuild()
    }
}

extension InterfaceController {
    func selectFacilities() {
        let generation = epoch
        run { [self] in
            let response = try await engine.request("getFacilityCatalog")
            guard epoch == generation, context != "metro" else { return }
            let catalog = array(response["facilities"])
            var current = Set<Int>()
            let rows: [JSON] = catalog.enumerated().map { index, item in
                if item["enabled"] as? Bool == true { current.insert(index) }
                return ["id":index,"name":item["name"] ?? "", "type":item["kindLabel"] ?? "", "available":true]
            }
            let selector = RegionSelector(title:"设施筛选",items:rows,selected:current)
            selector.apply = { [weak self] selector in
                guard let self = self, generation == self.epoch else { return }
                self.run {
                    defer { selector.window.saving = false }
                    _ = try await self.engine.request("setFacilitySelection", ["documentEpoch":generation,
                        "ids":selector.selected.sorted().map { textValue(catalog[$0]["id"]) }])
                    selector.window.dirty = false; selector.window.saving = false; selector.window.close()
                    _ = try await self.engine.request("refreshPreview")
                }
            }
            selector.window.retained.append(selector); panels.append(selector.window)
            selector.window.onClose = { [weak self, weak selector] in
                guard let panel = selector?.window else { return }
                panel.retained.removeAll(); self?.panels.removeAll { $0 === panel }
            }
            selector.show()
        }
    }

    private func satelliteTextureLimit() async throws -> NSNumber? {
        guard viewer.ready, !staticMode else { return nil }
        let script = "(() => {const gl = document.querySelector('.maplibregl-canvas')?.getContext('webgl2'); return gl ? gl.getParameter(gl.MAX_TEXTURE_SIZE) : null})()"
        return try await viewer.view.evaluateJavaScript(script) as? NSNumber
    }

    private func satelliteThemeRequest(_ request: JSON, selectedTheme: String, imageryVisible: Bool) async -> (String, JSON) {
        let theme = textValue(request["theme"])
        guard theme != selectedTheme else { return ("setTheme", request) }
        if imageryVisible && theme != "satellite" {
            var exit: JSON = ["key": "satellite", "enabled": false, "exitTheme": theme]
            exit["documentEpoch"] = request["documentEpoch"]
            return ("setLayerVisibility", exit)
        }
        if theme == "satellite", !imageryVisible, await satelliteRecommendationChoice() {
            var recommendations: JSON = [:]
            recommendations["documentEpoch"] = request["documentEpoch"]
            return ("applySatelliteRecommendations", recommendations)
        }
        return ("setTheme", request)
    }

    func dispatchDisplayWrite(_ originalMethod: String, _ params: JSON, in context: String,
                              selectedTheme: String, imageryVisible: Bool) async throws -> (String, JSON, String?)? {
        let generation = epoch
        var method = originalMethod
        var request = params
        if method == "setTheme", context == "map", self.context == "map" {
            (method, request) = await satelliteThemeRequest(request, selectedTheme: selectedTheme,
                                                            imageryVisible: imageryVisible)
            guard generation == epoch, context == self.context else { return nil }
        }
        let satellite = method == "setLayerVisibility" && textValue(request["key"]) == "satellite"
        let enabling = request["enabled"] as? Bool == true
        if (satellite && enabling) || method == "applySatelliteRecommendations" {
            request["rememberSatelliteSettings"] = true
            request["maxTextureSize"] = try await satelliteTextureLimit()
        }
        var result = try await engine.request(method, request)
        guard generation == epoch else { return nil }
        guard satellite else { return (method, result, nil) }
        if enabling {
            guard !imageryVisible, await satelliteRecommendationChoice(),
                  generation == epoch, context == self.context, await closeThemeEditorForSatellite() else {
                return (method, result, nil)
            }
            var recommendations: JSON = ["documentEpoch": generation, "rememberSatelliteSettings": true]
            recommendations["maxTextureSize"] = request["maxTextureSize"]
            let applied = try await engine.request("applySatelliteRecommendations", recommendations)
            result["mapLayers"] = applied["mapLayers"]
            return (method, result, object(applied["snapshot"])["theme"] as? String)
        }
        if result["needsSatelliteExitChoice"] as? Bool == true {
            let restore = await satelliteRestoreChoice(switchingTheme: request["exitTheme"] != nil)
            guard generation == epoch, context == self.context else { return nil }
            request["restoreSatellite"] = restore
            result = try await engine.request(method, request)
            guard generation == epoch else { return nil }
        }
        let state = try await engine.request("getSnapshot")
        return (method, result, state["theme"] as? String)
    }

    func recommendSatellite() {
        let generation = epoch
        run { [self] in
            guard await satelliteRecommendationChoice(), epoch == generation, context == "map" else { return }
            guard await closeThemeEditorForSatellite() else { return }
            update("applySatelliteRecommendations", [:])
        }
    }

    private func closeThemeEditorForSatellite() async -> Bool {
        guard let editor = themeEditor else { return true }
        await editor.waitForAction()
        if editor.closed { return true }
        guard editor.window.permitClose() else { return false }
        editor.window.close()
        return true
    }

    private func satelliteRecommendationChoice() async -> Bool {
        guard context == "map", !showingSatelliteGuidance else { return false }
        showingSatelliteGuidance = true
        defer { showingSatelliteGuidance = false }
        let available = snapshot["satelliteAvailable"] as? Bool == true
        let alert = NSAlert()
        alert.messageText = localized("卫星地图显示建议")
        var lines = ["推荐搭配卫星暖色主题，突出道路、图标和文字。", "建议开启：道路、图标、文字。",
                     "按需开启：铁路、公共交通、路况，保留当前选择。", "建议关闭：建筑、地形、水域、建成区、用地类型、POI 足迹和 PO 对象。"]
        if !available { lines.append("当前地图没有卫星影像") }
        alert.informativeText = lines.map(localized).joined(separator: "\n\n")
        alert.addButton(withTitle: localized("应用推荐设置")).isEnabled = available
        alert.addButton(withTitle: localized("保持当前设置"))
        let apply = await satelliteAlertChoice(alert)
        return available && apply
    }

    private func satelliteRestoreChoice(switchingTheme: Bool) async -> Bool {
        let alert = NSAlert()
        alert.messageText = localized("关闭卫星影像？")
        alert.informativeText = localized(switchingTheme
            ? "将关闭卫星影像并切换到所选主题。要恢复开启影像时自动调整的图层吗？你手动修改过的图层会保留。"
            : "要恢复开启影像时自动调整的图层和主题吗？你手动修改过的设置会保留。")
        alert.addButton(withTitle: localized("恢复进入前的图层"))
        alert.addButton(withTitle: localized("保留当前图层"))
        return await satelliteAlertChoice(alert)
    }

    private func satelliteAlertChoice(_ alert: NSAlert) async -> Bool {
        await withCheckedContinuation { continuation in
            alert.beginSheetModal(for: window) { response in
                continuation.resume(returning: response == .alertFirstButtonReturn)
            }
            #if CMM_INTEGRATION_CHECKS
            smoke?.satelliteAlert = alert
            #endif
        }
    }
}
