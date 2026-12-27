import AppKit

@MainActor extension NativeSmoke {
    func inspectThemes() async throws {
        let expected = ["modern", "modern_dark", "urban_white", "urban_white_dark",
                        "bright", "bright_dark", "warm_natural", "warm_natural_dark",
                        "satellite", "dark", "vintage", "vintage_dark"]
        let builtins = array(owner.snapshot["themes"]).filter { $0["builtin"] as? Bool == true }
        try requireLayout(builtins.map { textValue($0["id"]) } == expected, "canonical themes and dark variants")
        try requireLayout(expected.allSatisfy { id in owner.themes.contains { $0.id == id && $0.thumbnail != nil } }, "built-in theme thumbnails")
        let lightNames = owner.themes.filter { $0.group == "light" }.map { $0.galleryName }
        let darkNames = owner.themes.filter { $0.group == "dark" }.map { $0.galleryName }
        try requireLayout(lightNames.count == 6 && darkNames.count == 6 &&
                          Set(lightNames).intersection(darkNames).count == 5, "paired light and dark gallery groups")
        owner.window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        try await settleLayout()
        try openThemeGallery()
        guard let popover = owner.gallery, let gallery = popover.contentViewController?.view else {
            throw AppFailure(message: "Theme gallery did not open")
        }
        try await settleLayout()
        try requireLayout(popover.isShown && gallery.window != nil, "theme gallery appears on screen")
        gallery.layoutSubtreeIfNeeded()
        try requireLayout(popover.contentSize.height > 200 && popover.contentSize.height <= 406, "theme gallery scroll area")
        if let number = gallery.window?.windowNumber,
           let image = CGWindowListCreateImage(.null, .optionIncludingWindow, CGWindowID(number), [.boundsIgnoreFraming, .bestResolution]) {
            try NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])?.write(to: output.appendingPathComponent("themes-gallery.png"))
        }
        owner.gallery?.close()
        checks.append("native-themes-and-gallery")

        let original = textValue(owner.snapshot["theme"])
        for identity in expected {
            _ = try await owner.engine.request("setTheme", ["theme": identity, "documentEpoch": owner.epoch])
            try await owner.refreshSnapshot(); try await settleSettingsWrites()
            try requireLayout(owner.currentTheme?.id == identity, "theme selection " + identity)
        }
        checks.append("theme-selection-roundtrip")
        _ = try await owner.engine.request("setTheme", ["theme": "modern", "documentEpoch": owner.epoch])
        try await owner.refreshSnapshot(); try await settleSettingsWrites()
        let defaults = UserDefaults.standard
        let previous = defaults.object(forKey: MapWorkflow.preferenceKey)
        defer { defaults.set(previous, forKey: MapWorkflow.preferenceKey) }
        defaults.set(["export": true], forKey: MapWorkflow.preferenceKey)
        MapWorkflow.theme.remember(useDraft: false)
        var checkedDraft = false
        func unavailable() -> Bool { checkedDraft = true; return false }
        try requireLayout(MapWorkflow.theme.savedChoice(canUseDraft: unavailable()) == false && !checkedDraft,
                          "direct workflow skips draft availability")
        try requireLayout(InterfaceController.displayVersion == Bundle.main.infoDictionary?["CSLModernMapVersion"] as? String,
                          "About uses the macOS version")
        try requireLayout(MapWorkflow.export.savedChoice(canUseDraft: false) == nil, "unavailable draft asks for a choice")
        try requireLayout(MapWorkflow.export.savedChoice(canUseDraft: true) == true, "temporary unavailability retains draft choice")
        owner.execute("编辑主题")
        for _ in 0..<200 where owner.themeEditor == nil { try await Task.sleep(nanoseconds: 50_000_000) }
        guard let editor = owner.themeEditor else { throw AppFailure(message: "Remembered theme workflow did not open") }
        let draft = editor.draft
        owner.execute("重置主题编辑和导出方式")
        try requireLayout(MapWorkflow.allCases.allSatisfy { $0.savedChoice(canUseDraft: true) == nil }, "reset clears both choices")
        checks.append("native-remembered-theme-and-reset")
        try requireLayout(editor.entries().contains("name") && editor.entries().contains("description"), "theme name and description are editable")
        func engineColor(_ draft: JSON, dataKey: String = "data") -> String {
            textValue(pathValue(object(draft[dataKey]), ["water", "color"]))
        }
        func selectTheme(_ identity: String) async throws {
            guard let item = editor.themeChoice.itemArray.first(where: { $0.representedObject as? String == identity }) else {
                throw AppFailure(message: "Theme selector does not offer " + identity)
            }
            editor.themeChoice.select(item)
            editor.themeChoice.sendAction(editor.themeChoice.action, to: editor.themeChoice.target)
            try requireLayout(editor.currentAction != nil, "theme selector starts a switch")
            try await waitForThemeCommit(editor)
            try requireLayout(owner.currentTheme?.id == identity && editor.documentCurrent, "theme selector switches the live map and editor")
        }

        let fonts = array(draft["fonts"])
        guard let family = fonts.first?["value"] as? String else { throw AppFailure(message: "Engine font catalog empty") }
        let fontField = FieldControl("字体", schema: withFontChoices(["kind": "font"], from: draft),
                                     value: "missing-font", change: { _ in })
        guard let menu = fontField.popup?.menu else { throw AppFailure(message: "Missing theme font menu") }
        fontField.menuNeedsUpdate(menu)
        try requireLayout(menu.items.count == fonts.count && fontField.popup?.indexOfSelectedItem == 0 &&
                          fontField.values.first as? String == family && menu.items.contains { $0.attributedTitle != nil },
                          "font preview preserves engine order, family and fallback")
        let undoCount = editor.undoStack.count
        let initialColor = engineColor(draft)
        editor.change("water.color", initialColor)
        try requireLayout(editor.flushInputs() && editor.undoStack.count == undoCount && !editor.hasChanges,
                          "unchanged fields create no undo history")
        checks.append("theme-font-catalog-and-unchanged-fields")
        let initialPersonalCount = array(draft["themes"]).filter { $0["builtin"] as? Bool == false }.count
        editor.change("water.color", "#13579B")
        editor.undoButton.performClick(nil)
        try requireLayout(engineColor(editor.draft) == initialColor && editor.redoButton.isEnabled && !editor.window.dirty, "standalone undo restores the local draft")
        editor.redoButton.performClick(nil)
        try requireLayout(engineColor(editor.draft) == "#13579B", "standalone redo restores the local edit")
        try selectThemeSection(editor, "water")
        let number = try setting(editor.form, "water.border_width")
        let oldNumber = textValue(pathValue(editor.data, ["water", "border_width"]))
        try editThemeText(number, "invalid number", in: editor.window)
        try await Task.sleep(nanoseconds: 450_000_000)
        try requireLayout(editor.inputDirty && (number.view as? NSTextField)?.currentEditor()?.string == "invalid number",
                          "automatic previews leave focused text untouched")
        let beforeApply = try await owner.engine.request("getThemeDraft")
        try requireLayout(engineColor(beforeApply) == initialColor, "unapplied local edits leave the map unchanged")
        editor.applyButton.performClick(nil)
        let cancelledSheet = try await themeNameSheet(editor)
        try requireLayout((number.view as? NSTextField)?.stringValue == oldNumber && editor.inputRecoveryNotice != nil,
                          "Apply restores invalid focused numbers and reports recovery")
        let suggestedField: NSTextField = try themeSheetControl(cancelledSheet, "theme.name")
        try requireLayout(suggestedField.stringValue == textValue(draft["suggestedName"]), "built-in Apply suggests a personal name")
        let cancelName: NSButton = try themeSheetControl(cancelledSheet, "取消")
        cancelName.performClick(nil)
        await editor.waitForAction()
        let cancelled = try await owner.engine.request("getThemeDraft")
        try requireLayout(editor.documentCurrent && editor.window.dirty && owner.currentTheme?.id == "modern"
                          && engineColor(editor.draft) == "#13579B" && engineColor(cancelled) == initialColor
                          && array(cancelled["themes"]).filter { $0["builtin"] as? Bool == false }.count == initialPersonalCount,
                          "canceling built-in naming preserves local edits and leaves map and library unchanged")
        checks.append("native-theme-local-history-and-cancelled-name")

        let hex = try setting(editor.form, "water.color.hex")
        try editThemeText(hex, "#invalid", in: editor.window)
        editor.applyButton.performClick(nil)
        let sheet = try await themeNameSheet(editor)
        try requireLayout((hex.view as? NSTextField)?.stringValue == "#13579B", "Apply recovers invalid focused hex color")
        let name: NSTextField = try themeSheetControl(sheet, "theme.name")
        let nameError: NSTextField = try themeSheetControl(sheet, "theme.name.error")
        let create: NSButton = try themeSheetControl(sheet, "创建并应用")
        try editThemeText(name, " ", in: sheet)
        create.performClick(nil)
        for _ in 0..<150 where nameError.stringValue.isEmpty { try await Task.sleep(nanoseconds: 20_000_000) }
        try requireLayout(editor.window.attachedSheet === sheet && !nameError.stringValue.isEmpty,
                          "invalid name keeps the naming sheet open")
        let personalName = "原生个人主题验收"
        try editThemeText(name, personalName, in: sheet)
        create.performClick(nil)
        try await waitForThemeCommit(editor)
        let personal = textValue(owner.snapshot["theme"])
        try requireLayout(personal.hasPrefix("user_") && editor.documentCurrent && !editor.invalidated,
                          "confirming a built-in name creates an active personal theme in the same editor")
        try requireLayout(owner.currentTheme?.name == personalName && owner.currentTheme?.thumbnail != nil, "personal name and thumbnail roundtrip")
        try requireLayout(!editor.window.dirty && !editor.undoButton.isEnabled && !editor.redoButton.isEnabled
                          && editor.inputRecoveryNotice != nil, "Apply clears local history and preserves the input recovery notice")
        let applied = try await owner.engine.request("getThemeDraft")
        try requireLayout(engineColor(applied, dataKey: "savedData") == "#13579B", "built-in Apply persists the personal color")
        checks.append("native-theme-create-and-apply")

        editor.applyButton.performClick(nil)
        try requireLayout(editor.currentAction != nil && editor.window.attachedSheet == nil, "Apply on an unchanged personal theme skips naming")
        try await waitForThemeCommit(editor)
        try requireLayout(owner.currentTheme?.id == personal && !editor.window.dirty, "unchanged personal Apply succeeds")
        try selectThemeSection(editor, "buildings")
        let opaqueHex = try setting(editor.form, "buildings.category_colors.residential.color.hex")
        if let input = opaqueHex.view as? NSTextField {
            let originalValue = input.stringValue
            input.stringValue = "#2468AC80"
            try requireLayout((try? opaqueHex.pendingInputValue()) == nil, "building category colors reject alpha")
            input.stringValue = originalValue
        }
        try selectThemeSection(editor, "water")
        let updatedColor = "#2468AC80"
        try editThemeText(try setting(editor.form, "water.color.hex"), updatedColor.lowercased(), in: editor.window)
        editor.applyButton.performClick(nil)
        try await waitForThemeCommit(editor)
        let updated = try await owner.engine.request("getThemeDraft")
        try requireLayout(owner.currentTheme?.id == personal && engineColor(updated, dataKey: "savedData") == updatedColor,
                          "personal Apply accepts focused RGBA and persists under the same identity")
        editor.change("water.color", "#334455")
        try await selectTheme("dark")
        try requireLayout(!editor.window.dirty && !editor.undoButton.isEnabled, "theme selector discards local edits and history")
        try await selectTheme(personal)
        try requireLayout(engineColor(editor.draft) == updatedColor, "reselecting personal theme restores the applied edits")
        checks.append("native-theme-personal-apply-and-selection")
        try await capture("theme-personal-saved")
        if let image = CGWindowListCreateImage(.null, .optionIncludingWindow, CGWindowID(editor.window.windowNumber), [.boundsIgnoreFraming, .bestResolution]) {
            try NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])?.write(to: output.appendingPathComponent("theme-editor-saved.png"))
        }
        editor.change("water.color", "#778899")
        guard let newDraft = editor.replaceTheme("newThemeDraft", ["baseTheme": "dark"]) else {
            throw AppFailure(message: "New draft did not start")
        }
        let createdDraft = await newDraft.value
        try requireLayout(createdDraft && editor.isNew && editor.window.dirty && owner.currentTheme?.id == personal,
                          "new themes stay local without applying or prompting to replace edits")
        editor.cancelButton.performClick(nil)
        try requireLayout(editor.closed && owner.themeEditor == nil, "Cancel immediately closes an unapplied new draft")
        let afterCancel = try await owner.engine.request("getThemeDraft")
        try requireLayout(engineColor(afterCancel) == updatedColor && array(afterCancel["themes"]).filter { $0["builtin"] as? Bool == false }.count == initialPersonalCount + 1,
                          "closing a draft leaves the stored personal theme and library intact")
        checks.append("native-theme-unapplied-new-draft-cancel")
        _ = try await owner.engine.request("setTheme", ["theme": original, "documentEpoch": owner.epoch])
        try await owner.refreshSnapshot(); try await settleSettingsWrites()
    }

    func selectThemeSection(_ editor: ThemeEditor, _ key: String) throws {
        guard let index = editor.sections.firstIndex(of: key) else { throw AppFailure(message: "Missing theme section " + key) }
        editor.section.selectItem(at: index)
        editor.section.sendAction(editor.section.action, to: editor.section.target)
    }

    func editThemeText(_ field: FieldControl, _ value: String, in window: NSWindow) throws {
        guard let input = field.view as? NSTextField else { throw AppFailure(message: "Expected editable theme field") }
        try editThemeText(input, value, in: window)
    }

    func editThemeText(_ field: NSTextField, _ value: String, in window: NSWindow) throws {
        guard window.makeFirstResponder(field), let input = field.currentEditor() else {
            throw AppFailure(message: "Theme text field could not receive focus")
        }
        input.string = value
        field.delegate?.controlTextDidChange?(Notification(name: NSControl.textDidChangeNotification, object: field))
    }

    func themeNameSheet(_ editor: ThemeEditor) async throws -> NSWindow {
        for _ in 0..<150 {
            if let sheet = editor.window.attachedSheet { return sheet }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        throw AppFailure(message: "Missing theme name sheet")
    }

    func themeSheetControl<Control: NSView>(_ sheet: NSWindow, _ id: String) throws -> Control {
        func find(_ view: NSView) -> Control? {
            if view.identifier?.rawValue == id, let control = view as? Control { return control }
            return view.subviews.lazy.compactMap(find).first
        }
        guard let view = sheet.contentView, let control = find(view) else {
            throw AppFailure(message: "Missing theme sheet control " + id)
        }
        return control
    }

    func waitForThemeCommit(_ editor: ThemeEditor) async throws {
        for _ in 0..<1200 {
            if !editor.window.saving {
                try requireLayout(!editor.operationStatus.stringValue.contains(localized("主题保存失败：")), editor.operationStatus.stringValue)
                try await settleSettingsWrites()
                return
            }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
        throw AppFailure(message: "Theme commit timed out")
    }
}
