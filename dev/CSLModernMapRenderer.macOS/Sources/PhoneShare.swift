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
    private static let width: CGFloat = 552
    private static let inset: CGFloat = 24
    let window = EditorWindow("发送到手机", width: PhoneShare.width, height: 424)
    let network = NSPopUpButton()
    let qr = NSImageView()
    let code = label("", 32, .semibold)
    let status = NSTextField(wrappingLabelWithString: "")
    let manualAddress = NSTextField(wrappingLabelWithString: "")
    private let saveStatus = NSTextField(wrappingLabelWithString: "")
    private let city = NSTextField(wrappingLabelWithString: "")
    private let hint = NSTextField(wrappingLabelWithString: "")
    private let addressCaption = NSTextField(wrappingLabelWithString: "")
    private let installAddress = NSTextField(wrappingLabelWithString: "")
    private let statusIcon = NSImageView()
    private let connectionDetails = row([], gap: 18)
    private let codeGroup = column([], gap: 4)
    private weak var sharePage: NSStackView?
    private weak var installPage: NSStackView?
    private weak var content: NSStackView?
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
    private lazy var install = ActionButton("安装 CMM") { [weak self] in self?.showInstall(true, moveFocus: true) }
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
        window.styleMask.remove(.resizable)
        window.minSize = .zero
        window.isOpaque = true
        window.backgroundColor = .windowBackgroundColor
        window.contentView = NSView()

        network.setAccessibilityLabel(localized("局域网地址"))
        network.target = self
        network.action = #selector(networkChanged)
        network.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        saveStatus.isSelectable = true
        saveStatus.isHidden = true
        code.isSelectable = true
        code.font = .monospacedSystemFont(ofSize: 30, weight: .semibold)
        code.setAccessibilityLabel(localized("连接码"))
        manualAddress.isSelectable = true
        statusIcon.setAccessibilityElement(false)
        statusIcon.contentTintColor = .secondaryLabelColor
        statusIcon.widthAnchor.constraint(equalToConstant: 16).isActive = true
        statusIcon.heightAnchor.constraint(equalTo: statusIcon.widthAnchor).isActive = true
        progress.minValue = 0
        progress.maxValue = 100
        progress.controlSize = .small
        progress.isHidden = true

        let close = ActionButton("关闭") { [weak self] in self?.window.close() }
        close.keyEquivalent = "\u{1b}"
        let main = makeSharePage()
        let guide = makeInstallPage()
        let files = makeFileSection()
        let footer = row([back, NSView(), send, close], gap: 8)
        let content = column([main, guide, rule(), files, rule(), footer], gap: 16)
        fill(content.arrangedSubviews, in: content)
        window.contentView?.addSubview(content)
        if let surface = window.contentView {
            NSLayoutConstraint.activate([
                content.topAnchor.constraint(equalTo: surface.topAnchor, constant: Self.inset),
                content.leadingAnchor.constraint(equalTo: surface.leadingAnchor, constant: Self.inset),
                content.widthAnchor.constraint(equalToConstant: Self.width - 2 * Self.inset)
            ])
        }
        self.content = content
        installPage = guide
        sharePage = main
        manualAddress.isHidden = true
        code.isHidden = true
        updateConnectionDetails()
        showInstall(false)
        loadNetworks()
        updateButtons()
    }

    private lazy var back = ActionButton("返回发送") { [weak self] in self?.showInstall(false, moveFocus: true) }
    private var current: Bool { !closed && owner.epoch == epoch && owner.phoneShare === self }

    private func fill(_ views: [NSView], in stack: NSStackView) {
        for view in views { view.widthAnchor.constraint(equalTo: stack.widthAnchor).isActive = true }
    }

    private func style(_ field: NSTextField, width: CGFloat, size: CGFloat = 13,
                       weight: NSFont.Weight = .regular, color: NSColor = .secondaryLabelColor) {
        field.preferredMaxLayoutWidth = width
        field.font = .systemFont(ofSize: size, weight: weight)
        field.textColor = color
    }

    private func makeSharePage() -> NSStackView {
        let width = Self.width - 2 * Self.inset
        let instructions = NSTextField(wrappingLabelWithString: localized("让手机和电脑连接同一局域网，并保持此窗口打开。"))
        style(city, width: width - 44, size: 20, weight: .semibold, color: .labelColor)
        city.maximumNumberOfLines = 2
        city.lineBreakMode = .byTruncatingTail
        style(instructions, width: width - 44)
        let icon = NSImageView()
        icon.image = symbol("iphone", size: 28)
        icon.contentTintColor = .controlAccentColor
        icon.setAccessibilityElement(false)
        icon.widthAnchor.constraint(equalToConstant: 32).isActive = true
        icon.heightAnchor.constraint(equalTo: icon.widthAnchor).isActive = true
        let heading = column([city, instructions], gap: 3)
        fill([city, instructions], in: heading)
        let header = row([icon, heading], gap: 12)

        let cardInset: CGFloat = 14
        let cardWidth = width - 2 * cardInset
        install.bezelColor = .controlAccentColor
        install.setContentHuggingPriority(.required, for: .horizontal)
        install.setContentCompressionResistancePriority(.required, for: .horizontal)
        let headline = row([statusIcon, status, NSView(), install], gap: 8)
        let statusWidth = cardWidth - 16 - 3 * headline.spacing - ceil(install.fittingSize.width)
        style(status, width: statusWidth, size: 14, weight: .semibold, color: .labelColor)
        style(hint, width: cardWidth)
        let caption = label("连接码", 11, .medium, .secondaryLabelColor)
        codeGroup.addArrangedSubview(caption)
        codeGroup.addArrangedSubview(code)
        let codeWidth: CGFloat = 128
        let addressWidth = cardWidth - codeWidth - connectionDetails.spacing
        codeGroup.widthAnchor.constraint(equalToConstant: codeWidth).isActive = true
        style(addressCaption, width: addressWidth, size: 11, weight: .medium)
        let address = column([addressCaption, manualAddress], gap: 5)
        fill([addressCaption, manualAddress], in: address)
        manualAddress.preferredMaxLayoutWidth = addressWidth
        connectionDetails.alignment = .top
        connectionDetails.addArrangedSubview(codeGroup)
        connectionDetails.addArrangedSubview(address)
        let connection = column([headline, hint, progress, connectionDetails], gap: 8)
        connection.setCustomSpacing(13, after: hint)
        fill(connection.arrangedSubviews, in: connection)
        let card = NSBox()
        card.boxType = .custom
        card.borderWidth = 1
        card.cornerRadius = 10
        card.borderColor = .separatorColor
        card.fillColor = .controlBackgroundColor
        card.contentViewMargins = .zero
        let cardBody = NSView()
        card.contentView = cardBody
        pin(connection, in: cardBody, inset: cardInset)

        let networkRow = row([label("局域网地址", 12, .regular, .secondaryLabelColor), NSView(), network, refresh], gap: 8)
        let page = column([header, card, networkRow], gap: 14)
        fill(page.arrangedSubviews, in: page)
        return page
    }

    private func makeInstallPage() -> NSStackView {
        let width = Self.width - 2 * Self.inset
        let title = label("安装 CMM", 20, .semibold)
        let instructions = NSTextField(wrappingLabelWithString: localized("用手机相机扫码安装 CMM"))
        style(instructions, width: width)
        qr.imageScaling = .scaleProportionallyUpOrDown
        qr.setAccessibilityLabel(localized("用手机相机扫码安装 CMM"))
        qr.widthAnchor.constraint(equalToConstant: 168).isActive = true
        qr.heightAnchor.constraint(equalTo: qr.widthAnchor).isActive = true
        style(installAddress, width: width, size: 12)
        installAddress.font = .monospacedSystemFont(ofSize: 12, weight: .regular)
        installAddress.isSelectable = true
        installAddress.alignment = .center
        let header = column([title, instructions], gap: 3)
        fill([instructions], in: header)
        let centeredQR = row([NSView(), qr, NSView()], gap: 0)
        centeredQR.arrangedSubviews[0].widthAnchor.constraint(equalTo: centeredQR.arrangedSubviews[2].widthAnchor).isActive = true
        let page = column([header, centeredQR, installAddress], gap: 12)
        fill(page.arrangedSubviews, in: page)
        return page
    }

    private func makeFileSection() -> NSStackView {
        let width = Self.width - 2 * Self.inset
        let title = label("离线文件", 13, .semibold)
        let instructions = NSTextField(wrappingLabelWithString: localized("保存后，可用其他方式传到手机。"))
        style(instructions, width: width, size: 12)
        style(saveStatus, width: width, size: 12)
        saveStatus.lineBreakMode = .byCharWrapping
        let header = column([title, instructions], gap: 3)
        fill([instructions], in: header)
        let files = column([header, row([save, reveal], gap: 8), saveStatus], gap: 8)
        fill([header, saveStatus], in: files)
        return files
    }

    private func showInstall(_ visible: Bool, moveFocus: Bool = false) {
        sharePage?.isHidden = visible
        installPage?.isHidden = !visible
        back.isHidden = !visible
        fitWindow()
        window.recalculateKeyViewLoop()
        if moveFocus { window.makeFirstResponder(visible ? back : install) }
    }

    private func updateConnectionDetails() {
        codeGroup.isHidden = code.isHidden
        connectionDetails.isHidden = code.isHidden && manualAddress.isHidden
        hint.isHidden = hint.stringValue.isEmpty
    }

    private func fitWindow() {
        guard let content, let surface = window.contentView, window.attachedSheet == nil else { return }
        let height = ceil(content.fittingSize.height + 2 * Self.inset)
        guard height != surface.bounds.height else { return }
        let oldFrame = window.frame
        var frame = window.frameRect(forContentRect: NSRect(x: 0, y: 0, width: Self.width, height: height))
        frame.origin = NSPoint(x: oldFrame.minX, y: oldFrame.maxY - frame.height)
        if let screen = window.screen { frame = window.constrainFrameRect(frame, to: screen) }
        window.setFrame(frame, display: window.isVisible)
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
        hint.stringValue = ""
        updateConnectionDetails()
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
                let caption = fallback ? "备用地址（端口 6868 不可用）" : "手动连接地址"
                addressCaption.stringValue = localized(caption)
                manualAddress.setAccessibilityLabel(localized(caption))
                manualAddress.stringValue = address
                manualAddress.font = .monospacedSystemFont(ofSize: fallback ? 17 : 12,
                                                           weight: fallback ? .medium : .regular)
                manualAddress.textColor = fallback ? .labelColor : .secondaryLabelColor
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
        if !name.isEmpty && city.stringValue != name { city.stringValue = name }
        let connectionCode = fallback ? "" : textValue(state["code"])
        if code.stringValue != connectionCode { code.stringValue = connectionCode }
        code.isHidden = connectionCode.isEmpty
        manualAddress.isHidden = manualAddress.stringValue.isEmpty || (!fallback && connectionCode.isEmpty)
        switch textValue(state["state"]) {
        case "waiting":
            let instructions = localized(fallback ? "请在手机 CMM 中选择「手动输入电脑地址」。" : "在手机 CMM 中输入连接码，或选择这台电脑。")
            if hint.stringValue != instructions { hint.stringValue = instructions }
            stage("等待手机连接", icon: "wifi")
        case "sending":
            let sent = (state["bytes"] as? NSNumber)?.doubleValue ?? 0
            let total = (state["size"] as? NSNumber)?.doubleValue ?? 0
            stage("发送到手机", working: true, percent: total > 0 ? 100 * sent / total : nil)
        case "sent": stage("地图已发出", icon: "checkmark.circle.fill", tint: .systemGreen)
        case "failed": stage("传输中断，请在手机上重试", icon: "exclamationmark.circle", tint: .systemOrange)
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
        fitWindow()
    }

    private func stage(_ text: String, working: Bool = false, percent: Double? = nil,
                       icon: String = "exclamationmark.circle", tint: NSColor = .secondaryLabelColor) {
        let title = localized(text)
        if status.stringValue != title { status.stringValue = title }
        let symbolName = working ? "arrow.triangle.2.circlepath" : icon
        if statusIcon.identifier?.rawValue != symbolName {
            statusIcon.identifier = NSUserInterfaceItemIdentifier(symbolName)
            statusIcon.image = symbol(symbolName, size: 13)
        }
        statusIcon.contentTintColor = tint
        progress.isHidden = !working
        progress.isIndeterminate = percent == nil
        if working && percent == nil { progress.startAnimation(nil) }
        else { progress.stopAnimation(nil); progress.doubleValue = percent ?? 0 }
        updateConnectionDetails()
        fitWindow()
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
