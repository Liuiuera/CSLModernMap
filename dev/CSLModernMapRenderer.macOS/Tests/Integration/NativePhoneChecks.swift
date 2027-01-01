import AppKit
import Darwin

private final class OccupiedPhonePort {
    private var descriptor: Int32
    init(address: String, port: UInt16) throws {
        descriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard descriptor >= 0 else { throw AppFailure(message: "Could not create port fixture") }
        var reuse: Int32 = 1
        guard setsockopt(descriptor, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size)) == 0 else {
            Darwin.close(descriptor)
            throw AppFailure(message: "Could not configure port fixture")
        }
        var target = sockaddr_in()
        target.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        target.sin_family = sa_family_t(AF_INET)
        target.sin_port = port.bigEndian
        guard inet_pton(AF_INET, address, &target.sin_addr) == 1,
              withUnsafePointer(to: &target, { pointer in
                  pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                      bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
                  }
              }), listen(descriptor, 1) == 0 else {
            Darwin.close(descriptor)
            throw AppFailure(message: "Could not occupy test port " + String(port))
        }
    }
    func release() {
        guard descriptor >= 0 else { return }
        Darwin.close(descriptor)
        descriptor = -1
    }
    deinit { release() }
}

@MainActor extension NativeSmoke {
    func inspectPhoneSharing() async throws {
        let environment = ProcessInfo.processInfo.environment
        let address = environment["CSLMM_TEST_PHONE_ADDRESS"] ?? "127.0.0.1"
        let network = PhoneNetwork.available().first { $0.address == address }
            ?? PhoneNetwork(address: address, prefix: 8, name: "loopback")
        let client = URLSession(configuration: .ephemeral)
        defer { client.invalidateAndCancel() }

        func show() throws -> PhoneShare {
            owner.showPhoneShare(networks: [network])
            guard let share = owner.phoneShare else { throw AppFailure(message: "Missing phone window") }
            return share
        }
        func close(_ share: PhoneShare) async throws {
            share.window.close()
            try await awaitSettings("Phone share did not close") { self.owner.phoneShare == nil }
            let status = try await owner.engine.request("phoneShareStatus")
            try requireLayout(status["state"] as? String == "cancelled", "Phone service stops on close")
        }
        func endpoint(_ share: PhoneShare, port: Int) throws -> URL {
            guard let install = share.installURL, install.port == port, share.qr.image != nil,
                  share.manualAddress.stringValue.contains(address + ":" + String(port)) else {
                throw AppFailure(message: "Missing install QR or actual connection address. " + share.status.stringValue)
            }
            return install.deletingLastPathComponent()
        }

        func capture(_ share: PhoneShare, _ name: String, views: [NSView]) async throws {
            guard let content = share.window.contentView else { throw AppFailure(message: "Missing phone content") }
            content.layoutSubtreeIfNeeded()
            for view in views {
                let rect = view.convert(view.bounds, to: content)
                try requireLayout(!view.isHiddenOrHasHiddenAncestor && !rect.isEmpty &&
                                  content.bounds.insetBy(dx: 8, dy: 8).contains(rect),
                                  "Phone control fits in \(name): \(view)")
            }
            try await Task.sleep(nanoseconds: 150_000_000)
            share.window.displayIfNeeded()
            if let image = CGWindowListCreateImage(.null, .optionIncludingWindow, CGWindowID(share.window.windowNumber),
                                                  [.boundsIgnoreFraming, .bestResolution]) {
                try NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:])?
                    .write(to: output.appendingPathComponent("phone-" + name + ".png"))
            }
        }
        func button(_ id: String, in view: NSView?) -> NSButton? {
            guard let view else { return nil }
            if let button = view as? NSButton, button.identifier?.rawValue == id { return button }
            return view.subviews.lazy.compactMap { button(id, in: $0) }.first
        }

        let normal = try show()
        normal.window.appearance = NSAppearance(named: .aqua)
        try requireLayout(!normal.save.isEnabled && !normal.send.isEnabled, "Preparation disables conflicting actions")
        var addressShownBeforeCode = false
        try await awaitSettings("Primary phone map generation timed out", timeout: 120) {
            if !normal.manualAddress.isHiddenOrHasHiddenAncestor && normal.code.isHiddenOrHasHiddenAncestor {
                addressShownBeforeCode = true
            }
            return normal.send.isEnabled
        }
        try requireLayout(!addressShownBeforeCode, "Manual address stays hidden until the connection code is visible")
        _ = try endpoint(normal, port: 6868)
        try requireLayout(normal.code.stringValue.count == 6 && normal.code.isSelectable && normal.manualAddress.isSelectable,
                          "Primary port displays a selectable code and address")
        guard let install = button("安装 CMM", in: normal.window.contentView), install.isEnabled else {
            throw AppFailure(message: "Missing install button")
        }
        try await capture(normal, "waiting-light", views: [normal.status, install, normal.code, normal.manualAddress, normal.network, normal.save, normal.send])
        if let body = normal.window.contentView {
            let statusFrame = normal.status.convert(normal.status.bounds, to: body)
            let installFrame = install.convert(install.bounds, to: body)
            try requireLayout(installFrame.maxX >= body.bounds.maxX - 45 &&
                              abs(installFrame.midY - statusFrame.midY) < 4 && install.bezelColor != nil,
                              "Install is emphasized to the right of the connection status")
        }
        try requireLayout((normal.manualAddress.font?.pointSize ?? 0) < (normal.code.font?.pointSize ?? 0),
                          "Manual connection is visually secondary to the code")
        install.performClick(nil)
        try requireLayout(normal.code.isHiddenOrHasHiddenAncestor && install.isHiddenOrHasHiddenAncestor,
                          "Install page replaces the connection card")
        try await capture(normal, "install-light", views: [normal.qr, normal.save, normal.send])
        guard let back = button("返回发送", in: normal.window.contentView), !back.isHiddenOrHasHiddenAncestor else {
            throw AppFailure(message: "Missing return button")
        }
        back.performClick(nil)
        try requireLayout(normal.qr.isHiddenOrHasHiddenAncestor && !normal.code.isHiddenOrHasHiddenAncestor &&
                          !install.isHiddenOrHasHiddenAncestor, "Return restores connection details and install action")
        try await close(normal)
        checks.append("phone-primary-code-and-qr")

        let primary = try OccupiedPhonePort(address: address, port: 6868)
        defer { primary.release() }
        let reserve = try OccupiedPhonePort(address: address, port: 6869)
        defer { reserve.release() }
        let offline = try show()
        try await awaitSettings("Phone window did not offer offline save") { offline.save.isEnabled }
        try requireLayout(offline.installURL == nil && offline.status.stringValue.contains("6869"),
                          "Both occupied ports are reported")
        guard let offlineInstall = button("安装 CMM", in: offline.window.contentView), !offlineInstall.isEnabled else {
            throw AppFailure(message: "Install should be unavailable while both ports are occupied")
        }
        try await capture(offline, "ports-busy", views: [offline.status, offlineInstall, offline.save, offline.send])
        let local = output.appendingPathComponent("phone-offline.html")
        offline.saveHTML(to: local)
        try await awaitSettings("Offline phone export did not complete", timeout: 120) { offline.saved != nil || offline.save.isEnabled }
        try requireLayout(offline.saved == local && offline.reveal.isEnabled, "Phone HTML saved with both ports occupied")
        try requireLayout(try isSmoothPhoneMap(Data(contentsOf: local)), "Offline save contains smooth MVT")
        try requireLayout(offline.status.stringValue.contains("6869"), "Saving preserves the connection error")
        try await capture(offline, "saved", views: [offline.status, offline.save, offline.reveal])
        try await close(offline)
        checks.append("phone-both-ports-busy-save-and-reveal")
        reserve.release()

        let language = NativeStrings.language
        defer { NativeStrings.language = language }
        if let testLanguage = environment["CSLMM_TEST_PHONE_FALLBACK_LANGUAGE"] {
            NativeStrings.language = testLanguage
        }
        let fallback = try show()
        fallback.window.appearance = NSAppearance(named: .darkAqua)
        try await awaitSettings("Fallback phone map generation timed out", timeout: 120) { fallback.send.isEnabled }
        let base = try endpoint(fallback, port: 6869)
        try requireLayout(fallback.code.isHiddenOrHasHiddenAncestor && !fallback.manualAddress.isHiddenOrHasHiddenAncestor &&
                          (fallback.manualAddress.font?.pointSize ?? 0) > (normal.manualAddress.font?.pointSize ?? 0),
                          "Fallback emphasizes the manual address without showing a connection code")
        guard let fallbackInstall = button("安装 CMM", in: fallback.window.contentView), fallbackInstall.isEnabled else {
            throw AppFailure(message: "Missing install button on the backup port")
        }
        try await capture(fallback, "backup-dark", views: [fallback.status, fallbackInstall, fallback.manualAddress, fallback.network, fallback.save, fallback.send])
        checks.append("phone-window-layout-light-dark-and-install")
        let (guide, guideResponse) = try await client.data(from: base.appendingPathComponent("install"))
        try requireLayout((guideResponse as? HTTPURLResponse)?.statusCode == 200 &&
                          String(decoding: guide, as: UTF8.self).contains("/CMM.apk"), "Fallback installation guide")
        let (info, _) = try await client.data(from: base.appendingPathComponent("info"))
        let mapInfo = object(try JSONSerialization.jsonObject(with: info))
        try requireLayout(mapInfo["androidVersion"] as? String == "1.0" && mapInfo["iosVersion"] as? String == "1.0",
                          "Phone release metadata on fallback")
        if let path = environment["CSLMM_TEST_PHONE_APK"] {
            let (apk, response) = try await client.data(from: base.appendingPathComponent("CMM.apk"))
            try requireLayout((response as? HTTPURLResponse)?.statusCode == 200 &&
                              apk == Data(contentsOf: URL(fileURLWithPath: path)), "Signed APK served byte for byte")
            checks.append("phone-fallback-serves-signed-apk")
        }
        let (payload, response) = try await client.data(from: base.appendingPathComponent("map"))
        try requireLayout((response as? HTTPURLResponse)?.statusCode == 200 &&
                          isSmoothPhoneMap(payload), "Fallback downloads the smooth MVT map")
        try payload.write(to: output.appendingPathComponent("phone-fallback.html"))
        try await awaitSettings("Completed transfer is not reflected in the window") {
            fallback.status.stringValue == localized("地图已发出")
        }
        try await capture(fallback, "sent", views: [fallback.status, fallback.manualAddress, fallback.save])
        try await close(fallback)
        checks.append("phone-port-6869-manual-address-and-download")
    }

    private func isSmoothPhoneMap(_ payload: Data) -> Bool {
        let html = String(decoding: payload, as: UTF8.self)
        return html.contains("data-cmm-chunk=\"tile:0\"") && html.contains("\"htmlQuality\":\"smooth\"")
    }
}
