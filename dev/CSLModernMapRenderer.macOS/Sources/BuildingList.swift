import AppKit

@MainActor final class BuildingList: NSObject, NSTableViewDataSource, NSTableViewDelegate, NSSearchFieldDelegate {
    unowned let owner: InterfaceController
    let epoch: Int
    let window = EditorWindow("城市概览与建筑列表", width:980, height:640)
    let search = NSSearchField()
    let category = NSPopUpButton()
    let gameNames = NSButton(checkboxWithTitle:localized("使用游戏内名称"),target:nil,action:nil)
    let sort = NSPopUpButton()
    let count = label("", 12, .regular, .secondaryLabelColor)
    let outside = label("所选建筑不在当前筛选结果中。", 12, .medium, .systemOrange)
    let details = FormView()
    private var roots: [Int:Int] = [:]
    private var selectedID: Int?
    let table = NSTableView()
    let icons = NSCache<NSURL, NSImage>()
    var rows: [JSON] = []
    var visible: [JSON] = []
    private var selectionGeneration = 0
    private var categoryGeneration = 0
    private var catalogGeneration = 0
    private var syncing = false

    init(owner: InterfaceController) {
        self.owner = owner; epoch = owner.epoch
        super.init()
        let stats = object(owner.snapshot["stats"])
        let overview = String(format: localized("建筑 %@ 栋　道路 %.1f km　公交线路 %.1f km　建成区 %.2f km²"),
            textValue(stats["buildings"]), (stats["roadMeters"] as? Double ?? 0)/1000,
            (stats["transitMeters"] as? Double ?? 0)/1000, (stats["builtArea"] as? Double ?? 0)/1_000_000)
        search.placeholderString = localized("搜索建筑名称"); search.delegate = self
        category.target = self; category.action = #selector(categoryChanged)
        gameNames.state = object(owner.snapshot["fields"])["poi.game_names"] as? Bool == true ? .on:.off
        gameNames.target = self; gameNames.action = #selector(reload)
        sort.addItems(withTitles:["名称：升序","名称：降序","类别：升序","类别：降序","ID：升序","ID：降序"].map(localized))
        sort.setAccessibilityLabel(localized("排序"))
        sort.target = self; sort.action = #selector(sortChanged)
        for (key,title,width) in [("name","建筑名称",310),("categoryName","建筑类别",150),("id","ID",90)] {
            let col = NSTableColumn(identifier:NSUserInterfaceItemIdentifier(key))
            col.title = localized(title); col.width = CGFloat(width); table.addTableColumn(col)
        }
        table.dataSource = self; table.delegate = self; table.usesAlternatingRowBackgroundColors = true
        let scroll = NSScrollView(); scroll.hasVerticalScroller = true; scroll.documentView = table
        scroll.hasHorizontalScroller = true
        window.contentMinSize = NSSize(width:800, height:460)
        let clear = ActionButton("清除筛选") { [weak self] in self?.clearFilters() }
        let filters = row([search,category,sort,gameNames,clear])
        search.setContentHuggingPriority(.defaultLow, for:.horizontal)
        category.widthAnchor.constraint(lessThanOrEqualToConstant:220).isActive = true
        let body = row([scroll,details])
        for view in [scroll,details] { view.heightAnchor.constraint(equalTo:body.heightAnchor).isActive = true }
        details.widthAnchor.constraint(equalTo:body.widthAnchor, multiplier:0.36).isActive = true
        outside.isHidden = true
        count.stringValue = localized("加载中…")
        showHint()
        let layout = column([label(overview),filters,row([count,outside,NSView()]),body])
        for view in layout.arrangedSubviews { view.widthAnchor.constraint(equalTo: layout.widthAnchor).isActive = true }
        let base = window.surface; pin(layout,in:base,inset:12)
    }

    @objc func reload() {
        catalogGeneration += 1; selectionGeneration += 1
        let generation = catalogGeneration
        owner.run { [self] in
            let catalog = try await owner.engine.request("getBuildingCatalog", ["documentEpoch":epoch,"useGameNames":gameNames.state == .on])
            guard owner.epoch == epoch, owner.buildingList === self, generation == catalogGeneration else { return }
            let previous = category.selectedItem?.representedObject as? String
            rows = array(catalog["items"])
            roots.removeAll()
            var groups: [String:(name:String, count:Int)] = [:]
            for item in rows {
                let key = textValue(item["category"])
                groups[key, default:(textValue(item["categoryName"]),0)].count += 1
                for member in item["memberIds"] as? [Int] ?? [] { roots[member] = item["id"] as? Int }
            }
            category.removeAllItems(); category.addItem(withTitle:localized("全部类别"))
            for (key,group) in groups.sorted(by: { $0.value.name.localizedStandardCompare($1.value.name) == .orderedAscending }) {
                let item = NSMenuItem(title:"\(group.name) (\(group.count))", action:nil, keyEquivalent:"")
                item.representedObject = key; category.menu?.addItem(item)
                if key == previous { category.select(item) }
            }
            sortChanged()
            highlightCategory()
            synchronize(owner.selectedObject ?? [:])
        }
    }

    @objc func sortChanged() {
        let order = sort.indexOfSelectedItem
        let descending = order % 2 == 1
        rows.sort { lhs, rhs in
            let a = lhs["id"] as? Int ?? 0, b = rhs["id"] as? Int ?? 0
            if order >= 4 { return descending ? a > b : a < b }
            if order >= 2 {
                let category = textValue(lhs["categoryName"]).localizedStandardCompare(textValue(rhs["categoryName"]))
                if category != .orderedSame { return category == (descending ? .orderedDescending : .orderedAscending) }
            }
            let name = textValue(lhs["name"]).localizedStandardCompare(textValue(rhs["name"]))
            if name == .orderedSame { return a < b }
            return name == (order == 1 ? .orderedDescending : .orderedAscending)
        }
        filter()
    }

    func clearFilters() {
        search.stringValue = ""; category.selectItem(at:0); categoryChanged()
    }

    func filter() {
        let key = category.selectedItem?.representedObject as? String
        let query = search.stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
        visible = rows.filter { row in
            (key == nil || row["category"] as? String == key) &&
            (query.isEmpty || textValue(row["name"]).localizedCaseInsensitiveContains(query) ||
                (row["memberNames"] as? [String:String])?.values.contains { $0.localizedCaseInsensitiveContains(query) } == true)
        }
        count.stringValue = visible.isEmpty ? localized("没有符合条件的建筑") :
            localized("显示 {0:N0} / {1:N0} 栋建筑（组合建筑合并计数）")
                .replacingOccurrences(of:"{0:N0}",with:visible.count.formatted())
                .replacingOccurrences(of:"{1:N0}",with:rows.count.formatted())
        syncRow(reload:true)
    }

    private func syncRow(reload: Bool = false) {
        syncing = true
        defer { syncing = false }
        if reload { table.reloadData() }
        let index = selectedID.flatMap { id in visible.firstIndex { $0["id"] as? Int == id } }
        outside.isHidden = selectedID == nil || index != nil
        guard let index else { table.deselectAll(nil); return }
        table.selectRowIndexes(IndexSet(integer:index), byExtendingSelection:false)
        table.scrollRowToVisible(index)
    }

    @objc func categoryChanged() {
        filter(); highlightCategory()
    }
    private func highlightCategory() {
        categoryGeneration += 1
        let generation = categoryGeneration
        owner.viewer.send(["type":"setBuildingHighlight"])
        guard let key = category.selectedItem?.representedObject as? String else { return }
        owner.run { [self] in
            let geo = try await owner.engine.request("getBuildingHighlight", ["documentEpoch":epoch,"category":key])
            guard generation == categoryGeneration, owner.buildingList === self, epoch == owner.epoch else { return }
            owner.viewer.send(["type":"setBuildingHighlight","data":geo,"sceneId":owner.sceneID,"revision":owner.revision])
        }
    }
    func controlTextDidChange(_ obj: Notification) { filter() }
    func numberOfRows(in tableView: NSTableView) -> Int { visible.count }
    func tableView(_ tableView: NSTableView, viewFor tableColumn: NSTableColumn?, row: Int) -> NSView? {
        guard let key = tableColumn?.identifier, visible.indices.contains(row) else { return nil }
        let field = tableView.makeView(withIdentifier:key, owner:self) as? NSTextField ?? NSTextField(labelWithString:"")
        field.identifier = key
        let item = visible[row]
        let title = key.rawValue == "name" ? displayName(item) : textValue(item[key.rawValue])
        field.stringValue = title
        if key.rawValue == "name", let url = URL(string:textValue(item["iconPath"])), url.isFileURL {
            let icon = icons.object(forKey:url as NSURL) ?? NSImage(contentsOf:url)
            if let icon = icon {
                icons.setObject(icon, forKey:url as NSURL)
                let attachment = NSTextAttachment()
                attachment.image = icon
                attachment.bounds = NSRect(x:0,y:-2,width:16,height:16)
                let text = NSMutableAttributedString(attachment:attachment)
                text.append(NSAttributedString(string:" " + title))
                field.attributedStringValue = text
            }
        }
        return field
    }
    private func displayName(_ item: JSON) -> String {
        let name = textValue(item["name"])
        return name.isEmpty ? localized("未命名建筑") : name
    }

    func synchronize(_ selection: JSON) {
        let id = (object(selection["properties"])["buildingId"] as? Int).flatMap { roots[$0] }
        guard let id else {
            selectionGeneration += 1; selectedID = nil; syncRow(); showHint()
            return
        }
        select(id, locate:false)
    }

    func tableViewSelectionDidChange(_ notification: Notification) {
        guard !syncing, visible.indices.contains(table.selectedRow),
              let id = visible[table.selectedRow]["id"] as? Int else { return }
        select(id, locate:true)
    }

    private func select(_ id: Int, locate: Bool) {
        selectedID = id; syncRow()
        selectionGeneration += 1
        let generation = selectionGeneration
        details.reset(); details.add(label("加载中…"))
        owner.run { [self] in
            @MainActor func current() -> Bool {
                owner.epoch == epoch && owner.buildingList === self && generation == selectionGeneration
            }
            do {
                let selection = try await owner.engine.request("getBuildingSelection",
                    ["documentEpoch":epoch,"buildingId":id,"useGameNames":gameNames.state == .on])
                guard current() else { return }
                if locate {
                    owner.selectedObject = selection
                    owner.viewer.send(["type":"selectCatalogBuilding","selection":selection,"locate":true,
                        "sceneId":owner.sceneID,"revision":owner.revision])
                }
                guard current(), let item = rows.first(where: { $0["id"] as? Int == id }) else { return }
                let model = try await owner.engine.request("getObjectInspector",
                    ["documentEpoch":epoch,"context":owner.context,"object":selection])
                guard current() else { return }
                if locate { owner.renderObject(selection, model:model, generation:epoch) }
                showDetails(item, selection, model)
            } catch {
                guard current() else { return }
                showHint(); throw error
            }
        }
    }

    private func showHint() {
        details.reset()
        details.add(label("建筑详细信息", 15, .semibold))
        details.add(label("选择建筑查看详细信息。", 12, .regular, .secondaryLabelColor))
    }

    private func showDetails(_ item: JSON, _ selection: JSON, _ model: JSON) {
        details.reset(); details.contentView.scroll(to:.zero)
        func add(_ string: String, heading: Bool = false) {
            let field = NSTextField(wrappingLabelWithString:string)
            field.isSelectable = true
            field.font = .systemFont(ofSize:heading ? 16 : 12,weight:heading ? .semibold : .regular)
            details.add(field)
        }
        add(displayName(item),heading:true)
        add(textValue(item["categoryName"]) + " · ID " + textValue(item["id"]))
        details.add(ActionButton("定位对象") { [weak self] in
            if let id = item["id"] as? Int { self?.select(id, locate:true) }
        })
        details.section("建筑信息",key:"building.info")
        let sources = ["custom":"玩家自定义","category":"游戏官方分类","empty":"未提供名称"]
        let props = object(selection["properties"])
        var facts = [localized("名称来源") + "  " + localized(sources[textValue(item["nameSource"])] ?? "游戏随机名")]
        let official = textValue(props["categoryName"])
        if !official.isEmpty { facts.append(localized("游戏分类") + "  " + official) }
        if let height = props["height_m"] as? NSNumber {
            facts.append(localized("建筑高度") + "  " + height.doubleValue.formatted(.number.precision(.fractionLength(1))) + " m")
        }
        let members = array(selection["members"])
        facts.append(localized("组合建筑") + "  " + localized("{0} 栋（含主建筑）").replacingOccurrences(of:"{0}",with:String(members.count + 1)))
        add(facts.joined(separator:"\n"))
        if !members.isEmpty {
            details.section("附属建筑",key:"building.members")
            for member in members { add(displayName(member) + " · ID " + textValue(member["id"]) + "\n" + textValue(member["categoryName"])) }
        }
        let technical = ["summary","details","technical"].flatMap { array(model[$0]) }
        if !technical.isEmpty {
            details.section("技术信息",key:"building.technical",expanded:false)
            add(technical.map { textValue($0["label"]) + "  " + textValue($0["value"]) }.joined(separator:"\n"))
        }
    }
}
