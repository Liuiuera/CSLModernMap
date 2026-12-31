import AppKit
import Darwin
import UniformTypeIdentifiers

struct PhoneNetwork: Equatable {
    let address: String
    let prefix: Int
    let name: String

    static func available() -> [PhoneNetwork] {
        var first: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&first) == 0, let first else { return [] }
        defer { freeifaddrs(first) }
        var networks: [PhoneNetwork] = []
        for cursor in sequence(first: first, next: { $0.pointee.ifa_next }) {
            let item = cursor.pointee
            guard item.ifa_flags & UInt32(IFF_UP) != 0, item.ifa_flags & UInt32(IFF_POINTOPOINT) == 0,
                  let addr = item.ifa_addr, addr.pointee.sa_family == AF_INET,
                  let mask = item.ifa_netmask else { continue }
            let ip = addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr.s_addr.bigEndian }
            guard ip >> 24 == 10 || ip >> 20 == 0xac1 || ip >> 16 == 0xc0a8 else { continue }
            var host = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            guard getnameinfo(addr, socklen_t(addr.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0 else { continue }
            let prefix = mask.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr.s_addr.nonzeroBitCount }
            networks.append(PhoneNetwork(address: String(cString: host), prefix: prefix, name: String(cString: item.ifa_name)))
        }
        return networks.sorted { $0.name < $1.name }
    }
}

@MainActor final class PhoneShare: NSObject {
    unowned let owner: InterfaceController
    let window = EditorWindow("发送到手机", width: 500, height: 455)
    let network = NSPopUpButton()
    let qr = NSImageView()
    let code = label("", 32, .semibold)
    let status = NSTextField(wrappingLabelWithString: "")
    let manualAddress = NSTextField(wrappingLabelWithString: "")
    private let saveStatus = NSTextField(wrappingLabelWithString: "")
    private let city = label("", 18, .semibold)
    private let hint = NSTextField(wrappingLabelWithString: localized("让手机和电脑连接同一局域网，并保持此窗口打开。"))
    private let installAddress = label("", 12, .regular, .secondaryLabelColor)
    private let progress = NSProgressIndicator()
    private let epoch: Int
    private let sourcePath: String?
    private let testNetworks: [PhoneNetwork]?
    private var networks: [PhoneNetwork] = []
    private var requestID: String?
    private var saveDestination: URL?
    private var preparation: Task<Void, Never>?
    private var publishing: Task<Void, Never>?
    private var polling: Task<Void, Never>?
    private var hostOpen = false
    private var fallback = false
    private(set) var installURL: URL?
    private var prepared: URL?
    private(set) var closed = false
    private(set) var saved: URL?
    private lazy var install = ActionButton("安装 CMM") { [weak self] in self?.showInstall(true) }
    private lazy var refresh = ActionButton("刷新") { [weak self] in
        self?.loadNetworks()
        self?.prepare()
    }
    lazy var save = ActionButton("保存手机 HTML…") { [weak self] in self?.saveHTML() }
    lazy var reveal = ActionButton("打开文件所在目录") { [weak self] in
        if let saved = self?.saved { NSWorkspace.shared.activateFileViewerSelecting([saved]) }
    }
    lazy var send = ActionButton("重试") { [weak self] in self?.prepare() }

    init(owner: InterfaceController, sourcePath: String?, networks: [PhoneNetwork]?) {
        self.owner = owner
        epoch = owner.epoch
        self.sourcePath = sourcePath
        testNetworks = networks
        super.init()
        city.stringValue = textValue(object(owner.snapshot["cityInfo"])["name"])
        window.contentMinSize = NSSize(width: 450, height: 455)
        network.setAccessibilityLabel(localized("局域网地址"))
        network.target = self
        network.action = #selector(networkChanged)
        code.isSelectable = true
        code.font = .monospacedSystemFont(ofSize: 32, weight: .semibold)
        qr.imageScaling = .scaleProportionallyUpOrDown
        qr.setAccessibilityLabel(localized("用手机相机扫码安装 CMM"))
        qr.heightAnchor.constraint(equalToConstant: 168).isActive = true
        installAddress.isSelectable = true
        manualAddress.isSelectable = true
        saveStatus.isSelectable = true
        saveStatus.isHidden = true
        for field in [city, code, status, hint, installAddress, manualAddress] { field.alignment = .center }
        hint.textColor = .secondaryLabelColor
        progress.minValue = 0
        progress.maxValue = 100
        let close = ActionButton("关闭") { [weak self] in self?.window.close() }
        close.keyEquivalent = "\u{1b}"
        let back = ActionButton("返回发送") { [weak self] in self?.showInstall(false) }
        let main = column([city, code, status, hint, manualAddress, progress, row([label("局域网地址"), network, refresh])])
        let guide = column([label("用手机相机扫码安装 CMM"), qr, installAddress, back])
        for (column, views) in [(main, [city, code, status, hint, manualAddress, progress] as [NSView]), (guide, [qr, installAddress] as [NSView])] {
            for view in views { view.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true }
        }
        let actions = row([install, send, NSView(), close])
        let files = row([save, reveal, NSView()])
        let content = column([main, guide, NSView(), saveStatus, files, actions], gap: 14)
        for child in content.arrangedSubviews { child.widthAnchor.constraint(equalTo: content.widthAnchor).isActive = true }
        pin(content, in: window.surface, inset: 20)
        installPage = guide
        sharePage = main
        showInstall(false)
        loadNetworks()
        updateButtons()
    }

    private weak var sharePage: NSStackView?
    private weak var installPage: NSStackView?
    private var current: Bool { !closed && owner.epoch == epoch && owner.phoneShare === self }

    private func showInstall(_ visible: Bool) {
        sharePage?.isHidden = visible
        installPage?.isHidden = !visible
    }

    private func loadNetworks() {
        let selected = selectedNetwork
        networks = testNetworks ?? PhoneNetwork.available()
        network.removeAllItems()
        network.addItems(withTitles: networks.map { $0.name + " · " + $0.address })
        if let selected, let index = networks.firstIndex(of: selected) { network.selectItem(at: index) }
    }

    private var selectedNetwork: PhoneNetwork? {
        let index = network.indexOfSelectedItem
        return networks.indices.contains(index) ? networks[index] : nil
    }

    private func updateButtons() {
        let busy = preparation != nil || publishing != nil || requestID != nil
        network.isEnabled = !busy
        refresh.isEnabled = !busy
        send.isEnabled = !busy
        install.isEnabled = qr.image != nil
        save.isEnabled = !busy
        reveal.isEnabled = saved != nil
    }

    @objc private func networkChanged() { prepare() }

    func prepare() {
        guard current, requestID == nil, preparation == nil, publishing == nil else { return }
        polling?.cancel()
        code.stringValue = ""
        code.isHidden = true
        qr.image = nil
        installURL = nil
        installAddress.stringValue = ""
        manualAddress.isHidden = true
        hint.stringValue = localized("让手机和电脑连接同一局域网，并保持此窗口打开。")
        showInstall(false)
        stage("正在准备地图…", working: true)
        preparation = Task { [self] in
            defer { preparation = nil; updateButtons() }
            do {
                if hostOpen {
                    _ = try await owner.engine.request("stopPhoneShare")
                    hostOpen = false
                }
                try await owner.flushFieldWrites()
                guard current else { return }
                guard let selected = selectedNetwork else {
                    stage("请先连接局域网，再发送到手机。")
                    return
                }
                let reply = try await owner.engine.request("openPhoneShare", [
                    "address": selected.address, "prefix": selected.prefix, "documentEpoch": epoch
                ])
                hostOpen = true
                guard current else { return }
                installAddress.stringValue = textValue(reply["url"])
                installURL = URL(string: installAddress.stringValue)
                fallback = reply["fallback"] as? Bool == true
                let address = textValue(reply["address"])
                let text = fallback ? "端口 6868 不可用，已使用备用地址  {0}" : "手动连接地址  {0}"
                manualAddress.stringValue = localized(text).replacingOccurrences(of: "{0}", with: address)
                manualAddress.isHidden = address.isEmpty
                qr.image = Data(base64Encoded: textValue(reply["qr"])).flatMap(NSImage.init(data:))
                if let prepared { await publish(prepared); return }
                try await prepareHTML()
            } catch {
                if current {
                    requestID = nil
                    stage(error.localizedDescription)
                }
            }
        }
        updateButtons()
    }

    private func prepareHTML() async throws {
        let id = UUID().uuidString
        requestID = id
        htmlProgress("正在生成地图…")
        var params: JSON = ["context": "normal", "documentEpoch": epoch, "requestId": id]
        params["sourcePath"] = sourcePath
        let submitted = try await owner.engine.request("preparePhoneHtml", params)
        guard current, requestID == id else { return }
        if submitted["started"] as? Bool != true {
            throw AppFailure(message: "当前不能开始导出，请等待其他任务完成")
        }
    }

    func event(_ name: String, _ frame: JSON) {
        guard current, let requestID, frame["requestId"] as? String == requestID else { return }
        switch name {
        case "exportDone":
            self.requestID = nil
            let destination = saveDestination
            saveDestination = nil
            guard let path = frame["path"] as? String else {
                if destination == nil { stage("操作未完成") }
                else { showSaveStatus(localized("操作未完成")) }
                updateButtons()
                return
            }
            let file = URL(fileURLWithPath: path)
            prepared = file
            if let destination {
                finishSave(file, to: destination)
                updateButtons()
                return
            }
            publishing = Task { [self] in
                await publish(file)
                publishing = nil
                updateButtons()
            }
            updateButtons()
        case "error", "exportCancelled":
            self.requestID = nil
            let text = name == "error" ? AppFailure(payload: frame).localizedDescription : localized("导出已取消")
            if saveDestination == nil { stage(text) }
            else { showSaveStatus(text) }
            saveDestination = nil
            updateButtons()
        case "phonePacking": htmlProgress("正在打包地图…")
        case "progress": htmlProgress(textValue(frame["message"]))
        default: break
        }
    }

    private func publish(_ file: URL) async {
        guard current else { return }
        do {
            let state = try await owner.engine.request("startPhoneShare", ["path": file.path, "documentEpoch": epoch])
            guard current else { return }
            apply(state)
            polling = Task { [weak self] in
                while !Task.isCancelled {
                    do {
                        try await Task.sleep(nanoseconds: 500_000_000)
                        guard let self, current else { return }
                        let state = try await owner.engine.request("phoneShareStatus")
                        guard current, !Task.isCancelled else { return }
                        apply(state)
                    } catch {
                        if let self, current, !Task.isCancelled { stage(error.localizedDescription) }
                        return
                    }
                }
            }
        } catch {
            if current {
                prepared = nil
                stage(error.localizedDescription)
            }
        }
    }

    private func apply(_ state: JSON) {
        let name = textValue(state["city"])
        if !name.isEmpty { city.stringValue = name }
        code.stringValue = fallback ? "" : textValue(state["code"])
        code.isHidden = code.stringValue.isEmpty
        switch textValue(state["state"]) {
        case "waiting":
            stage("等待手机连接")
            hint.stringValue = localized(fallback ? "请在手机 CMM 中选择「手动输入电脑地址」。" : "在手机 CMM 中输入连接码，或选择这台电脑。")
        case "sending":
            let sent = (state["bytes"] as? NSNumber)?.doubleValue ?? 0
            let total = (state["size"] as? NSNumber)?.doubleValue ?? 0
            stage("发送到手机", working: true, percent: total > 0 ? 100 * sent / total : nil)
        case "sent": stage("地图已发出")
        case "failed": stage("传输中断，请在手机上重试")
        default: break
        }
    }

    private func htmlProgress(_ text: String) {
        if saveDestination == nil { stage(text, working: true) }
        else { showSaveStatus(localized(text)) }
    }

    private func showSaveStatus(_ text: String) {
        saveStatus.stringValue = text
        saveStatus.isHidden = text.isEmpty
    }

    private func stage(_ text: String, working: Bool = false, percent: Double? = nil) {
        status.stringValue = localized(text)
        progress.isHidden = !working
        progress.isIndeterminate = percent == nil
        if working && percent == nil { progress.startAnimation(nil) }
        else { progress.stopAnimation(nil); progress.doubleValue = percent ?? 0 }
    }

    private func saveHTML() {
        guard save.isEnabled, window.attachedSheet == nil else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.html]
        panel.nameFieldStringValue = ExportNaming.filename(city: city.stringValue, context: "map", format: "HTML")
        panel.beginSheetModal(for: window) { [weak self] reply in
            guard let self, current, reply == .OK, let destination = panel.url else { return }
            saveHTML(to: destination)
        }
    }

    func saveHTML(to destination: URL) {
        guard current, save.isEnabled else { return }
        if let prepared {
            finishSave(prepared, to: destination)
            updateButtons()
            return
        }
        preparation = Task { [self] in
            defer { preparation = nil; updateButtons() }
            do {
                try await owner.flushFieldWrites()
                guard current else { return }
                saveDestination = destination
                try await prepareHTML()
            } catch {
                guard current else { return }
                requestID = nil
                saveDestination = nil
                showSaveStatus(error.localizedDescription)
            }
        }
        updateButtons()
    }

    private func finishSave(_ source: URL, to destination: URL) {
        do {
            try saveFile(source, to: destination)
            saved = destination
            showSaveStatus(destination.path)
        } catch { showSaveStatus(error.localizedDescription) }
    }

    private func saveFile(_ source: URL, to destination: URL) throws {
        let files = FileManager.default
        let temporary = destination.deletingLastPathComponent().appendingPathComponent(".cmm-" + UUID().uuidString)
        defer { try? files.removeItem(at: temporary) }
        try files.copyItem(at: source, to: temporary)
        if files.fileExists(atPath: destination.path) {
            _ = try files.replaceItemAt(destination, withItemAt: temporary)
        } else {
            try files.moveItem(at: temporary, to: destination)
        }
    }

    func stop() {
        closed = true
        polling?.cancel()
        let pending = preparation
        let transfer = publishing
        let id = requestID
        Task { [self] in
            if let id { _ = try? await owner.engine.request("cancel", ["exportRequestId": id]) }
            await pending?.value
            await transfer?.value
            if hostOpen { _ = try? await owner.engine.request("stopPhoneShare") }
            if owner.phoneShare === self { owner.phoneShare = nil }
        }
    }
}

extension InterfaceController {
    func showPhoneShare(sourcePath: String? = nil, networks: [PhoneNetwork]? = nil) {
        phoneTip?.close()
        if let phoneShare {
            if !phoneShare.closed { phoneShare.window.makeKeyAndOrderFront(nil) }
            return
        }
        let share = PhoneShare(owner: self, sourcePath: sourcePath, networks: networks)
        phoneShare = share
        registerPanel(share.window) { [weak share] _ in share?.stop() }
        share.window.center()
        share.window.makeKeyAndOrderFront(nil)
        share.prepare()
    }

    func showPhoneTipIfNeeded() {
        guard !phoneTipShown, phoneTip == nil, page == 0, context == "map",
              mapPlaceholder.state == .ready, window.isKeyWindow, window.attachedSheet == nil,
              !draftWorkflowOpen, !draftSettingsOpen, phoneShare == nil,
              let button = commandButtons.first(where: { $0.identifier?.rawValue == "发送到手机" }),
              button.isEnabled, button.window != nil, !button.visibleRect.isEmpty else { return }
        let popover = NSPopover()
        popover.behavior = .transient
        let controller = NSViewController()
        controller.view = NSView(frame: NSRect(x: 0, y: 0, width: 270, height: 82))
        pin(column([label("尝试导出到手机", 15, .semibold), ActionButton("发送到手机") { [weak self] in
            self?.execute("发送到手机")
        }]), in: controller.view, inset: 14)
        popover.contentViewController = controller
        phoneTipShown = true
        phoneTip = popover
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .maxY)
    }
}
