import AppKit

struct GrowthPlayback: Equatable {
    var start = 0
    var end = 100
    var durationMs = 3000

    var parameters: JSON { ["start": start, "end": end, "durationMs": durationMs] }

    init() {}

    init?(start: Double, end: Double, seconds: Double) {
        guard let first = Int(exactly: start), let last = Int(exactly: end),
              first >= 0, last <= 100, first < last, (0.5...60).contains(seconds) else { return nil }
        let tenths = (seconds * 10).rounded()
        guard abs(seconds * 10 - tenths) < 0.000001 else { return nil }
        self.start = first
        self.end = last
        durationMs = Int(tenths) * 100
    }

    func stage(at elapsed: TimeInterval) -> Int {
        start + Int(Double(end - start) * min(1, elapsed * 1000 / Double(durationMs)))
    }
}

struct GrowthExport {
    let stage: Int
    let playback: GrowthPlayback
}

@MainActor final class CityGrowthController: NSObject {
    private struct Session: Equatable {
        let scene: PreviewSceneIdentity
        let job = UUID().uuidString
    }

    private unowned let owner: InterfaceController
    let view = NSView()
    private var height: NSLayoutConstraint!
    let slider = NSSlider(value: 100, minValue: 0, maxValue: 100, target: nil, action: nil)
    private let progress = NSProgressIndicator()
    private let status = label("", 12, .medium)
    private let detail = label("", 11, .regular, .secondaryLabelColor)
    private lazy var play = ActionButton("播放") { [weak self] in self?.togglePlayback() }
    private lazy var settings = ActionButton("播放设置") { [weak self] in self?.editPlayback() }
    private lazy var output = ActionButton("导出") { [weak self] in self?.export() }
    private lazy var dismiss = ActionButton("关闭") { [weak self] in self?.close() }

    private var session: Session?
    private var preparation: Task<Void, Never>?
    private var sentToViewer = false
    private var ready = false
    private var preparationText = "正在准备城市生长回放"
    private var preparedPercent = 0
    private(set) var presentedStage = 100
    private var pendingStage: Int?
    private var playback = GrowthPlayback()
    private var timer: Timer?
    private var startedAt: TimeInterval?
    private var elapsed: TimeInterval = 0

    var isActive: Bool { session != nil }
    var canExport: Bool { ready && timer == nil && pendingStage == nil && slider.integerValue == presentedStage }
    var canOpen: Bool {
        owner.engineReady && !owner.busy && !owner.staticMode && owner.cityDraft == nil
            && owner.context == "map" && owner.activeExport == nil && owner.viewer.ready
            && (preparation == nil || isActive)
            && owner.mapPlaceholder.state == .ready && owner.presentedScene == owner.previewIdentity
            && owner.completePreviewScene == owner.previewIdentity
    }

    init(owner: InterfaceController) {
        self.owner = owner
        super.init()
        view.translatesAutoresizingMaskIntoConstraints = false
        view.isHidden = true
        height = view.heightAnchor.constraint(equalToConstant: 0)
        height.isActive = true
        pin(material(.contentBackground), in: view)
        slider.target = self
        slider.action = #selector(sliderChanged)
        slider.isContinuous = true
        slider.setContentHuggingPriority(.defaultLow, for: .horizontal)
        progress.style = .bar
        progress.isIndeterminate = false
        progress.maxValue = 100
        progress.controlSize = .small
        progress.setContentHuggingPriority(.defaultLow, for: .horizontal)
        for button in [play, settings, dismiss] {
            button.imagePosition = .imageOnly
            button.widthAnchor.constraint(equalToConstant: 30).isActive = true
        }
        settings.image = symbol("slider.horizontal.3", size: 13)
        dismiss.image = symbol("xmark", size: 12)
        detail.lineBreakMode = .byTruncatingTail
        detail.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        let controls = row([play, slider, progress, status, settings, output, dismiss], gap: 8)
        let contents = column([controls, detail], gap: 5)
        view.addSubview(contents)
        NSLayoutConstraint.activate([
            contents.topAnchor.constraint(equalTo: view.topAnchor, constant: 10),
            contents.leadingAnchor.constraint(equalTo: view.leadingAnchor, constant: 10),
            contents.trailingAnchor.constraint(equalTo: view.trailingAnchor, constant: -10)
        ])
        for child in [controls, detail] {
            child.widthAnchor.constraint(equalTo: contents.widthAnchor).isActive = true
        }
    }

    func open() {
        if isActive { if ready { owner.window.makeFirstResponder(slider) }; return }
        guard preparation == nil, canOpen else { return }
        let current = Session(scene: owner.previewIdentity)
        session = current
        presentedStage = 100
        slider.integerValue = 100
        preparationText = "正在准备城市生长回放"
        preparedPercent = 0
        height.constant = 68
        view.isHidden = false
        refreshLabels()
        owner.updateCommands()
        preparation = Task { [weak self] in
            guard let self else { return }
            await self.prepare(current)
            self.preparation = nil
            self.owner.updateCommands()
        }
    }

    private func prepare(_ current: Session) async {
        var serverJob: String?
        do {
            let params: JSON = ["documentEpoch": current.scene.epoch]
            let availability = try await owner.engine.request("getCityGrowth", params)
            try Task.checkCancellation()
            guard availability["available"] as? Bool == true else {
                close()
                owner.showStatus(localized("这张地图缺少建造顺序。请用新版 Mod 重新导出城市。"))
                return
            }
            let initial = try await owner.engine.request("prepareCityGrowth", params)
            let job = textValue(initial["job"])
            guard !job.isEmpty else { throw AppFailure(message: localized("无法显示城市生长回放，已返回普通地图。")) }
            serverJob = job
            let statusParams: JSON = ["documentEpoch": current.scene.epoch, "job": job]
            let state = try await awaitAssets(initial, params: statusParams)
            sentToViewer = true
            send("prepareGrowth", current, [
                "assets": state["assets"] ?? [:], "growthLayers": state["layers"] ?? [], "stage": 100
            ])
            try await awaitPresentation()
        } catch {
            let cancelled = Task.isCancelled || error is CancellationError
            if session == current {
                close()
                if !cancelled { owner.showError(error) }
            }
            if let serverJob, current.scene.epoch == owner.epoch, owner.engineReady, !owner.terminating {
                _ = try? await owner.engine.request("cancelCityGrowth", ["documentEpoch":current.scene.epoch, "job":serverJob])
            }
        }
    }

    private func awaitAssets(_ initial: JSON, params: JSON) async throws -> JSON {
        var state = initial
        while true {
            try Task.checkCancellation()
            preparedPercent = state["progress"] as? Int ?? 0
            preparationText = preparedPercent >= 100 ? "正在载入回放地图" : "正在准备城市生长回放"
            refreshLabels()
            if preparedPercent >= 100 { return state }
            if state["cancelled"] as? Bool == true { throw CancellationError() }
            try await Task.sleep(nanoseconds: 180_000_000)
            state = try await owner.engine.request("cityGrowthProgress", params)
        }
    }

    private func awaitPresentation() async throws {
        let deadline = ProcessInfo.processInfo.systemUptime + 45
        while !ready {
            try Task.checkCancellation()
            guard ProcessInfo.processInfo.systemUptime < deadline else {
                throw AppFailure(message: localized("无法显示城市生长回放，已返回普通地图。"))
            }
            try await Task.sleep(nanoseconds: 50_000_000)
        }
    }

    func close() {
        guard let current = session else { return }
        session = nil
        preparation?.cancel()
        if sentToViewer { send("closeGrowth", current) }
        sentToViewer = false
        ready = false
        pendingStage = nil
        pausePlayback(reset: true)
        view.isHidden = true
        height.constant = 0
        owner.updateCommands()
    }

    private func send(_ type: String, _ current: Session, _ payload: JSON = [:]) {
        var command = payload
        command["type"] = type
        command["sceneId"] = current.scene.scene
        command["revision"] = current.scene.revision
        command["job"] = current.job
        owner.viewer.send(command)
    }

    func receive(_ type: String, _ message: JSON) {
        guard let current = session, current.scene == owner.previewIdentity,
              message["sceneId"] as? String == current.scene.scene,
              message["revision"] as? Int == current.scene.revision,
              message["job"] as? String == current.job else { return }
        if type == "growthError" {
            close()
            owner.showError(AppFailure(message: localized("无法显示城市生长回放，已返回普通地图。") +
                "\n" + textValue(message["message"])))
            return
        }
        guard let stage = message["stage"] as? Int else { return }
        if type == "growthReady", !ready, stage == 100 {
            ready = true
        } else {
            guard type == "growthPresented", stage == pendingStage else { return }
            pendingStage = nil
        }
        presentedStage = stage
        refreshLabels()
        if type == "growthReady" { owner.window.makeFirstResponder(slider) }
        presentStage()
    }

    private func presentStage() {
        guard let current = session, ready, pendingStage == nil, slider.integerValue != presentedStage else { return }
        pendingStage = slider.integerValue
        send("seekGrowth", current, ["stage":slider.integerValue])
        refreshLabels()
    }

    @objc func sliderChanged() {
        pausePlayback(reset: true)
        slider.integerValue = Int(slider.doubleValue.rounded())
        presentStage()
        refreshLabels()
    }

    func togglePlayback() {
        guard ready else { return }
        if timer != nil {
            pausePlayback()
        } else {
            if elapsed == 0 { slider.integerValue = playback.start }
            presentStage()
            let clock = Timer(timeInterval: 0.04, target: self, selector: #selector(tick), userInfo: nil, repeats: true)
            timer = clock
            RunLoop.main.add(clock, forMode: .common)
        }
        refreshLabels()
    }

    @objc private func tick() {
        guard ready else { return }
        let now = ProcessInfo.processInfo.systemUptime
        if startedAt == nil {
            guard pendingStage == nil, slider.integerValue == presentedStage else { return }
            startedAt = now
        }
        slider.integerValue = playback.stage(at: elapsed + now - (startedAt ?? now))
        if slider.integerValue == playback.end { pausePlayback(reset: true) }
        presentStage()
        refreshLabels()
    }

    private func pausePlayback(reset: Bool = false) {
        if let startedAt { elapsed += ProcessInfo.processInfo.systemUptime - startedAt }
        if reset { elapsed = 0 }
        startedAt = nil
        timer?.invalidate()
        timer = nil
    }

    func refreshLabels() {
        guard isActive else { return }
        slider.setAccessibilityLabel(localized("城市生长"))
        slider.toolTip = localized("按现存建筑、道路和轨道的相对建造顺序回放")
        let playing = timer != nil
        let playTitle = localized(playing ? "暂停" : "播放")
        play.image = symbol(playing ? "pause.fill" : "play.fill", size: 12)
        play.title = playTitle
        settings.title = localized("播放设置")
        output.title = localized("导出")
        dismiss.title = localized(ready ? "关闭" : "取消")
        for button in [play, settings, dismiss] {
            button.toolTip = button.title
            button.setAccessibilityLabel(button.title)
        }
        for item in [play, slider, settings, output] { item.isHidden = !ready }
        progress.isHidden = ready
        progress.doubleValue = Double(preparedPercent)
        output.isEnabled = canExport
        for button in owner.commandButtons where button.identifier?.rawValue == "导出…" {
            button.isEnabled = canExport
        }
        if ready {
            let stage = slider.integerValue == 100 ? localized("现状") : "\(slider.integerValue)%"
            status.stringValue = stage + (pendingStage == nil ? "" : " …")
        } else {
            status.stringValue = localized(preparationText)
        }
        let limits = localized("按建造顺序逐步显示现存建筑、道路和轨道。改建道路按导出时的样子显示，地形和水体始终使用导出时的状态。无法还原拆除、改建过程或游戏日期。二代建筑的出现顺序根据当前接入道路估算。")
        detail.stringValue = limits
        detail.toolTip = limits
    }

    func export() {
        guard canExport else { return }
        owner.presentExport(format: "PNG", exportContext: "normal",
                            growth: GrowthExport(stage: presentedStage, playback: playback))
    }

    private func editPlayback() {
        guard let current = session, ready else { return }
        pausePlayback()
        refreshLabels()
        let alert = NSAlert()
        alert.messageText = localized("播放设置")
        alert.addButton(withTitle: localized("保存"))
        alert.addButton(withTitle: localized("取消"))
        let start = NSTextField(string: NumberFormatter.localizedString(from: NSNumber(value: playback.start), number: .decimal))
        let end = NSTextField(string: NumberFormatter.localizedString(from: NSNumber(value: playback.end), number: .decimal))
        let seconds = NSTextField(string: NumberFormatter.localizedString(from: NSNumber(value: Double(playback.durationMs) / 1000), number: .decimal))
        let fields = settingsGrid([("开始进度（%）", start), ("结束进度（%）", end), ("时长（秒）", seconds)])
        for control in [start, end, seconds] { control.widthAnchor.constraint(equalToConstant: 70).isActive = true }
        fields.frame.size = fields.fittingSize
        alert.accessoryView = fields
        alert.beginSheetModal(for: owner.window) { [weak self] response in
            guard let self, self.session == current, response == .alertFirstButtonReturn else { return }
            let formatter = NumberFormatter()
            formatter.numberStyle = .decimal
            func number(_ input: String) -> Double {
                formatter.number(from: input)?.doubleValue ?? .nan
            }
            guard let selection = GrowthPlayback(start: number(start.stringValue), end: number(end.stringValue),
                                                 seconds: number(seconds.stringValue)) else {
                self.owner.showStatus(localized("进度须为 0–100 的整数，且开始小于结束。时长须为 0.5–60 秒，最多一位小数。"))
                return
            }
            self.playback = selection
            self.pausePlayback(reset: true)
        }
    }
}
