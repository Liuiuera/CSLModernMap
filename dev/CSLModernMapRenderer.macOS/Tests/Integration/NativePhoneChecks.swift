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

        let normal = try show()
        try await awaitSettings("Primary phone map generation timed out", timeout: 120) { normal.send.isEnabled }
        _ = try endpoint(normal, port: 6868)
        try requireLayout(normal.code.stringValue.count == 6, "Primary port generates a connection code")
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
        let local = output.appendingPathComponent("phone-offline.html")
        offline.saveHTML(to: local)
        try await awaitSettings("Offline phone export did not complete", timeout: 120) { offline.saved != nil || offline.save.isEnabled }
        try requireLayout(offline.saved == local && offline.reveal.isEnabled, "Phone HTML saved with both ports occupied")
        try requireLayout(try isSmoothPhoneMap(Data(contentsOf: local)), "Offline save contains smooth MVT")
        try requireLayout(offline.status.stringValue.contains("6869"), "Saving preserves the connection error")
        try await close(offline)
        checks.append("phone-both-ports-busy-save-and-reveal")
        reserve.release()

        let fallback = try show()
        try await awaitSettings("Fallback phone map generation timed out", timeout: 120) { fallback.send.isEnabled }
        let base = try endpoint(fallback, port: 6869)
        try requireLayout(fallback.code.isHidden, "Fallback shows manual connection instead of the default-port code")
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
        try await close(fallback)
        checks.append("phone-port-6869-manual-address-and-download")
    }

    private func isSmoothPhoneMap(_ payload: Data) -> Bool {
        let html = String(decoding: payload, as: UTF8.self)
        return html.contains("data-cmm-chunk=\"tile:0\"") && html.contains("\"htmlQuality\":\"smooth\"")
    }
}
