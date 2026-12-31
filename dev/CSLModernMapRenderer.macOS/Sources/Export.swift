import AppKit

enum ExportNaming {
    static func filename(city: String, context: String, format: String, time: Date = Date()) -> String {
        let invalid = CharacterSet(charactersIn: #"<>:"/\|?*"#).union(CharacterSet(charactersIn: UnicodeScalar(0)!...UnicodeScalar(31)!))
        let safeCity = city.components(separatedBy: invalid).joined(separator: "_")
            .replacingOccurrences(of: "[ .]+$", with: "", options: .regularExpression)
        let mode = ["transit", "metro"].contains(context) ? context : "map"
        let key = "export.filename." + mode
        let view = NativeStrings.catalogs[NativeStrings.language]?[key] ?? localized(mode == "transit" ? "公共交通图" : mode == "metro" ? "地铁示意图" : "地图")
        let stamp = DateFormatter()
        stamp.locale = Locale(identifier: "en_US_POSIX")
        stamp.dateFormat = "yyyyMMdd-HHmmss"
        let suffix = format == "RMP" ? "rmp.json" : format.lowercased()
        return "\(safeCity)_\(view)_\(stamp.string(from: time)).\(suffix)"
    }
}

@MainActor final class ExportController:NSObject {
    unowned let owner:InterfaceController
    let window: EditorWindow
    let form=FormView()
    let draft: CityDraft?
    private let growth: GrowthExport?
    private var loadingPngPoiSettings = false
    private var pngPoiSettings: PngPoiSettings?
    private var gifSize: Int?
    private static let pngPresets = [2048, 4096, 8192]
    private var pngSize: Int?
    private var customSize = false
    private var edgeField: FieldControl?
    private var scaleField: FieldControl?
    private var rotationField: FieldControl?
    private var savedOptions: JSON
    private var saveTail: Task<Void, Never>?
    private var capabilities: JSON { object(object(profile["formatCapabilities"])[format]) }
    private var fields: [String] { capabilities["outputFields"] as? [String] ?? [] }
    private var outputTarget: String? {
        draft == nil && !rmpExport ? capabilities["outputProfileTarget"] as? String : nil
    }
    var poiView: String? {
        guard capabilities["showsPoiProfile"] as? Bool == true else { return nil }
        switch capabilities["outputProfileTarget"] as? String {
        case "normal_png": return "normal"
        case "transit_png": return "transit"
        default: return nil
        }
    }
    private var draftEdge: FieldControl?
    private let isCityRMG: Bool
    private var rmgCompletion: JSON?
    private var exportedHTML: String?
    private let entryRegion: JSON?
    private var customRegion: JSON?
    private var rangeMode = "city"
    private var rangeProfile: MapRangeProfile?
    private var rangeProfileRequest: Task<JSON, Error>?
    private var choosingRange = false
    private var rangeField: FieldControl?
    private let rangeSummary = label("")
    private let dimensionsSummary = label("")
    private let rangePreview = MapRangeCanvas()
    private lazy var rangeButton = ActionButton("选择范围…") { [weak self] in
        guard let self else { return }; self.owner.run { try await self.chooseRange() }
    }
    private var effectiveRegion: JSON? {
        rangeMode == "entry" ? entryRegion : rangeMode == "custom" ? customRegion : nil
    }
    private var effectiveBounds: MapRangeBounds? {
        MapRangeBounds(effectiveRegion?["bounds"] ?? output["bounds"])
    }
    private var draftState: JSON
    private lazy var choose = ActionButton("选择保存位置…") { [weak self] in self?.chooseTarget() }
    let progress=NSTextField(labelWithString:"")
    private let destination = label("", 12, .regular, .secondaryLabelColor)
    private lazy var exportButton = ActionButton("导出") { [weak self] in
        Task { @MainActor in try? await self?.submit() }
    }
    private lazy var poiButton = ActionButton("地点显示") { [weak self] in
        guard let self else { return }
        self.owner.run { try await self.showPngPoiSettings() }
    }
    private lazy var resetButton = ActionButton("恢复图片参数") { [weak self] in
        Task { @MainActor in await self?.resetOutputProfile() }
    }
    private var resetting = false { didSet { updateControls() } }
    private var editable: Bool { !exporting && !resetting }
    private lazy var cancelButton = ActionButton("取消任务") { [weak self] in self?.cancel() }
    private lazy var sendPhoneButton = ActionButton("发送到手机") { [weak self] in
        guard let self, editable, isCurrent, let exportedHTML else { return }
        owner.showPhoneShare(sourcePath: exportedHTML)
    }
    private lazy var detailsButton = ActionButton("查看详情") { [weak self] in
        guard let self, let details = self.details else { return }
        self.owner.showTextWindow(self.detailsTitle, details)
    }
    private(set) var details: String?
    private var detailsTitle = ""
    let indicator = NSProgressIndicator()
    private enum Phase { case idle, submitting, running, cancelling }
    private var phase: Phase = .idle { didSet { updateControls() } }
    var exporting: Bool { phase != .idle }
    private var supportsCancel: Bool { draft == nil && !rmpExport && !isCityRMG }
    var canCancel: Bool { phase == .running && supportsCancel }
    var taskTitle: String { localized(phase == .cancelling ? "正在取消…" : "正在导出…") }

    private func updateControls() {
        window.saving = !editable
        exportButton.isEnabled = editable && owner.engineReady
        cancelButton.isHidden = !exporting || !supportsCancel
        cancelButton.isEnabled = canCancel
        sendPhoneButton.isHidden = exportedHTML == nil || format != "HTML"
        sendPhoneButton.isEnabled = editable && owner.engineReady
        choose.isEnabled = editable
        poiButton.isEnabled = editable
        resetButton.isEnabled = editable
        for field in form.fields { field.refresh(enabled: editable) }
        rangeButton.isEnabled = editable && !choosingRange
        indicator.isHidden = !exporting
        if !exporting { indicator.stopAnimation(nil) }
        owner.updateCommands()
    }

    private func feedback(_ message: String, details: String? = nil, error: Bool = false) {
        self.details = details
        detailsTitle = error ? "报错详情" : "导出完成"
        progress.stringValue = message
        progress.textColor = error ? .systemRed : .secondaryLabelColor
        progress.toolTip = details ?? message
        detailsButton.isHidden = details == nil
        detailsButton.title = localized(error ? "查看报错" : "查看详情")
    }

    private func showFailure(_ error: Error) {
        let detail = (error as? AppFailure)?.details ?? error.localizedDescription
        feedback(error.localizedDescription, details: detail, error: true)
    }

    let profile: JSON
    private(set) var format:String
    private(set) var requestID = ""
    var target:URL?
    var autoOpen=true
    var output:JSON
    var rmpOptions:JSON=["scale":100,"transparent":false,"svgVersion":2]
    var rmpExport:Bool
    init(owner: InterfaceController, profile: JSON, format: String, rmp: Bool,
         draft: CityDraft? = nil, draftState: JSON = [:], entryBounds: [Double]? = nil, growth: GrowthExport? = nil) {
        self.owner = owner
        self.profile = profile
        self.format = draft == nil ? format : "PNG"
        self.rmpExport = rmp
        self.growth = growth
        self.isCityRMG = draft == nil && format == "RMG" && !rmp
        self.window = EditorWindow(growth == nil ? "导出" : "城市生长", width: 520, height: draft == nil ? 580 : 400)
        // Freeze the entry selection instead of following the main map.
        self.entryRegion = (entryBounds ?? owner.selectedBounds).map {
            ["bounds": $0, "source": entryBounds != nil ? "random_spot" : "selection"]
        }
        self.draft = draft
        self.draftState = draftState
        output = object(profile["output"])
        savedOptions = output
        pngSize = output["size"] as? Int
        customSize = !Self.pngPresets.contains(pngSize ?? 4096)
        super.init()
        rangeMode = entryBounds != nil ? "entry" : "city"
        if let size = object(draftState["config"])["longEdge"] { output["size"] = size }
        if format == "GIF" { applyFormatSize() }
    }
    func show(){
        let host = window.surface
        window.minSize = NSSize(width: 460, height: 360)
        let body = form
        exportButton.keyEquivalent = "\r"
        destination.lineBreakMode = .byTruncatingMiddle
        destination.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        progress.font = .systemFont(ofSize: 12)
        progress.textColor = .secondaryLabelColor
        progress.lineBreakMode = .byTruncatingMiddle
        progress.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let footer = row([choose, destination, NSView(), cancelButton, exportButton], gap: 10)
        let divider = rule()
        indicator.style = .bar
        indicator.minValue = 0
        indicator.maxValue = 100
        detailsButton.isHidden = true
        let message = row([progress, detailsButton, sendPhoneButton])
        let layout = column([body, indicator, message, divider, footer], gap: 10)
        for view in [body, indicator, message, divider, footer] { view.widthAnchor.constraint(equalTo: layout.widthAnchor).isActive = true }
        pin(layout, in: host, inset: 18)
        updateControls()
        window.closeDecision = { [weak self] in
            guard let self else { return true }
            return !self.choosingRange && self.window.attachedSheet == nil
        }
        owner.registerPanel(window) { [weak self] owner in
            guard owner.activeExport === self else { return }
            owner.activeExport = nil
            owner.updateCommands()
        }
        rebuild(); window.center(); window.makeKeyAndOrderFront(nil)
        if draft == nil && capabilities["showsRange"] as? Bool == true {
            owner.run { [weak self] in try await self?.loadRangeProfile() }
        }
    }
    func changeSize(_ value: Any) {
        guard editable, let number = value as? NSNumber, let size = Int(exactly: number.doubleValue) else { return }
        if format == "GIF" {
            guard (capabilities["sizePresets"] as? [Int])?.contains(size) == true else { return }
            gifSize = size
            output["size"] = size
            refreshRange()
            return
        }
        guard (512...32768).contains(size) else { return }
        if draft != nil {
            output["size"] = size
            (draftEdge?.view as? NSTextField)?.integerValue = size
            return
        }
        let old = pngSize ?? 4096
        guard old != size else { return }
        let scale = (output["elementScale"] as? NSNumber)?.doubleValue ?? Double(old) / 4096
        pngSize = size
        output["size"] = size
        output["elementScale"] = scale * Double(size) / Double(old)
        customSize = !Self.pngPresets.contains(size)
        saveOptions()
        rebuild()
    }

    func changeFormat(_ selection: String) {
        guard editable, format != selection else { return }
        format = selection
        exportedHTML = nil
        applyFormatSize()
        target = nil
        feedback("")
        rebuild()
    }

    private func applyFormatSize() {
        if format == "GIF" { output["size"] = gifSize ?? (capabilities["defaultSize"] as? Int) }
        else if format == "PNG" { output["size"] = pngSize }
    }

    func changeOption(_ key: String, _ value: Any) {
        guard editable, fields.contains(key), textValue(value) != textValue(output[key]) else { return }
        output[key] = value
        saveOptions()
        refreshRange()
    }

    func mapRotationChanged(_ angle: Int) {
        guard outputTarget != nil, editable else { return }
        savedOptions["rotation"] = angle
        output["rotation"] = angle
        rotationField?.refresh(enabled: editable)
        refreshRange()
    }

    // Serialize edits as in WinUI. A growth export has its own size and scale.
    private func saveOptions() {
        guard outputTarget != nil else { return }
        let previous = saveTail, values = output, keys = fields
        saveTail = Task { [self] in
            await previous?.value
            do { try await persistOptions(values, keys: keys) }
            catch { if !exporting && isCurrent { showFailure(error) } }
        }
    }

    private func persistOptions(_ values: JSON, keys: [String]) async throws {
        guard let target = outputTarget, let epoch = profile["documentEpoch"] as? Int else { return }
        for key in keys where growth == nil || key == "rotation" {
            guard owner.epoch == epoch else { throw CancellationError() }
            guard let value = values[key], (value as? NSObject)?.isEqual(savedOptions[key]) != true else { continue }
            var params: JSON = ["profileTarget": target, "key": key, "value": value, "documentEpoch": epoch]
            if key == "size" { params["elementScale"] = values["elementScale"] }
            let result = try await owner.engine.request("setOutputOption", params)
            guard owner.epoch == epoch else { throw CancellationError() }
            let saved = object(result["profile"])
            savedOptions[key] = saved[key]
            if key == "size" { savedOptions["elementScale"] = saved["elementScale"] }
            if key == "rotation", let angle = saved[key] as? Int {
                owner.applyMapRotation(angle)
            }
        }
    }

    func resetOutputProfile() async {
        guard editable, growth == nil, let target = outputTarget, isCurrent,
              !choosingRange, !loadingPngPoiSettings, window.attachedSheet == nil else { return }
        resetting = true
        defer { resetting = false }
        do {
            await saveTail?.value
            guard isCurrent else { return }
            let result = try await owner.engine.request("resetProfileFields", [
                "kind": "output", "target": target, "keys": fields, "documentEpoch": owner.epoch
            ])
            guard isCurrent else { return }
            let values = object(result["profile"])
            for key in fields {
                output[key] = values[key]
                savedOptions[key] = values[key]
            }
            if fields.contains("size") {
                pngSize = values["size"] as? Int
                customSize = !Self.pngPresets.contains(pngSize ?? 4096)
            }
            if fields.contains("rotation"), let angle = values["rotation"] as? Int {
                owner.applyMapRotation(angle)
            }
            rebuild()
            feedback(localized("已恢复本页参数"))
        } catch { showFailure(error) }
    }

    private func buildSizeControls() {
        let presets = capabilities["sizePresets"] as? [Int] ?? Self.pngPresets
        var choices: [JSON] = presets.map { ["value": $0, "label": "\($0) px"] }
        let allowsCustom = format == "PNG"
        if allowsCustom { choices.append(["value": -1, "label": "自定义"]) }
        let selected = allowsCustom && customSize ? -1 : output["size"] as? Int ?? 4096
        form.field("图片尺寸", ["kind": "choice", "choices": choices], selected) { [weak self] value in
            guard let self, let size = value as? Int else { return }
            if size == -1 {
                self.customSize = true
                self.rebuild()
                self.window.makeFirstResponder(self.edgeField?.view)
            } else if self.customSize && self.pngSize == size {
                self.customSize = false
                self.rebuild()
            } else { self.changeSize(size) }
        }
        if allowsCustom && customSize {
            edgeField = form.field("自定义边长（px）", ["kind":"number", "low":512, "high":32768], pngSize ?? 4096) { [weak self] in
                self?.changeSize($0)
            }
        }
    }

    func rebuild(){
        // Removing the focused field triggers end-editing with the previous scale.
        for field in form.fields {
            if let input = field.view as? NSTextField { input.delegate = nil; input.target = nil; input.action = nil }
        }
        form.reset()
        rangeField = nil
        edgeField = nil
        scaleField = nil
        rotationField = nil
        if isCityRMG {
            form.add(label(localized("格式") + " · RMG"))
            if let result = rmgCompletion { showRMGResult(result) }
        } else if draft == nil {
            let formats = rmpExport ? ["PNG", "SVG"] : profile["formats"] as? [String] ?? []
            form.field("格式", ["kind": "choice", "choices": formats.map { ["value": $0, "label": $0] }], format) { [weak self] value in
                self?.changeFormat(textValue(value))
            }
        }
        if let growth {
            if format == "GIF" {
                form.add(label(localized("导出所选进度区间") + " · \(growth.playback.start)%–\(growth.playback.end)%"))
            } else {
                form.add(label(localized("导出此阶段") + " · " + (growth.stage == 100 ? localized("现状") : "\(growth.stage)%")))
            }
        }
        if draft != nil {
            let config = object(draftState["config"])
            form.add(label(localized("地图旋转") + " · " + textValue(config["rotation"]) + "°"))
            form.add(label(localized("元素尺寸倍率") + " · " + textValue(config["elementScale"])))
            draftEdge = form.field("自定义边长（px）", ["kind":"number", "low":1, "high":32768], output["size"] ?? 4096) { [weak self] in
                self?.output["size"] = ($0 as? NSNumber)?.intValue
            }
        } else if rmpExport{
            if format=="PNG"{
                form.field("导出比例（%）",["kind":"choice","choices":[25,50,100,150,200,250,300,400,500,750,1000,1500,2000].map{["value":$0,"label":"\($0)%"]}],rmpOptions["scale"] ?? 100){[weak self] value in self?.rmpOptions["scale"]=value}
                form.field("透明背景",["kind":"toggle"],rmpOptions["transparent"] ?? false){[weak self] value in self?.rmpOptions["transparent"]=value}
            }else{form.field("SVG 版本",["kind":"choice","choices":[["value":2.0,"label":"SVG 2.0"],["value":1.1,"label":"SVG 1.1"]]],rmpOptions["svgVersion"] ?? 2){[weak self] value in self?.rmpOptions["svgVersion"]=value}}
        }else{
            if capabilities["showsRange"] as? Bool == true{
                var choices = [["value":"city", "label":"全城"]]
                if entryRegion != nil { choices.append(["value":"entry", "label":"入口范围"]) }
                choices.append(["value":"custom", "label":"自定义范围"])
                rangeField = form.field("输出范围", ["kind":"choice", "choices": choices], rangeMode) { [weak self] value in
                    guard let self else { return }
                    let mode = textValue(value)
                    if mode == "custom" && self.customRegion == nil {
                        self.refreshRange()
                        self.owner.run { try await self.chooseRange() }
                    } else {
                        self.rangeMode = mode
                        if mode != "custom" { self.customRegion = nil }
                        self.refreshRange()
                    }
                }
                rangeField?.readValue = { [weak self] in self?.rangeMode }
                if rangePreview.constraints.isEmpty { rangePreview.heightAnchor.constraint(equalToConstant: 144).isActive = true }
                form.add(rangePreview)
                form.add(rangeSummary)
                form.add(dimensionsSummary)
                form.add(rangeButton)
            }
            if fields.contains("size") { buildSizeControls() }
            if fields.contains("rotation") {
                let choices: [JSON] = [0,90,180,270].map { ["value": $0, "label": "\($0)°"] }
                rotationField = form.field("地图旋转", ["kind":"choice", "choices":choices], output["rotation"] ?? 0) { [weak self] in
                    self?.changeOption("rotation", $0)
                }
                rotationField?.readValue = { [weak self] in self?.output["rotation"] }
            }
            if fields.contains("elementScale") {
                scaleField = form.field("元素尺寸倍率", ["kind":"number","low":0.000001,"high":1e300], output["elementScale"] ?? 1) { [weak self] in self?.changeOption("elementScale", $0) }
            }
            if fields.contains("htmlQuality") {
                let levels = [("smooth","流畅"),("standard","标准"),("fine","精细")]
                form.field("网页地图质量", ["kind":"choice","choices":levels.map { ["value":$0.0,"label":$0.1] }], output["htmlQuality"] ?? "standard") { [weak self] in self?.changeOption("htmlQuality", $0) }
            }
        }
        if poiView != nil { form.add(poiButton) }
        if outputTarget != nil && growth == nil { form.add(resetButton) }
        destination.stringValue = target?.path ?? localized("尚未选择保存位置")
        destination.toolTip = target?.path
        form.field(format == "HTML" ? "在外部浏览器打开" : "完成后打开输出文件夹",["kind":"toggle"],autoOpen){[weak self] value in self?.autoOpen=value as? Bool ?? false}
        refreshRange()
    }
    private func showRMGResult(_ result: JSON) {
        if let exported = result["exportedLineCount"] as? Int, let skipped = result["skippedLineCount"] as? Int {
            form.add(label(String(format: localized("已生成 %d 条，跳过 %d 条"), exported, skipped)))
        }
        let directory = NSTextField(wrappingLabelWithString: textValue(result["directory"]))
        directory.isSelectable = true
        form.add(directory)
        if let warnings = result["warnings"] as? [String], !warnings.isEmpty {
            form.add(ActionButton("查看 RMG 导出详情") { [weak self] in
                self?.owner.showTextWindow("RMG 导出详情", warnings.joined(separator: "\n"))
            })
        }
    }
    private var isCurrent: Bool {
        owner.activeExport === self && owner.epoch == profile["documentEpoch"] as? Int
    }

    private func showPngPoiSettings() async throws {
        guard let view = poiView, let epoch = profile["documentEpoch"] as? Int, isCurrent,
              editable, !choosingRange, !loadingPngPoiSettings, window.attachedSheet == nil else { return }
        let request: JSON = ["side": "png", "view": view, "documentEpoch": epoch]
        loadingPngPoiSettings = true
        defer { loadingPngPoiSettings = false }
        let state = try await owner.engine.request("getPoiPolicy", request)
        if let draft {
            guard owner.cityDraft === draft else { return }
            draftState = try await owner.engine.request("getCityArtworkState", ["documentEpoch": epoch])
        }
        guard isCurrent, poiView == view, editable, !choosingRange, window.attachedSheet == nil else { return }
        let policy = draft == nil ? state["profile"] : object(draftState["config"])["poiProfile"]
        let settings = PngPoiSettings(profile: object(policy), defaults: object(state["defaults"]), draft: draft != nil) { [weak self] changes in
            guard let self, self.isCurrent else { throw CancellationError() }
            if let draft = self.draft {
                guard self.owner.cityDraft === draft, let revision = self.draftState["revision"] as? Int else {
                    throw AppFailure(message: localized("请重新打开草稿导出窗口。"))
                }
                try await draft.request("setDraftPoiPolicy", ["expectedRevision": revision, "changes": changes])
                self.draftState = try await self.owner.engine.request("getCityArtworkState", ["documentEpoch": epoch])
            } else {
                var params = request
                params["changes"] = changes
                _ = try await self.owner.engine.request("setPoiPolicy", params)
            }
        }
        pngPoiSettings = settings
        settings.show(in: window) { [weak self] in self?.pngPoiSettings = nil }
    }

    private func loadRangeProfile() async throws {
        guard rangeProfile == nil, isCurrent else { return }
        let request = rangeProfileRequest ?? Task { try await owner.engine.request("getRangeProfile") }
        rangeProfileRequest = request
        defer { rangeProfileRequest = nil }
        let reply = try await request.value
        guard isCurrent else { return }
        rangeProfile = MapRangeProfile(reply)
        refreshRange()
    }

    private func refreshRange() {
        rangeField?.refresh(enabled: editable && !choosingRange)
        rangeButton.isEnabled = editable && !choosingRange
        rangePreview.isHidden = rangeProfile == nil
        guard let bounds = effectiveBounds else { return }
        rangeSummary.stringValue = bounds.summary
        let rotation = (output["rotation"] as? NSNumber)?.intValue ?? 0
        let edge = (output["size"] as? NSNumber)?.intValue ?? 4096
        dimensionsSummary.isHidden = !fields.contains("size")
        let (width, height) = bounds.dimensions(edge: edge, rotation: rotation)
        dimensionsSummary.stringValue = localized("图像尺寸") + ": \(width) × \(height) px"
        if let rangeProfile { rangePreview.show(rangeProfile, area: rangeProfile.world, selection: bounds) }
    }

    private func chooseRange() async throws {
        guard editable, !choosingRange, isCurrent else { return }
        choosingRange = true; refreshRange()
        defer { choosingRange = false; refreshRange() }
        try await loadRangeProfile()
        guard isCurrent else { return }
        guard let rangeProfile else { throw AppFailure(message: "无法加载导出范围预览：") }
        let chooser = MapRangeChooser(engine: owner.engine, profile: rangeProfile, initial: effectiveBounds)
        guard let bounds = await chooser.choose(parent: window), isCurrent else { return }
        if bounds == rangeProfile.city {
            customRegion = nil
            rangeMode = "city"
        } else {
            customRegion = ["bounds": bounds.values, "source": "custom"]
            rangeMode = "custom"
        }
    }
    func chooseTarget(thenExport: Bool = false){
        func accept(_ url: URL?) {
            guard let url = url else { return }
            target = url
            rebuild()
            if thenExport { Task { @MainActor in try? await self.submit() } }
        }
        if isCityRMG {
            let chooser=NSOpenPanel();chooser.canChooseFiles=false;chooser.canChooseDirectories=true;chooser.canCreateDirectories=true
            chooser.beginSheetModal(for:window){ result in if result == .OK { accept(chooser.url) } }
        }else{
            let chooser=NSSavePanel();chooser.allowedFileTypes=[format.lowercased()];chooser.nameFieldStringValue = ExportNaming.filename(city: rmpExport ? owner.rmp.exportCityName : textValue(profile["cityName"]), context: textValue(profile["context"]), format: format)
            chooser.beginSheetModal(for:window){ result in if result == .OK { accept(chooser.url) } }
        }
    }
    private func commitInputs() throws {
        if let field = draftEdge ?? edgeField {
            guard let number = try field.pendingInputValue() as? Double, let size = Int(exactly: number) else {
                throw AppFailure(message: localized("长边必须是整数像素。"))
            }
            if draft != nil { output["size"] = size }
            else { changeSize(size) }
        }
        if let scale = try scaleField?.pendingInputValue() { changeOption("elementScale", scale) }
    }

    func submit() async throws {
        guard editable, !choosingRange, !loadingPngPoiSettings, window.attachedSheet == nil else { return }
        let id = UUID().uuidString
        do {
            try commitInputs()
            guard let target else { chooseTarget(thenExport: true); return }
            guard isCurrent, let epoch = profile["documentEpoch"] as? Int else {
                throw AppFailure(message: "城市已经改变，请重新打开导出窗口")
            }
            if rmgCompletion != nil { rmgCompletion = nil; rebuild() }
            exportedHTML = nil
            requestID = id
            phase = .submitting
            indicator.isIndeterminate = true
            indicator.doubleValue = 0
            indicator.startAnimation(nil)
            feedback(localized("正在准备地图…"))
            if rmpExport {
                try await owner.rmp.export(target, format: format.lowercased(), options: rmpOptions)
                if requestID == id { complete(target.path) }
                return
            }
            let result: JSON
            if let draft {
                guard owner.cityDraft === draft, let revision = draftState["revision"] as? Int else {
                    throw AppFailure(message: localized("请重新打开草稿导出窗口。"))
                }
                draft.exportID = id
                result = try await owner.engine.request("exportCityArtwork", ["documentEpoch": epoch,
                    "requestId": id, "expectedRevision": revision, "target": target.path, "longEdge": output["size"] ?? 4096])
            } else {
                await saveTail?.value
                try await persistOptions(output, keys: fields)
                guard requestID == id else { return }
                guard isCurrent else { throw AppFailure(message: "城市已经改变，请重新打开导出窗口") }
                var request: JSON = ["format":format, "context":textValue(profile["context"]), "target":target.path,
                    "documentEpoch":epoch, "requestId":id, "auto_open":false]
                if let outputTarget {
                    request["profileTarget"] = outputTarget
                    request["output"] = output.filter { fields.contains($0.key) && ["size", "elementScale"].contains($0.key) }
                }
                if capabilities["showsRange"] as? Bool == true { request["region"] = effectiveRegion }
                if let growth {
                    request["growthStage"] = growth.stage
                    if format == "GIF" { request["growthPlayback"] = growth.playback.parameters }
                }
                result = try await owner.engine.request("export", request)
            }
            guard requestID == id else { return }
            guard result["started"] as? Bool == true else {
                throw AppFailure(message:"当前不能开始导出，请等待其他任务完成")
            }
            phase = .running
        } catch {
            if !exporting || requestID == id { failed(error) }
            throw error
        }
    }

    func cancel() {
        guard canCancel else { return }
        let id = requestID
        phase = .cancelling
        feedback(taskTitle)
        Task { @MainActor [self] in
            guard requestID == id else { return }
            do {
                let reply = try await owner.engine.request("cancel", ["exportRequestId": id])
                guard requestID == id, reply["cancelRequested"] as? Bool != true else { return }
                if reply["cancelled"] as? Bool == true { finishCancelled(); return }
                phase = .running
                feedback(textValue(reply["message"] ?? localized("正在导出…")))
            } catch {
                guard requestID == id else { return }
                phase = .running
                showFailure(error)
            }
        }
    }

    func event(_ name: String, _ data: JSON) {
        guard exporting, !rmpExport, let target, data["requestId"] as? String == requestID,
              data["documentEpoch"] as? Int == owner.epoch, isCurrent,
              data["format"] as? String == format, data["target"] as? String == target.path,
              data["context"] as? String == profile["context"] as? String else { return }
        switch name {
        case "progress":
            guard phase != .cancelling else { return }
            let message = textValue(data["message"] ?? localized("正在导出…"))
            if let percent = (data["percent"] as? NSNumber)?.doubleValue, percent.isFinite, (0...100).contains(percent) {
                indicator.isIndeterminate = false
                indicator.doubleValue = percent
                feedback("\(Int(percent))%  \(message)")
            } else { feedback(message) }
        case "exportCancelled": finishCancelled()
        case "error", "artworkExportFailed": failed(AppFailure(payload: data))
        case isCityRMG ? "externalExportDone" : draft == nil ? "exportDone" : "artworkExported":
            let path = textValue(data[isCityRMG ? "directory" : "path"])
            guard validResult(path, target: target) else {
                failed(AppFailure(message: isCityRMG ? "导出完成事件的文件夹与本次请求不匹配，未接收结果。" : "导出完成事件的文件路径与本次请求不匹配，未接收结果。"))
                return
            }
            complete(path, warnings: data["warnings"] as? [String] ?? [])
            if isCityRMG { rmgCompletion = data; rebuild() }
        default: break
        }
    }

    private func validResult(_ path: String, target: URL) -> Bool {
        guard !path.isEmpty else { return false }
        let actual = URL(fileURLWithPath: path).resolvingSymlinksInPath()
        let expected = target.resolvingSymlinksInPath()
        if isCityRMG { return actual.pathComponents.starts(with: expected.pathComponents) }
        return actual.deletingLastPathComponent().path == expected.deletingLastPathComponent().path
            && actual.pathExtension.lowercased() == format.lowercased()
    }

    private func finish() {
        if draft?.exportID == requestID { draft?.exportID = "" }
        requestID = ""
        phase = .idle
    }

    private func finishCancelled() {
        finish()
        feedback(localized("导出已取消"))
    }

    private func complete(_ path: String, warnings: [String] = []) {
        if format == "HTML" && draft == nil && !rmpExport { exportedHTML = path }
        finish()
        let message = String(format: localized("已完成：%@"), path)
        let detail = warnings.isEmpty ? nil : ([message] + warnings).joined(separator: "\n\n")
        feedback(warnings.isEmpty ? message : "⚠︎ " + message, details: detail)
        guard autoOpen else { return }
        let url = URL(fileURLWithPath: path)
        if format == "HTML" || isCityRMG { NSWorkspace.shared.open(url) }
        else { NSWorkspace.shared.activateFileViewerSelecting([url]) }
    }

    func failed(_ error: Error) {
        finish()
        showFailure(error)
    }
}
extension InterfaceController {
    @objc func showExport(){presentExport(format:"PNG",exportContext:context=="map" ? "normal":context)}
    @objc func showWebExport(){presentExport(format:"HTML",exportContext:context=="map" ? "normal":context)}
    func presentExport(format: String, exportContext: String, entryBounds: [Double]? = nil, growth: GrowthExport? = nil) {
        if let existing=activeExport{existing.window.makeKeyAndOrderFront(nil);return}
        guard !openingExport else { return }
        let draft = cityDraft, generation = epoch, mode = context
        openingExport = true
        run { [self] in
            defer { openingExport = false }
            var state: JSON = [:]
            if let draft {
                guard draft.editor.flushInputs() else { return }
                draft.editor.previewTask?.cancel()
                try await draft.updateTheme()
                state = try await engine.request("getCityArtworkState", ["documentEpoch": generation])
            }
            var params: JSON = ["context": exportContext]
            if let growth { params["growthStage"] = growth.stage }
            let profile=try await engine.request("getExportProfile",params)
            guard activeExport == nil, cityDraft === draft, canPresentPanel(epoch: generation, context: mode) else { return }
            let editor = ExportController(owner: self, profile: profile, format: format,
                                          rmp: exportContext == "metro" && format != "RMG",
                                          draft: draft, draftState: state, entryBounds: entryBounds, growth: growth)
            activeExport = editor
            editor.show()
        }
    }
    func showInterchanges(){
        let panel=EditorWindow("立交合集",width:500,height:650);let form=FormView();pin(form, in:panel.surface)
        var request: JSON = ["top_count": 3, "tile_size": 1024, "poi_names": true]
        var layers=Set(["terrain","water","road","building","poi","label"])
        for (key,title,low,high) in [("top_count","立交数量",1,24),("tile_size","单张尺寸（px）",256,4096)]{form.field(title,["kind":"number","low":low,"high":high],request[key]!){value in request[key]=Int(value as? Double ?? 0)}}
        form.field("地点名称", ["kind": "toggle"], true) { request["poi_names"] = $0 }
        for (key,title) in [("terrain","地形"),("water","水域"),("road","道路"),("building","建筑"),("poi","地点图标"),("label","文字")]{form.field(title,["kind":"toggle"],true){value in if value as? Bool==true{layers.insert(key)}else{layers.remove(key)}}}
        form.add(ActionButton("导出立交合集…"){[weak self, weak panel] in
            guard let panel else { return }
            let chooser=NSSavePanel();chooser.allowedFileTypes=["png"];chooser.nameFieldStringValue="interchanges.png"
            chooser.beginSheetModal(for:panel){response in guard response == .OK,let url=chooser.url,let self=self else{return};self.run{
                request["layers"]=Array(layers)
                try await self.renderInterchanges(target:url, request:request)
                panel.close()
            }}
        })
        registerPanel(panel)
        panel.center(); panel.makeKeyAndOrderFront(nil)
    }
    func renderInterchanges(target: URL, request: JSON) async throws {
        let id = UUID().uuidString
        toolTasks[id] = (epoch, target.path)
        do {
            let result = try await engine.request("renderInterchanges", ["target":target.path, "requestId":id, "documentEpoch":epoch, "request":request])
            guard result["started"] as? Bool == true else { throw AppFailure(message:"未能开始生成立交合集") }
            showStatus(localized("正在生成立交合集…"))
        } catch { toolTasks.removeValue(forKey:id); throw error }
    }
}
