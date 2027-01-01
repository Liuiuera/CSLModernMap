import AppKit

@MainActor final class PngPoiSettings {
    let window = EditorWindow("地点显示", width: 520, height: 610)
    private let editor: PoiPolicyForm
    var form: FormView { editor.form }
    private let status = NSTextField(wrappingLabelWithString: "")
    private weak var parent: NSWindow?
    private let save: (JSON) async throws -> Void
    private lazy var applyButton = ActionButton("应用") { [weak self] in self?.apply() }
    private lazy var cancelButton = ActionButton("取消") { [weak self] in self?.end(.cancel) }
    private lazy var resetButton = ActionButton("恢复默认") { [weak self] in
        guard let self else { return }
        self.editor.reset()
        self.status.stringValue = ""
    }

    init(profile: JSON, defaults: JSON, draft: Bool, save: @escaping (JSON) async throws -> Void) {
        self.editor = PoiPolicyForm(profile:profile, defaults:defaults, scope:draft ? .draft : .png)
        self.save = save
    }

    func show(in parent: NSWindow, completion: @escaping () -> Void) {
        self.parent = parent
        window.standardWindowButton(.closeButton)?.isHidden = true
        window.standardWindowButton(.miniaturizeButton)?.isHidden = true
        status.font = .systemFont(ofSize: 12)
        status.textColor = .systemRed
        let buttons = row([resetButton, NSView(), cancelButton, applyButton])
        let layout = column([form, status, buttons], gap: 8)
        for child in [form, status, buttons] {
            child.widthAnchor.constraint(equalTo: layout.widthAnchor).isActive = true
        }
        pin(layout, in: window.surface, inset: 12)
        applyButton.keyEquivalent = "\r"
        cancelButton.keyEquivalent = "\u{1b}"
        parent.beginSheet(window) { [window] _ in
            window.orderOut(nil)
            completion()
        }
    }

    private func end(_ response: NSApplication.ModalResponse) {
        guard !window.saving else { return }
        parent?.endSheet(window, returnCode: response)
    }

    private func apply() {
        guard !window.saving else { return }
        do {
            let changes = try editor.changes()
            guard !changes.isEmpty else { end(.OK); return }
            setSaving(true)
            Task { [self] in
                do {
                    try await save(changes)
                    setSaving(false)
                    end(.OK)
                } catch {
                    setSaving(false)
                    status.stringValue = error.localizedDescription
                }
            }
        } catch {
            status.stringValue = error.localizedDescription
        }
    }

    private func setSaving(_ saving: Bool) {
        window.saving = saving
        for button in [applyButton, cancelButton, resetButton] { button.isEnabled = !saving }
        editor.setSaving(saving)
    }

}

@MainActor final class PoiPolicyForm {
    enum Scope { case png, draft, preview }
    let form = FormView()
    let scope: Scope
    private var saving = false
    private let original: JSON
    private let defaults: JSON
    private var profile: JSON
    private var fields: [(path: [String], control: FieldControl)] = []

    init(profile: JSON, defaults: JSON, scope: Scope) {
        self.original = profile
        self.profile = profile
        self.defaults = defaults
        self.scope = scope
        rebuild()
    }

    func reset() {
        profile = defaults
        rebuild()
    }

    func setSaving(_ value: Bool) {
        saving = value
        for (_, control) in fields { control.refresh(enabled: !saving, synchronize: false) }
    }

    func changes() throws -> JSON {
        for (path, control) in fields where (control.view as? NSControl)?.isEnabled == true {
            if let value = try control.pendingInputValue() {
                profile = object(replacingPath(profile, path, value))
            }
        }
        return try fields.reduce(into: JSON()) { changes, entry in
            let path = entry.path
            if let value = pathValue(profile, path), let baseline = pathValue(original, path),
               try jsonString(value) != jsonString(baseline) {
                changes[path.joined(separator: ".")] = value
            }
        }
    }

    func rebuild() {
        form.reset()
        fields.removeAll()
        let hint: String
        switch scope {
        case .preview: hint = "用于当前视图的交互预览、兼容图片预览和 HTML 地图。PNG 的地点显示在导出窗口中设置。"
        case .png: hint = "用于此地图视图的 PNG 导出。新草图会继承这里的设置。"
        case .draft: hint = "应用后重新排版当前草图。"
        }
        let description = NSTextField(wrappingLabelWithString:localized(hint))
        description.font = .systemFont(ofSize:12); description.textColor = .secondaryLabelColor
        form.add(description)
        let toggle: JSON = ["kind": "toggle"]
        let distance: JSON = ["kind": "number", "low": 0, "high": 500]
        form.section("地点显示", key: "png.poi.display")
        add("density_enabled", "密度控制", toggle)
        let tiers = [("extremely_sparse", "极稀疏"), ("very_sparse", "很稀疏"), ("sparse", "稀疏"),
                     ("standard", "标准"), ("dense", "密集"), ("very_dense", "很密集"), ("extremely_dense", "极密集")]
        add("density_tier", "内容密度", ["kind": "choice", "choices": tiers.map { ["value": $0.0, "label": $0.1] }],
            when: { $0["density_enabled"] as? Bool == true })
        add("overlap_avoidance", "避免重叠", toggle)
        if scope == .preview {
            add("children_min_zoom", "内部设施显示阈值", ["kind":"number","low":0,"high":2])
        } else {
            add("png_internal_buildings", "PNG 显示功能区内部建筑图标", toggle)
        }

        form.section("合并兴趣点", key: "png.poi.merge", expanded: false)
        add("merge_enabled", "合并兴趣点", toggle)
        let groups = [("transit", "交通"), ("ordinary", "普通建筑"), ("facility", "设施"), ("area", "功能区")]
        for (group, title) in groups {
            add("groups.\(group).merge_enabled", title, toggle, when: { $0["merge_enabled"] as? Bool == true })
            guard group != "facility" else { continue }
            add("groups.\(group).distance_m", "合并距离（米）", distance, when: {
                $0["merge_enabled"] as? Bool == true
                    && pathValue($0, ["groups", group, "merge_enabled"]) as? Bool == true
            })
        }
        let preview = scope == .preview
        add("allow_different_station_names", "允许不同站名合并", toggle, when: {
            (!preview && pathValue($0, ["distance_filters", "transit", "distance_filter_enabled"]) as? Bool == true)
                || ($0["merge_enabled"] as? Bool == true
                    && pathValue($0, ["groups", "transit", "merge_enabled"]) as? Bool == true)
        })

        guard !preview else { return }
        form.section("相近同类图标只显示一个", key: "png.poi.distance", expanded: false)
        for (group, title) in groups where group != "area" {
            let enabled = "distance_filters.\(group).distance_filter_enabled"
            add(enabled, title, toggle)
            add("distance_filters.\(group).distance_m", "筛选半径（米）", distance, when: {
                pathValue($0, enabled.components(separatedBy: ".")) as? Bool == true
            })
        }
    }

    private func add(_ key: String, _ title: String, _ schema: JSON, when enabled: ((JSON) -> Bool)? = nil) {
        let path = key.components(separatedBy: ".")
        guard let value = pathValue(profile, path) else { return }
        let control = form.field(title, schema, value) { [weak self] value in
            guard let self else { return }
            self.profile = object(replacingPath(self.profile, path, value))
            for (_, field) in self.fields { field.refresh(enabled: !self.saving, synchronize: false) }
        }
        control.view.identifier = NSUserInterfaceItemIdentifier(key)
        control.readValue = { [weak self] in self.flatMap { pathValue($0.profile, path) } }
        control.enabledWhen = { [weak self] in self.map { enabled?($0.profile) ?? true } ?? false }
        control.refresh(enabled: true)
        fields.append((path, control))
    }
}
