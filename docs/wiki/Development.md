# 开发与核验指南

[使用指南](Home.md) · [功能百科](Reference.md) · [术语词典](Glossary.md) · [核验记录](../maintenance/CMM-6.8.md)

这里说明如何从玩家看到的选项追溯到数据、设置和成品。本指南以 6.8 开发阶段已合入主线的 `9d4b7e5f` 为基线。[版本文件](../../version.json)仍标为 Windows 6.7.5 和 macOS 6.7.5m。请按提交识别本次开发版。正式发布前需再次核对发行构建。

## 先确定问题发生在哪里

1. **输入**　记录游戏、模组版本、查看器版本和所用地图。用 [`cmm info` 和 `cmm check`](../CLI.md) 查看格式、范围、可用数据和对象引用。地图缺失的信息不能靠改变显示选项补齐。
2. **入口**　记录平台、窗口语言、当前视图和操作入口。Windows 普通地图的窗口上下文用 `map`，导出常用 `normal`。公共交通图用 `transit`，示意图用 `metro`。`layers.metro` 另指普通地图的交通图层。
3. **状态**　分别记录预设、个人主题、保存的偏好和本次会话的选择。核查初始值时使用空配置，核查升级时单独使用旧配置的副本。不要重置玩家目录来取得默认值。
4. **结果**　确认控件是否可见、可用，操作后读回设置，再比较同一范围、方向和尺寸的成品。预览改变、参数保存、重新打开后保留和最终出图是四项独立证据。
5. **结论**　按[核验记录](../maintenance/CMM-6.8.md)区分源码、界面、引擎和成品证据。文档与运行结果有出入时，保留两边的版本与复现条件。不要把某份文件里的对象数或某台机器上的偏好推广到所有用户。

## 版本与文件

| 标识 | 此次核对结果 | 核对位置 |
| --- | --- | --- |
| 产品版本 | Windows 6.7.5，Mac 6.7.5m | [version.json](../../version.json) |
| Windows 安装检查 | `Cmm12MinimumVersion` 为 6.7.5.0 | [WindowsRenderer.cs](../../codemod/shared/WindowsRenderer.cs) |
| 新地图格式 | 两代均写 `schema_version = cmm1.2` | [一代组装](../../codemod/CS1/CmmMapper.cs)、[二代组装](../../codemod/CS2/Systems/MapExportUISystem.Document.cs) |
| 桌面引擎协议 | `hello` 的 `protocolVersion` 为 1.1，逐行传输 JSON | [引擎协议](../../dev/CSLModernMapRenderer/csmodernmap/engine/protocol.py)、[Windows 客户端](../../dev/CSLModernMapRenderer/winui/EngineClient.cs) |

[归档读取器](../../dev/CSLModernMapRenderer/csmodernmap/cmm/archive.py)检查文件内容。ZIP 地图需含 `city.json`，可带卫星影像等附件。归档接受 `cmm1.1` 和 `cmm1.2`，非归档 CMM 另可识别 `cmm-v1`。旧 gzip 和明文数据走各自的读取分支。文件扩展名、格式版本和是否有建造顺序需分别核实。参阅[格式检查](../../dev/CSLModernMapRenderer/csmodernmap/cmm/file_format.py)。

## 怎样读取参数索引

按名称查看[功能区字段](Control-Index.md)和[主题字段](Field-Index.md)，或[读取 CMM 参数索引](../maintenance/CMM-Parameters.json)。它记录全新 Windows 引擎配置打开双湾市后的数据。`targetVersion` 记录文档目标，`observedVersion` 和 `commit` 标识取值来源。`presets` 把内置 ID 对应到界面名称。

| JSON 项 | 如何解释 |
| --- | --- |
| `initialTheme`、`layers`、`labelChildren` | 初始选择的主题、图层和标注子项。 |
| `mapLayers`、`poiVisibility`、`showDecorativePois` | 普通地图实际使用的图层开关、四类地点的图标和名称选择、装饰物偏好。总开关关闭时，保存的 `layers.poi` 可以为真，`mapLayers.poi` 仍为假。 |
| `mapTransitOptions`、`transitOptions`、`metroOptions` | 普通地图叠加、公共交通图、示意图生成各有参数。线路选择为 `null` 表示全部候选线路，仍需结合类型筛选。 |
| `poiPolicies` | 按 `normal / transit` 和 `preview / png` 分组。HTML 沿用预览的地点设置。草稿的本次修改另行保存到草稿。 |
| `textIconSettings` | 两种地图中“文字与图标”的当前值和恢复默认所用值。公共交通图另有站点选项。 |
| `engineExport` | 按入口列出格式、目标类型、输出字段和初始参数。`growth` 以阶段 50 演示。未带入实际选框，省略样本坐标。`metro` 这里只列引擎的 RMG，RMP 另在编辑器中导出。 |
| `ribbon` | 116 个字段。键为功能区字段名，`value` 为初始读数，`themePath` 为对应主题路径。空路径表示该表未给出直接映射。并非每项都有常驻按钮。 |
| `themeFields` | 按完整字段路径合并 12 套预设的 455 个不同路径、4,070 项取值。`values` 按预设 ID 查找。缺少预设键表示这次遍历没有该项，不能填成零或推断该项无效。列表按整项记录。 |
| `spec`、`specOverrides` | 先查特定预设的覆盖记录，否则用通用说明。`kind` 是类型，`choices` 区分存储值和显示文字。数值另列单位、步长和上下限。省略无实际限制的极大占位值。 |
| `presetValuesOutsideEditorRanges` | 原值超出编辑器范围的 6 个字段。原值可保留。用 Windows 数字框输入新值时，按编辑器范围校验。见 [ThemeFieldRow.cs](../../dev/CSLModernMapRenderer/winui/ThemeFieldRow.cs)。 |

例如，“区域填色”在功能区中为 `district.opacity`，以百分比表示。主题路径为 `district.fill_alpha`，按 0 至 255 存储。轻简现代的 115 对应约 45.1%。仅凭字段名或显示小数位数，无法确定应向哪个接口写入多少。

在仓库根目录用 PowerShell 对照以下读数。命令只读取文档。

```powershell
$catalog = Get-Content -Raw -Encoding utf8 docs/maintenance/CMM-Parameters.json | ConvertFrom-Json
$catalog.ribbon.'district.opacity'
$catalog.themeFields.'district.fill_alpha'.values.modern
$catalog.poiPolicies.normal.png.groups.transit
$catalog.presetValuesOutsideEditorRanges
```

复核原始读数时，先打开相同样本并用 `getSnapshot` 读取当前状态。按预设调用 `setTheme` 和 `getThemeDraft`，用 `getPoiPolicy` 分别查询两种视图的预览与 PNG 设置，用 `getTextIconSettings` 比对当前值和恢复默认值，用 `getExportProfile` 分别核查各个导出入口。详见[版本与复测条件](../maintenance/CMM-6.8.md)。

想核查个人主题时，在查看器导出 YAML，再用 `cmm theme get` 查询副本。主题中的 `enabled`、视图中的图层开关和当前数据能否绘制需要分别检查。更多示例见[主题参数](Theme-Parameters.md)。

## 用命令行核对数据

- **先看返回结构。** 在终端中运行 `cmm --version --json` 和 `cmm export --help --json`。命令行的 `schemaVersion`、地图的 `schema_version` 和桌面协议版本分别演进。`--size` 的一般默认值属于 PNG。对 GIF 请查同一选项的 `gifChoices` 和 `gifDefault`，再用预检结果确认。
- **查对象时保留 ID。** [列表查询](../../dev/CSLModernMapRenderer/csmodernmap/cli/queries.py)先按 ID 和文本筛选，再按偏移量取页，最后裁去未选的列。`counts.networks` 包含所有路网段，`list roads` 只取[模型](../../dev/CSLModernMapRenderer/csmodernmap/cmm/model.py)中 `is_road` 为真的 `ROAD` 和 `BEAUTIFICATION`。`list districts` 使用行政区目录，排除默认区。参阅[数量差异示例](../CLI.md#为什么数量对不上)。
- **确认目标视图。** 普通地图叠加线路的命令行 ID 是 `transit`，引擎中相应的图层键是 `metro`。命令行的 `--view transit` 切换到公共交通图。请按[视图图层表](../CLI.md#按图层-id-查找开关)选取开关。用 `--dry-run --json` 读取 `data.layers`，再检查实际成品。
- **按当前主题读取字段。** `theme get` 在十二套预设中合计列出 520 个不同路径，其中 454 个也出现在[桌面主题表](Field-Index.md)。命令行另列出 65 个数组元素或元素属性，以及 `poi_icons.grid_size`。桌面表中的 `railway.cablecar.dash` 在此版命令行中返回 `UNKNOWN_THEME_FIELD`。按[命令行主题实现](../../dev/CSLModernMapRenderer/csmodernmap/cli/themes.py)核对实际可用路径，不能用 `supported` 单独推断 `--set` 是否可用。例如 `district.fill_colors.0` 返回 `supported: false`，但可以改为 `#001122`。
- **区分主题和绘制参数。** [地点图标绘制](../../dev/CSLModernMapRenderer/csmodernmap/layers/poi_icon_layer.py)在有任务配置时使用该配置中的密度开关和档位。无任务配置时另有从主题取网格值的分支。读回 `poi_icons.grid_size` 的修改不足以证明实际出图的图标疏密改变。参阅[命令行核验记录](../maintenance/CMM-6.8.md#命令行查询与出图)。

## 从入口追到实际行为

| 功能 | 入口和状态 | 消费数据的位置 |
| --- | --- | --- |
| [游戏导出](Game-Export.md) | [一代选项](../../codemod/CS1/CSLModernMapOptionsPanel.cs)、[二代选项](../../codemod/CS2/Settings/CSLModernMapSettings.cs) | [一代导出器](../../codemod/CS1/CSLModernMapExporter.cs)、[二代导出系统](../../codemod/CS2/Systems/MapExportUISystem.cs)、[二代路径](../../codemod/CS2/Systems/ExportPaths.cs) |
| [游戏仍在运行](Game-Export.md) | [启动流程](../../dev/CSLModernMapRenderer/winui/App.xaml.cs)、[等待与继续](../../dev/CSLModernMapRenderer/winui/StartupGamePrompt.cs) | [一代启动](../../codemod/CS1/ExportActions.cs)、[二代启动](../../codemod/CS2/Systems/MapExportUISystem.Viewer.cs) |
| [语言和外观](Workspace-and-Files.md#更改界面语言和外观) | [文件菜单](../../dev/CSLModernMapRenderer/winui/MainWindow.File.cs) | [设置目录和语言](../../dev/CSLModernMapRenderer/csmodernmap/engine/settings.py)、[平台路径](../../dev/CSLModernMapRenderer/csmodernmap/_paths.py) |
| [诊断信息](FAQ.md#查看诊断信息) | [诊断面板](../../dev/CSLModernMapRenderer/winui/MainWindow.Workflows.cs) | [启动日志](../../dev/CSLModernMapRenderer/winui/StartupTrace.cs)、[性能记录](../../dev/CSLModernMapRenderer/csmodernmap/performance.py) |
| [文件和历史](Workspace-and-Files.md) | [最近导出](../../dev/CSLModernMapRenderer/winui/RecentCmmExport.cs)、[文件菜单](../../dev/CSLModernMapRenderer/winui/MainWindow.File.cs) | [打开文档和重置状态](../../dev/CSLModernMapRenderer/csmodernmap/engine/document.py)、[用户数据](../../dev/CSLModernMapRenderer/winui/UserData.cs) |
| [主题](Themes-and-Layers.md) | [编辑器](../../dev/CSLModernMapRenderer/winui/ThemeEditorDialog.cs)、[功能区字段](../../dev/CSLModernMapRenderer/csmodernmap/ribbon_schema.py) | [字段元数据](../../dev/CSLModernMapRenderer/csmodernmap/theme_metadata.py)、[草稿和提交](../../dev/CSLModernMapRenderer/csmodernmap/engine/themes.py)、[预设更新](../../dev/CSLModernMapRenderer/csmodernmap/theme_preset_update.py)、[冲突对照窗口](../../dev/CSLModernMapRenderer/winui/MainWindow.ThemeUpdate.cs)、[备份与应用](../../dev/CSLModernMapRenderer/csmodernmap/engine/theme_catalog.py) |
| [图层与文字](Layer-Settings.md) | [显示开关](../../dev/CSLModernMapRenderer/csmodernmap/engine/visibility.py)、[区域筛选](../../dev/CSLModernMapRenderer/winui/MainWindow.Selectors.cs) | [行政区划](../../dev/CSLModernMapRenderer/csmodernmap/layers/district_layer.py)、[尺寸](../../dev/CSLModernMapRenderer/csmodernmap/pixel_sizes.py)、[绘图层](../../dev/CSLModernMapRenderer/csmodernmap/layers/registry.py)、[路名排版](../../dev/CSLModernMapRenderer/csmodernmap/labeling/placers.py)、[字体查找](../../dev/CSLModernMapRenderer/csmodernmap/fonts.py) |
| [地点与对象](Buildings.md) | [对象属性](../../dev/CSLModernMapRenderer/csmodernmap/object_inspector.py)、[图标映射](../../dev/CSLModernMapRenderer/winui/PoiMappingDialog.cs) | [图标映射数据](../../dev/CSLModernMapRenderer/csmodernmap/poi_editor_bridge.py)、[地点策略](../../dev/CSLModernMapRenderer/csmodernmap/poi_profiles.py)、[可见性](../../dev/CSLModernMapRenderer/csmodernmap/services/poi/visibility.py) |
| [交互预览](Preview-and-Places.md) | [预览设置](../../dev/CSLModernMapRenderer/winui/MainWindow.PreviewSettings.cs)、[质量预设](../../dev/CSLModernMapRenderer/winui/PreviewQualitySettings.cs) | [范围](../../dev/CSLModernMapRenderer/csmodernmap/engine/render_inputs.py)、[预览输入](../../dev/CSLModernMapRenderer/csmodernmap/engine/preview_inputs.py)、[浏览器质量设置](../../dev/CSLModernMapRenderer/viewer/src/preview-quality.ts) |
| [网页地图](Export.md#浏览别人分享的网页地图) | [网页控件](../../dev/CSLModernMapRenderer/viewer/src/preview-controls.ts)、[网页和桌面共用的地图操作](../../dev/CSLModernMapRenderer/viewer/src/main.ts) | [单文件打包](../../dev/CSLModernMapRenderer/csmodernmap/web_export_v2.py)、[选区裁切](../../dev/CSLModernMapRenderer/csmodernmap/export_clip.py) |
| [搜索与路线](Navigation.md) | [搜索](../../dev/CSLModernMapRenderer/viewer/src/preview-search.ts)、[车站详情](../../dev/CSLModernMapRenderer/viewer/src/transit-details.ts)、[方案排序](../../dev/CSLModernMapRenderer/viewer/src/routing/ui.ts) | [选路](../../dev/CSLModernMapRenderer/viewer/src/routing/router.ts)、[导航模拟](../../dev/CSLModernMapRenderer/viewer/src/routing/simulation.ts)、[3D 视角](../../dev/CSLModernMapRenderer/viewer/src/preview-3d.ts)、[地形](../../dev/CSLModernMapRenderer/viewer/src/preview-terrain.ts)、[桥梁](../../dev/CSLModernMapRenderer/viewer/src/preview-bridges.ts) |
| [草稿](Drafts.md) | [方式选择](../../dev/CSLModernMapRenderer/winui/MainWindow.WorkflowChoices.cs)、[画布](../../dev/CSLModernMapRenderer/winui/CityDraftWindow.cs) | [草稿配置](../../dev/CSLModernMapRenderer/csmodernmap/engine/artwork_config.py)、[草稿输出](../../dev/CSLModernMapRenderer/csmodernmap/engine/artwork_export.py) |
| [地图导出](Export.md) | [窗口](../../dev/CSLModernMapRenderer/winui/ExportWindow.cs)、[选择范围](../../dev/CSLModernMapRenderer/csmodernmap/engine/selection.py) | [格式和参数](../../dev/CSLModernMapRenderer/csmodernmap/engine/output.py)、[写入文件](../../dev/CSLModernMapRenderer/csmodernmap/engine/file_export.py)、[网页](../../dev/CSLModernMapRenderer/csmodernmap/web_export_v2.py) |
| [城市生长](City-Growth.md) | [时间轴](../../dev/CSLModernMapRenderer/winui/MainWindow.CityGrowth.cs) | [阶段计算](../../dev/CSLModernMapRenderer/csmodernmap/city_growth.py)、[回放](../../dev/CSLModernMapRenderer/csmodernmap/growth_replay.py) |
| [公共交通图](Public-Transit.md) | [设置面板](../../dev/CSLModernMapRenderer/winui/MainWindow.PublicTransitSettings.cs) | [视图参数](../../dev/CSLModernMapRenderer/csmodernmap/engine/transit.py)、[线路绘制](../../dev/CSLModernMapRenderer/csmodernmap/layers/transport_layer.py) |
| [车站和线段样式](Diagram-Styles.md) | [车站字段](../../dev/third_party/rmp/src/components/panels/details/station-fields.tsx)、[线段类型](../../dev/third_party/rmp/src/components/panels/details/line-type-section.tsx)、[多选](../../dev/third_party/rmp/src/components/panels/details/info-multiple-selection.tsx) | [更换样式](../../dev/third_party/rmp/src/util/change-types.ts)、[线层](../../dev/third_party/rmp/src/components/svgs/lines/styles/generic.tsx)、[批量修改](../../dev/third_party/rmp/src/components/page-header/procedures/change-type-modal.tsx)、[叠放顺序](../../dev/third_party/rmp/src/components/svg-layer.tsx) |
| [示意图](Transit-Diagrams.md) | [生成面板](../../dev/CSLModernMapRenderer/winui/MainWindow.MetroSettings.cs)、[原生命令](../../dev/CSLModernMapRenderer/winui/MainWindow.Rmp.cs) | [生成工程](../../dev/CSLModernMapRenderer/csmodernmap/rmp_generation.py)、[嵌入编辑器](../../dev/third_party/rmp/src/embed/index.tsx)、[图片导出](../../dev/CSLModernMapRenderer/winui/ExportWindow.Rmp.cs) |
| [RMG](Transit-Diagrams.md) | [外部工程导出](../../dev/CSLModernMapRenderer/csmodernmap/engine/external.py) | [线路和拓扑筛选](../../dev/CSLModernMapRenderer/csmodernmap/external_edit/rmg.py)，完成事件为 `externalExportDone` |
| [特写和拼图](Close-Ups.md) | [工具入口](../../dev/CSLModernMapRenderer/winui/MainWindow.Workflows.cs) | [随机取景](../../dev/CSLModernMapRenderer/csmodernmap/regions.py)、[立交筛选](../../dev/CSLModernMapRenderer/csmodernmap/interchanges.py) |
| [Mac 图层](Mac.md#筛选区域)和[编辑器](Mac.md#编辑主题) | [图层设置](../../dev/CSLModernMapRenderer.macOS/Sources/LayerForms.swift)、[图标映射](../../dev/CSLModernMapRenderer.macOS/Sources/Editors.swift)、[主题](../../dev/CSLModernMapRenderer.macOS/Sources/ThemeEditor.swift) | [区域选择](../../dev/CSLModernMapRenderer.macOS/Sources/RegionSelector.swift)、[范围](../../dev/CSLModernMapRenderer.macOS/Sources/MapRange.swift)、[预览](../../dev/CSLModernMapRenderer.macOS/Sources/PreviewOptions.swift)、[诊断](../../dev/CSLModernMapRenderer.macOS/Sources/Diagnostics.swift) |
| [Mac](Mac.md)、[命令行](../CLI.md) | [Mac 菜单](../../dev/CSLModernMapRenderer.macOS/Sources/WorkspaceCommands.swift)、[命令行参数](../../dev/CSLModernMapRenderer/csmodernmap/cli/arguments.py) | [Mac 客户端](../../dev/CSLModernMapRenderer.macOS/Sources/EngineClient.swift)、[Mac 草稿保存](../../dev/CSLModernMapRenderer.macOS/Sources/CityDraft.swift)、[Mac 导出](../../dev/CSLModernMapRenderer.macOS/Sources/Export.swift)、[命令行导出](../../dev/CSLModernMapRenderer/csmodernmap/cli/export.py) |

## 容易读错的实现

- **Windows 导出目录**　[共用的目录登记](../../codemod/shared/GameExportDirectories.cs)在 `%LOCALAPPDATA%\CSLModernMap\ExportDirectories` 下按游戏写入 `CS1.txt` 或 `CS2.txt`。一代在启用和成功导出时登记。二代在[加载设置或应用新目录](../../codemod/CS2/Mod.cs)时重置本次结果，并在支持查看器时登记目录。[二代状态](../../codemod/CS2/Systems/ExportReport.cs)优先使用本次成功结果，暂无结果时缓存当前文件夹最新文件的信息。查看器“打开最近导出”还会查另一代目录并检查文件头。
- **二代建造顺序**　[导出器](../../codemod/CS2/Systems/MapExportUISystem.Growth.cs)取路段 `BuildOrder` 起止值中较小的一个，按升序分组，相等值使用同一正序号。原生设施记为 0。普通主建筑需要接入已导出、有正序号的道路。附属建筑继承主建筑序号。读取失败时可跳过个别记录的顺序，或省略整层顺序，诊断分别见 `GROWTH_NETWORK_UNAVAILABLE`、`GROWTH_BUILDING_UNAVAILABLE`、`GROWTH_LAYER_UNAVAILABLE`。
- **地块布局**　[地块范围](../../dev/CSLModernMapRenderer/csmodernmap/map_extent.py)优先读取 `extensions.map_tile_grid`。`source = unavailable` 时禁用按地块选择。未提供布局时使用游戏默认网格。地块个数上限取行数、列数和实际短边可容纳的完整地块数三者中的最小值。百格地图以地块边缘为界。请先读取 `getRangeProfile`，再用 `getRangePreset` 查询坐标。
- **建造顺序**　`GrowthIndex.build` 将有父子关系的建筑归组。初始对象进入阶段 0。有效的非零组序号与道路、轨道段的序号一起排序，按百分位取阈值，相同序号取首次达到的阶段。缺少依据的组不参与排序。100% 展示现状。单看一个对象的 ID 无法还原建造时间。
- **驾车选路和时间**　[导出参数](../../dev/CSLModernMapRenderer/csmodernmap/services/navigation/__init__.py)中，综合推荐的路段代价为距离乘以速度、路况和道路等级系数。有速度时速度系数为 50 km/h 除以限速，无速度时为 1。有拥堵度 `j` 时路况系数为 `1 + 4j²`，“躲避拥堵”将 4 替换为 10。高速、主干道、支路的等级系数分别为 1、1.05、1.15。高速优先再乘 0.9，大路优先对主干道再乘 0.88。[驾车耗时](../../dev/CSLModernMapRenderer/viewer/src/routing/router.ts)独立估算。限速 `v` 缺失时取 60 km/h。有拥堵度时采用 `min(v, max(5, v × (1 − j)))`，没有时采用 `min(v, 60)`。分段计时再乘 1.3。点选位置搜索周边道路时按 30、100、300 米扩大半径，在首个有结果的范围内按距离取最多 8 项。
- **公交时间**　[交通参数](../../dev/CSLModernMapRenderer/csmodernmap/services/navigation/transit.py)按交通方式给出最高时速、加速度、制动减速度、中途停站、上车等待和行车时间系数。火车、地铁、单轨、公交的加速和制动分别为 0.8/0.8、1/1、1/1、0.8/1 m/s²。[站间行车](../../dev/CSLModernMapRenderer/viewer/src/routing/line-timing.ts)按加减速距离决定能否达到最高速度，公交行车时间乘 1.5，另三种乘 1.1。对照[选路权重](../../dev/CSLModernMapRenderer/viewer/src/routing/time-planner.ts)、[行程计时](../../dev/CSLModernMapRenderer/viewer/src/routing/journey-timing.ts)和[玩家看到的用时](Navigation.md#看懂公交用时)，区分排序代价和实际显示的秒数。
- **线网编号**　`Ship` 和 `Ferry` 在本次中文示意图面板中同名。基线仍列出 `Blimp`，实际交通类型归一化会映射至 `Airplane`。查选中的类型时用内部 ID。公交路线的“最快”排序对应 `balanced`，不能套用驾车的 `car-fastest`。
- **界面恢复默认**　[多选控件](../../dev/CSLModernMapRenderer/winui/FilteredMultiSelector.cs)省略默认集合时使用全部可用项。区域选择显式传入空集合。首次打开文档时区域选中全部，点击“恢复默认选择”时清空。
- **旧字段和重名**　[功能区映射](../../dev/CSLModernMapRenderer/csmodernmap/engine/appearance.py)中的 `procedural_objects.color` 写入 `procedural_objects.border`。[PNG 绘制](../../dev/CSLModernMapRenderer/csmodernmap/layers/po_layer.py)用它设置轮廓笔，内部颜色另按对象分类和染色计算。`label.roads` 和 `road.names` 都指向 `road_names`。`transport.names` 属于视图，`transport.station_names` 另有主题路径。不要凭相似名称替换。
- **参数是否生效**　`describeThemeDraft` 返回输入表示能描述草稿。提交要再核对 `commitThemeDraft`、重开后的值以及实际绘制。一个字段只有经过当前视图和输出分支消费，才可据此解释成品差异。

**另请参阅**　[如何维护 Wiki](../maintenance/Wiki维护.md) · [核验记录和待复核项](../maintenance/CMM-6.8.md)
