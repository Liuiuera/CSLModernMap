# 主题字段和图片对照

[功能百科](Reference.md) · [编辑主题](Theme-Parameters.md) · [功能区的初始值](Control-Index.md) · [十二套预设的完整读数](../maintenance/CMM-Parameters.json)

如果你知道参数的名字，可以在这页搜索中文名称或主题路径。例如，搜索 `water.color` 可以找到水域填色。要修改个人主题，请先复制一份，再用[主题编辑器](Themes-and-Layers.md)调整。

如果你使用命令行，请先[核对可用字段](../CLI.md#核对命令行能修改哪些字段)。这里的表按主题编辑器整理，整组数组只列一次。命令行还会列出其中的单项。

## 怎样读表

- **预设与原值**　每个字段列出一套实际含有它的预设。优先使用初始主题“轻简现代”。其他预设的同名参数可能不同。以下 455 项包括不同图层、不同对象类别和一些旧字段，未必都能在同一个编辑窗口找到。
- **范围**　采用主题编辑器的说明。开关和数值有时共用相似的名称。`px` 指参考像素，具体大小还取决于元素倍率。原值旁的“超出”表示这个预设值超过了该编辑器标示的范围。
- **测试值和图片**　图片对照和测试值来自 `2c1cfb2`，初始值按 `9d4b7e5f` 更新。“—”表示没有对应的历史对照。使用双湾市，在个人主题副本中一次改一项，保存、读回、导出并撤销。测试值用于检验设置，并不代表推荐的画法。先查看 1024 px PNG 的结果。部分项目还在调整显示条件后以 2048 px 复测。“相同”可能与图层、对象、视图、地图比例或当前绘制方式有关。
- **更改后看不出差异**　先检查显示条件。例如，“轻简现代”默认使用“自动 POI 取色”。若要比较住宅的两种配色，请先选“分类自定义上色”，再为住宅开启“指定建筑类别上色”，然后在有住宅的街区比较。
- **查看条件**　线路和站点、线路标签、公共交通图这三节使用公共交通图 PNG。其余各节使用普通地图 PNG。水印组将时间格式固定为“固定”再做比较。具体图层及附加对照见[核验记录](../maintenance/CMM-6.8.md#图片对照)。

[新增主题字段](#新增主题字段) · [主题信息](#主题信息) · [底图](#底图) · [区域](#区域) · [建筑](#建筑) · [PO 对象](#po-对象) · [道路](#道路) · [铁路](#铁路) · [路况](#路况) · [标注](#标注) · [地点图标](#地点图标) · [线路和站点](#线路和站点) · [线路标签](#线路标签) · [公共交通图](#公共交通图) · [水印](#水印)

## 新增主题字段

| 字段与路径 | 预设与原值 | 类型或范围 |
| --- | --- | --- |
| 内部建筑减淡比例<br>`buildings.inner_lighten` | 轻简现代<br>`0.2` | 0 至 1 |
| 深色底图叠加配色<br>`canvas.dark_overlays` | 轻简现代（深色）<br>`true` | 开关 |
| 林区显示范围<br>`forest.coverage` | 轻简现代<br>`standard` | 很少 `minimal`、较少 `low`、标准 `standard`、较多 `high`、很多 `maximal` |
| 图标主题<br>`poi_icons.appearance` | 轻简现代<br>`light` | 浅色 `light`、深色 `dark`、线条 `line` |
| 无路况数据颜色<br>`traffic.no_data_color` | 轻简现代（深色）<br>`#465870` | 颜色 |
| 线路标签边框颜色<br>`transports.label.border` | 轻简现代（深色）<br>`#556D89` | 颜色 |
| 线路外描边颜色<br>`transports.line.halo_color` | 轻简现代（深色）<br>`#485362` | 颜色 |
| 站名颜色<br>`transports.station.names.color` | 轻简现代（深色）<br>`#C4D3E5` | 颜色 |
| 站名描边颜色<br>`transports.station.names.stroke_fill` | 轻简现代（深色）<br>`#152133` | 颜色 |
| 换乘站名颜色<br>`transports.station.names.transfer_color` | 轻简现代（深色）<br>`#E8F1FB` | 颜色 |

## 主题信息

填写名称以便在菜单中找到主题。描述可用于记录适用的城市或用途。更改主题名时请留意水印中的主题名。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 主题描述<br>`description` | 轻简现代<br>`一种现代化、优雅美观的地图风格。` | 文字 | `双湾 ABC` | 相同 |
| 主题名称<br>`name` | 轻简现代<br>`轻简现代` | 文字 | `双湾 · 临时主题` | 相同 |

## 底图

画布背景只在未被其他图层覆盖的地方可见。卫星图选项需要文件中有影像。海拔色带按阈值划分，山影需选择对应的地形表现。参阅[卫星图和地形设置](Layer-Settings.md)。

末列为 2048 px 的复测结果。将地形表现改为“连续过渡加光影”。空白表示没有复测。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px | 2048 px |
| --- | --- | --- | --- | --- | --- |
| 背景 · 背景色<br>`canvas.background` | 轻简现代<br>`#F2F0E6` | 颜色 | `#125FAD` | **有变化** |  |
| 植被 · 植被颜色<br>`forest.color` | 轻简现代<br>`#BFE89D` | 颜色 | `#125FAD` | 相同 |  |
| 卫星图 · 质感强度（%）<br>`satellite.intensity` | 轻简现代<br>`100` | 0 至 100 比例 | `99` | 相同 |  |
| 卫星图 · 影像质感<br>`satellite.preset` | 轻简现代<br>原图 `original` | 原图、薄雾与散射、感光颗粒、模糊与采样损失、成像失真、组合成像 | 薄雾与散射 `haze` | **有变化** |  |
| 卫星图 · 图像质量<br>`satellite.quality` | 轻简现代<br>原始（原图分辨率） `original` | 原始（原图分辨率）、流畅（最长边 2048 像素）、标准（最长边 4096 像素） | 流畅（最长边 2048 像素） `smooth` | **有变化** |  |
| 地形 · 海拔颜色分级（阈值越低越靠下）<br>`terrain.elevation_colors` | 轻简现代<br>0 → `#F2F0E6`、80 → `#EEF0DF`、220 → `#E2EBC2`、400 → `#CEE3A6`、600 → `#B9D88F`、900 → `#E7EDD7`、1300 → `#F1F0E7` | 阈值与颜色 | -1 → `#125FAD`、80 → `#EEF0DF`、220 → `#E2EBC2`、400 → `#CEE3A6`、600 → `#B9D88F`、900 → `#E7EDD7`、1300 → `#F1F0E7` | **有变化** |  |
| 地形 · 光照仰角<br>`terrain.hillshade.altitude` | 轻简现代<br>`45` | 0 至 90 ° | `46` | 相同 | **有变化** |
| 地形 · 光照方向<br>`terrain.hillshade.azimuth` | 轻简现代<br>`315` | 0 至 360 ° | `316` | 相同 | **有变化** |
| 地形 · 山影强度<br>`terrain.hillshade.intensity` | 轻简现代<br>`0.3` | 0 至 1 比例 | `0.8` | 相同 | **有变化** |
| 地形 · 大尺度山影半径<br>`terrain.hillshade.large_scale_meters` | 轻简现代<br>`320` | 0 至 5000 米 | `321` | 相同 | **有变化** |
| 地形 · 大尺度山影占比<br>`terrain.hillshade.large_scale_weight` | 轻简现代<br>`0.35` | 0 至 1 比例 | `0.85` | 相同 | **有变化** |
| 地形 · 小尺度山影半径<br>`terrain.hillshade.small_scale_meters` | 轻简现代<br>`0` | 0 至 5000 米 | `1` | 相同 | 相同 |
| 地形 · 小尺度山影占比<br>`terrain.hillshade.small_scale_weight` | 轻简现代<br>`0.65` | 0 至 1 比例 | 约 0.15 | 相同 | **有变化** |
| 地形 · 地形表现<br>`terrain.mode` | 轻简现代<br>分层设色 `simple` | 分层设色、连续过渡、连续过渡加光影 | 连续过渡 `continuous` | **有变化** |  |
| 水域 · 岸线颜色<br>`water.border` | 轻简现代<br>`#72C3E2` | 颜色 | `#125FAD` | 相同 |  |
| 水域 · 岸线宽度<br>`water.border_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 |  |
| 水域 · 水域填色<br>`water.color` | 轻简现代<br>`#8DDBF6` | 颜色 | `#125FAD` | **有变化** |  |

## 区域

建成区是从建筑分布推算的范围。网格越细，能保留的局部变化越多。规划网格的细分颜色需要详细分类和相应的土地用途。区划轮廓的精细度、模糊半径和平滑次数只在使用相应轮廓算法时有意义。参阅[区域筛选](Layer-Settings.md#只显示选中的区域)。

末列为 2048 px 的复测结果。打开规划网格，选择详细分类。空白表示没有复测。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px | 2048 px |
| --- | --- | --- | --- | --- | --- |
| 建成区 · 范围外扩<br>`built_area.buffer_meters` | 轻简现代<br>`60`（超出） | 0 至 50 米 | `0` | **有变化** |  |
| 建成区 · 边界精度<br>`built_area.cell_meters` | 轻简现代<br>`8` | 4 至 64 米 | `9` | 相同 |  |
| 建成区 · 建成区填色<br>`built_area.color` | 轻简现代<br>`#F1F0EB` | 颜色 | `#125FAD` | **有变化** |  |
| 建成区 · 边界精细度<br>`built_area.contour_upscale` | 轻简现代<br>`2` | 1 至 8 数量 | `3` | 相同 |  |
| 建成区 · 边框宽度<br>`built_area.edge_meters` | 轻简现代<br>`8` | 0 至 50 | `9` | 相同 |  |
| 建成区 · 启用<br>`built_area.enabled` | 轻简现代<br>开 | 开关 | 关 | **有变化** |  |
| 建成区 · 排除的设施<br>`built_area.exclude_services` | 明亮地图<br>`Electricity`、`Water`、`Road`、`Beautification` | 文字列表 | `Water`、`Road`、`Beautification` | 相同 |  |
| 建成区 · 包含公园<br>`built_area.include_parks` | 明亮地图<br>关 | 开关 | 开 | 相同 |  |
| 建成区 · 模糊半径<br>`built_area.smooth_blur` | 轻简现代<br>`2` | 0 至 8 采样数 | `3` | 相同 |  |
| 建成区 · 平滑次数<br>`built_area.smooth_iters` | 轻简现代<br>`6` | 0 至 16 数量 | `7` | 相同 |  |
| 行政区划 · 边界颜色<br>`district.border` | 轻简现代<br>`#A6A6AD` | 颜色 | `#125FAD` | 相同 |  |
| 行政区划 · 边界粗细<br>`district.border_width` | 轻简现代<br>`1.5` | ≥ 0 px | `2.5` | 相同 |  |
| 行政区划 · 边界精细度<br>`district.contour_upscale` | 轻简现代<br>`2` | 0 至 200 | `3` | 相同 |  |
| 行政区划 · 启用<br>`district.enabled` | 轻简现代<br>关 | 开关 | 开 | **有变化** |  |
| 行政区划 · 区域填色<br>`district.fill_alpha` | 轻简现代<br>`115` | 0 至 255 （不透明度） | `116` | 相同 |  |
| 行政区划 · 区划色板<br>`district.fill_colors` | 轻简现代<br>`#E0E9D6`、`#EAE7DA`、`#D9E1EB`、`#E6DCE8`、`#E8E6D2`、`#D5E6E3`、`#EADAD6`、`#DDD7E8` | 色板 | `#EAE7DA`、`#D9E1EB`、`#E6DCE8`、`#E8E6D2`、`#D5E6E3`、`#EADAD6`、`#DDD7E8`、`#125FAD` | 相同 |  |
| 行政区划 · 模糊半径<br>`district.smooth_blur` | 轻简现代<br>`1` | 0 至 50 px | `2` | 相同 |  |
| 行政区划 · 平滑次数<br>`district.smooth_iters` | 轻简现代<br>`3` | 0 至 200 | `4` | 相同 |  |
| 规划网格 · 规划网格浓度<br>`land_use.alpha` | 轻简现代<br>`110` | 0 至 255 （不透明度） | `111` | 相同 |  |
| 规划网格 · 边界精度<br>`land_use.cell_meters` | 轻简现代<br>`16` | 0 至 50 米 | `17` | 相同 |  |
| 规划网格 · 商业<br>`land_use.colors.commercial` | 轻简现代<br>`#EFE3D8` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 绿地<br>`land_use.colors.green` | 轻简现代<br>`#D6ECB4` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 工业<br>`land_use.colors.industrial` | 轻简现代<br>`#E4E3E9` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 办公<br>`land_use.colors.office` | 轻简现代<br>`#DFE6EF` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 公共<br>`land_use.colors.public` | 轻简现代<br>`#EAEAE6` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 公共交通<br>`land_use.colors.publictransport` | 轻简现代<br>`#D6E8DE` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 住宅<br>`land_use.colors.residential` | 轻简现代<br>`#F1F0EB` | 颜色 | `#125FAD` | 相同 |  |
| 规划网格 · 边界精细度<br>`land_use.contour_upscale` | 轻简现代<br>`2` | 0 至 200 | `3` | 相同 |  |
| 规划网格 · 分类精细度<br>`land_use.detail` | 轻简现代<br>基础分类 `base` | 基础分类、详细分类 | 详细分类 `detailed` | 相同 |  |
| 规划网格 · 显示规划网格<br>`land_use.enabled` | 轻简现代<br>关 | 开关 | 开 | **有变化** |  |
| 规划网格 · 模糊半径<br>`land_use.smooth_blur` | 轻简现代<br>`1.5` | 0 至 50 px | `2.5` | 相同 |  |
| 规划网格 · 平滑次数<br>`land_use.smooth_iters` | 轻简现代<br>`3` | 0 至 200 | `4` | 相同 |  |
| 规划网格 · 高密度商业<br>`land_use.sub.com_high` | 明亮地图<br>`#E88A5E` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 低密度商业<br>`land_use.sub.com_low` | 明亮地图<br>`#F5B08C` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 农业<br>`land_use.sub.ind_farming` | 明亮地图<br>`#C4D89B` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 林业<br>`land_use.sub.ind_forestry` | 明亮地图<br>`#A8C49B` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 一般工业<br>`land_use.sub.ind_generic` | 明亮地图<br>`#C9A7CC` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 石油工业<br>`land_use.sub.ind_oil` | 明亮地图<br>`#8FA8C4` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 矿业<br>`land_use.sub.ind_ore` | 明亮地图<br>`#B89BC4` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 一般办公<br>`land_use.sub.off_generic` | 明亮地图<br>`#8FB8E0` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 高科技办公<br>`land_use.sub.off_hightech` | 明亮地图<br>`#6FA0D0` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 高密度住宅<br>`land_use.sub.res_high` | 明亮地图<br>`#E8B65C` | 颜色 | `#125FAD` | 相同 | 相同 |
| 规划网格 · 低密度住宅<br>`land_use.sub.res_low` | 明亮地图<br>`#F5D9A8` | 颜色 | `#125FAD` | 相同 | 相同 |
| 功能区划 · 边界颜色<br>`zone.border` | 轻简现代<br>`#A89880` | 颜色 | `#125FAD` | 相同 |  |
| 功能区划 · 边框宽度<br>`zone.border_width` | 轻简现代<br>`0` | ≥ 0 px | `1` | **有变化** |  |
| 功能区划 · 边界精细度<br>`zone.contour_upscale` | 轻简现代<br>`2` | 0 至 200 | `3` | 相同 |  |
| 功能区划 · 启用<br>`zone.enabled` | 轻简现代<br>开 | 开关 | 关 | **有变化** |  |
| 功能区划 · 填充色<br>`zone.fill` | 轻简现代<br>`#E0DFDA` | 颜色 | `#125FAD` | **有变化** |  |
| 功能区划 · 区域填色<br>`zone.fill_alpha` | 轻简现代<br>`255` | 0 至 255 （不透明度） | `254` | 相同 |  |
| 功能区划 · 模糊半径<br>`zone.smooth_blur` | 轻简现代<br>`1` | 0 至 50 px | `2` | 相同 |  |
| 功能区划 · 平滑次数<br>`zone.smooth_iters` | 轻简现代<br>`3` | 0 至 200 | `4` | 相同 |  |

## 建筑

在“建筑填色方式”中选择分类自定义上色后，分别开启要指定颜色的类别并选取颜色。自动取色使用地点配色和对比度。统一颜色使用同一填色。参阅[建筑颜色](Themes-and-Layers.md#选择建筑颜色)。

末列为 2048 px 的复测结果。测试统一建筑颜色时选择“统一填充”。测试各类别时选择“分类自定义上色”，开启每个类别并将其颜色设为 `#EE1177`，再逐项关闭类别或改为 `#125FAD`。空白表示没有复测。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px | 2048 px |
| --- | --- | --- | --- | --- | --- |
| 建筑轮廓<br>`buildings.border` | 轻简现代<br>`#B7BDB2` | 颜色 | `#125FAD` | **有变化** |  |
| 边框宽度<br>`buildings.border_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | **有变化** |  |
| 行政 · 自定义颜色<br>`buildings.category_colors.administration.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 行政 · 指定建筑类别上色<br>`buildings.category_colors.administration.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 游乐 · 自定义颜色<br>`buildings.category_colors.amusement.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 游乐 · 指定建筑类别上色<br>`buildings.category_colors.amusement.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 商业 · 自定义颜色<br>`buildings.category_colors.commercial.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 商业 · 指定建筑类别上色<br>`buildings.category_colors.commercial.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 文化 · 自定义颜色<br>`buildings.category_colors.culture.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 文化 · 指定建筑类别上色<br>`buildings.category_colors.culture.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 殡葬 · 自定义颜色<br>`buildings.category_colors.deathcare.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 殡葬 · 指定建筑类别上色<br>`buildings.category_colors.deathcare.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 装饰 · 自定义颜色<br>`buildings.category_colors.decoration.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 装饰 · 指定建筑类别上色<br>`buildings.category_colors.decoration.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 教育 · 自定义颜色<br>`buildings.category_colors.education.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 教育 · 指定建筑类别上色<br>`buildings.category_colors.education.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 供电 · 自定义颜色<br>`buildings.category_colors.electricity.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 供电 · 指定建筑类别上色<br>`buildings.category_colors.electricity.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 消防 · 自定义颜色<br>`buildings.category_colors.fire.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 消防 · 指定建筑类别上色<br>`buildings.category_colors.fire.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 垃圾处理 · 自定义颜色<br>`buildings.category_colors.garbage.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 垃圾处理 · 指定建筑类别上色<br>`buildings.category_colors.garbage.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 医疗 · 自定义颜色<br>`buildings.category_colors.healthcare.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 医疗 · 指定建筑类别上色<br>`buildings.category_colors.healthcare.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 工业 · 自定义颜色<br>`buildings.category_colors.industrial.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 工业 · 指定建筑类别上色<br>`buildings.category_colors.industrial.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 维护 · 自定义颜色<br>`buildings.category_colors.maintenance.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 维护 · 指定建筑类别上色<br>`buildings.category_colors.maintenance.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 办公 · 自定义颜色<br>`buildings.category_colors.office.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 办公 · 指定建筑类别上色<br>`buildings.category_colors.office.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 公园 · 自定义颜色<br>`buildings.category_colors.park.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 公园 · 指定建筑类别上色<br>`buildings.category_colors.park.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 停车 · 自定义颜色<br>`buildings.category_colors.parking.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 停车 · 指定建筑类别上色<br>`buildings.category_colors.parking.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 警察 · 自定义颜色<br>`buildings.category_colors.police.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 警察 · 指定建筑类别上色<br>`buildings.category_colors.police.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 邮政与通信 · 自定义颜色<br>`buildings.category_colors.post_telecom.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 邮政与通信 · 指定建筑类别上色<br>`buildings.category_colors.post_telecom.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 监狱 · 自定义颜色<br>`buildings.category_colors.prison.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 监狱 · 指定建筑类别上色<br>`buildings.category_colors.prison.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 住宅 · 自定义颜色<br>`buildings.category_colors.residential.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 住宅 · 指定建筑类别上色<br>`buildings.category_colors.residential.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 交通 · 自定义颜色<br>`buildings.category_colors.transport.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 交通 · 指定建筑类别上色<br>`buildings.category_colors.transport.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 未分类 · 自定义颜色<br>`buildings.category_colors.unclassified.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 未分类 · 指定建筑类别上色<br>`buildings.category_colors.unclassified.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | **有变化** |
| 供水 · 自定义颜色<br>`buildings.category_colors.water.color` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | 相同 |
| 供水 · 指定建筑类别上色<br>`buildings.category_colors.water.enabled` | 轻简现代<br>关 | 开关 | 开 | 相同 | 相同 |
| 建筑填色方式<br>`buildings.color_mode` | 轻简现代<br>自动 POI 取色 `poi` | 统一填充、自动 POI 取色、分类自定义上色 | 统一填充 `uniform` | **有变化** |  |
| 统一建筑颜色<br>`buildings.default` | 轻简现代<br>`#DADCD5` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 地点着色对比度<br>`buildings.poi_tint.contrast` | 轻简现代<br>`0.38` | 0 至 1 比例 | `0.88` | **有变化** |  |

## PO 对象

这里的“物体填色”写入 `border`，在 PNG 中用于轮廓。“显示轮廓”在主题中是宽度。要调内部颜色，请更改对应类别的颜色。对象本身有染色时，还要看“着色浓度”。参阅[主题参数](Theme-Parameters.md#建筑和-po-对象)。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 物体填色<br>`procedural_objects.border` | 轻简现代<br>`#BDBDB5` | 颜色 | `#125FAD` | 相同 |
| 显示轮廓<br>`procedural_objects.border_width` | 轻简现代<br>约 0.9 | ≥ 0 px | `1.9` | 相同 |
| 建筑名<br>`procedural_objects.colors.building` | 轻简现代<br>`#EAEAE5` | 颜色 | `#125FAD` | 相同 |
| 几何<br>`procedural_objects.colors.geometry` | 轻简现代<br>`#DEDED8` | 颜色 | `#125FAD` | 相同 |
| 物件<br>`procedural_objects.colors.prop` | 轻简现代<br>`#E0E0D9` | 颜色 | `#125FAD` | 相同 |
| 标牌<br>`procedural_objects.colors.sign` | 轻简现代<br>`#D9BE8A` | 颜色 | `#125FAD` | 相同 |
| 街道设施<br>`procedural_objects.colors.street_furn` | 轻简现代<br>`#D8D8D1` | 颜色 | `#125FAD` | 相同 |
| 树木<br>`procedural_objects.colors.tree` | 轻简现代<br>`#AFDC8C` | 颜色 | `#125FAD` | 相同 |
| 未知<br>`procedural_objects.colors.unknown` | 轻简现代<br>`#DCDCD5` | 颜色 | `#125FAD` | 相同 |
| 着色浓度<br>`procedural_objects.custom_color_alpha` | 轻简现代<br>`0.85` | 0 至 1 比例 | `0.35` | 相同 |

## 道路

按道路等级和高度查找。轮廓宽度倍率仅在使用道路轮廓时生效，沿中心线绘制时另用线宽。隧道虚线列表依次指定实线和空白段。地面、桥梁、隧道可有不同配色。参阅[道路和轨道](Layer-Settings.md#调整道路轨道和路况)。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 景观道路 · 边框颜色<br>`roads.beautification.border` | 轻简现代<br>`#D5D5CE` | 颜色 | `#125FAD` | 相同 |
| 景观道路 · 边框宽度<br>`roads.beautification.border_width` | 轻简现代<br>`0.5` | ≥ 0 px | `1.5` | 相同 |
| 景观道路 · 填充色<br>`roads.beautification.fill` | 轻简现代<br>`#E6E5DD` | 颜色 | `#125FAD` | 相同 |
| 景观道路 · 轮廓宽度倍率<br>`roads.beautification.footprint_scale` | 轻简现代<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 景观道路 · 无轮廓时的线宽（px）<br>`roads.beautification.line_width` | 轻简现代<br>`1.697` | ≥ 0.000001 px | `2.697` | 相同 |
| 景观道路桥梁 · 边框颜色<br>`roads.beautification_elevated.border` | 明亮地图<br>`#E1E3E9` | 颜色 | `#125FAD` | 相同 |
| 景观道路桥梁 · 边框宽度<br>`roads.beautification_elevated.border_width` | 明亮地图<br>`2` | ≥ 0 px | `3` | 相同 |
| 景观道路桥梁 · 填充色<br>`roads.beautification_elevated.fill` | 明亮地图<br>`#F2F4F7` | 颜色 | `#125FAD` | 相同 |
| 景观道路桥梁 · 轮廓宽度倍率<br>`roads.beautification_elevated.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 景观道路桥梁 · 无轮廓时的线宽<br>`roads.beautification_elevated.line_width` | 明亮地图<br>`1.697` | ≥ 0.000001 px | `2.697` | 相同 |
| 景观道路隧道 · 边框颜色<br>`roads.beautification_tunnel.border` | 明亮地图<br>`#E1E3E9` | 颜色 | `#125FAD` | 相同 |
| 景观道路隧道 · 边框宽度<br>`roads.beautification_tunnel.border_width` | 明亮地图<br>`1.6` | ≥ 0 px | `2.6` | 相同 |
| 景观道路隧道 · 虚线（实线/空白）<br>`roads.beautification_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 景观道路隧道 · 填充色<br>`roads.beautification_tunnel.fill` | 明亮地图<br>`#EEF0F3` | 颜色 | `#125FAD` | 相同 |
| 景观道路隧道 · 轮廓宽度倍率<br>`roads.beautification_tunnel.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 景观道路隧道 · 无轮廓时的线宽<br>`roads.beautification_tunnel.line_width` | 明亮地图<br>`1.697` | ≥ 0.000001 px | `2.697` | 相同 |
| 支路 · 边框颜色<br>`roads.branch.border` | 轻简现代<br>`#C4C8C0` | 颜色 | `#125FAD` | **有变化** |
| 支路 · 边框宽度<br>`roads.branch.border_width` | 轻简现代<br>`0.8` | ≥ 0 px | `1.8` | **有变化** |
| 支路 · 填充色<br>`roads.branch.fill` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | **有变化** |
| 支路 · 轮廓宽度倍率<br>`roads.branch.footprint_scale` | 轻简现代<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 支路 · 无轮廓时的线宽（px）<br>`roads.branch.line_width` | 轻简现代<br>`2.9` | ≥ 0.000001 px | `3.9` | 相同 |
| 支路桥梁 · 边框颜色<br>`roads.branch_elevated.border` | 明亮地图<br>`#B9BEC8` | 颜色 | `#125FAD` | **有变化** |
| 支路桥梁 · 边框宽度<br>`roads.branch_elevated.border_width` | 明亮地图<br>约 3.4 | ≥ 0 px | `4.4` | **有变化** |
| 支路桥梁 · 填充色<br>`roads.branch_elevated.fill` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | **有变化** |
| 支路桥梁 · 轮廓宽度倍率<br>`roads.branch_elevated.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 支路桥梁 · 无轮廓时的线宽<br>`roads.branch_elevated.line_width` | 明亮地图<br>`2.9` | ≥ 0.000001 px | `3.9` | 相同 |
| 支路隧道 · 边框颜色<br>`roads.branch_tunnel.border` | 明亮地图<br>`#C3C8D2` | 颜色 | `#125FAD` | 相同 |
| 支路隧道 · 边框宽度<br>`roads.branch_tunnel.border_width` | 明亮地图<br>`2.6` | ≥ 0 px | `3.6` | 相同 |
| 支路隧道 · 虚线（实线/空白）<br>`roads.branch_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 支路隧道 · 填充色<br>`roads.branch_tunnel.fill` | 明亮地图<br>`#FAFAFC` | 颜色 | `#125FAD` | 相同 |
| 支路隧道 · 轮廓宽度倍率<br>`roads.branch_tunnel.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 支路隧道 · 无轮廓时的线宽<br>`roads.branch_tunnel.line_width` | 明亮地图<br>`2.9` | ≥ 0.000001 px | `3.9` | 相同 |
| 高速公路 · 边框颜色<br>`roads.highway.border` | 轻简现代<br>`#8995A7` | 颜色 | `#125FAD` | **有变化** |
| 高速公路 · 边框宽度<br>`roads.highway.border_width` | 轻简现代<br>`1.5` | ≥ 0 px | `2.5` | **有变化** |
| 高速公路 · 填充色<br>`roads.highway.fill` | 轻简现代<br>`#A4ADBD` | 颜色 | `#125FAD` | **有变化** |
| 高速公路 · 轮廓宽度倍率<br>`roads.highway.footprint_scale` | 轻简现代<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 高速公路 · 无轮廓时的线宽（px）<br>`roads.highway.line_width` | 轻简现代<br>`3.8` | ≥ 0.000001 px | `4.8` | 相同 |
| 高速公路桥梁 · 边框颜色<br>`roads.highway_elevated.border` | 明亮地图<br>`#AFB1B7` | 颜色 | `#125FAD` | **有变化** |
| 高速公路桥梁 · 边框宽度<br>`roads.highway_elevated.border_width` | 明亮地图<br>`4` | ≥ 0 px | `5` | **有变化** |
| 高速公路桥梁 · 填充色<br>`roads.highway_elevated.fill` | 明亮地图<br>`#CDCFD5` | 颜色 | `#125FAD` | **有变化** |
| 高速公路桥梁 · 轮廓宽度倍率<br>`roads.highway_elevated.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 高速公路桥梁 · 无轮廓时的线宽<br>`roads.highway_elevated.line_width` | 明亮地图<br>`3.8` | ≥ 0.000001 px | `4.8` | 相同 |
| 高速公路隧道 · 边框颜色<br>`roads.highway_tunnel.border` | 明亮地图<br>`#AFB1B7` | 颜色 | `#125FAD` | 相同 |
| 高速公路隧道 · 边框宽度<br>`roads.highway_tunnel.border_width` | 明亮地图<br>`3.3` | ≥ 0 px | `4.3` | 相同 |
| 高速公路隧道 · 虚线（实线/空白）<br>`roads.highway_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 高速公路隧道 · 填充色<br>`roads.highway_tunnel.fill` | 明亮地图<br>`#D2D4D9` | 颜色 | `#125FAD` | 相同 |
| 高速公路隧道 · 轮廓宽度倍率<br>`roads.highway_tunnel.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 高速公路隧道 · 无轮廓时的线宽<br>`roads.highway_tunnel.line_width` | 明亮地图<br>`3.8` | ≥ 0.000001 px | `4.8` | 相同 |
| 主干道路 · 边框颜色<br>`roads.main.border` | 轻简现代<br>`#ADB6C2` | 颜色 | `#125FAD` | **有变化** |
| 主干道路 · 边框宽度<br>`roads.main.border_width` | 轻简现代<br>`1.2` | ≥ 0 px | `2.2` | **有变化** |
| 主干道路 · 填充色<br>`roads.main.fill` | 轻简现代<br>`#D1D7DF` | 颜色 | `#125FAD` | **有变化** |
| 主干道路 · 轮廓宽度倍率<br>`roads.main.footprint_scale` | 轻简现代<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 主干道路 · 无轮廓时的线宽（px）<br>`roads.main.line_width` | 轻简现代<br>`5.3` | ≥ 0.000001 px | `6.3` | 相同 |
| 主干道路桥梁 · 边框颜色<br>`roads.main_elevated.border` | 明亮地图<br>`#B5BBC5` | 颜色 | `#125FAD` | **有变化** |
| 主干道路桥梁 · 边框宽度<br>`roads.main_elevated.border_width` | 明亮地图<br>约 3.7 | ≥ 0 px | 约 4.7 | **有变化** |
| 主干道路桥梁 · 填充色<br>`roads.main_elevated.fill` | 明亮地图<br>`#ECEEF2` | 颜色 | `#125FAD` | **有变化** |
| 主干道路桥梁 · 轮廓宽度倍率<br>`roads.main_elevated.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 主干道路桥梁 · 无轮廓时的线宽<br>`roads.main_elevated.line_width` | 明亮地图<br>`5.3` | ≥ 0.000001 px | `6.3` | 相同 |
| 主干道路隧道 · 边框颜色<br>`roads.main_tunnel.border` | 明亮地图<br>`#BAC0CA` | 颜色 | `#125FAD` | **有变化** |
| 主干道路隧道 · 边框宽度<br>`roads.main_tunnel.border_width` | 明亮地图<br>约 2.9 | ≥ 0 px | 约 3.9 | **有变化** |
| 主干道路隧道 · 虚线（实线/空白）<br>`roads.main_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 主干道路隧道 · 填充色<br>`roads.main_tunnel.fill` | 明亮地图<br>`#F0F1F4` | 颜色 | `#125FAD` | **有变化** |
| 主干道路隧道 · 轮廓宽度倍率<br>`roads.main_tunnel.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | **有变化** |
| 主干道路隧道 · 无轮廓时的线宽<br>`roads.main_tunnel.line_width` | 明亮地图<br>`5.3` | ≥ 0.000001 px | `6.3` | 相同 |
| 道路不透明度<br>`roads.opacity` | 轻简现代<br>`1` | 0 至 1 比例 | `0.5` | **有变化** |
| 护岸 · 边框颜色<br>`roads.quay.border` | 轻简现代<br>`#D5D5CE` | 颜色 | `#125FAD` | 相同 |
| 护岸 · 边框宽度<br>`roads.quay.border_width` | 轻简现代<br>`0.5` | ≥ 0 px | `1.5` | 相同 |
| 护岸 · 填充色<br>`roads.quay.fill` | 轻简现代<br>`#E6E5DD` | 颜色 | `#125FAD` | 相同 |
| 护岸 · 轮廓宽度倍率<br>`roads.quay.footprint_scale` | 轻简现代<br>`0.5` | ≥ 0.000001 比例 | `1.5` | 相同 |
| 护岸 · 无轮廓时的线宽（px）<br>`roads.quay.line_width` | 轻简现代<br>约 5.688889 | ≥ 0.000001 px | 约 6.688889 | 相同 |
| 护岸桥梁 · 边框颜色<br>`roads.quay_elevated.border` | 明亮地图<br>`#E1E3E9` | 颜色 | `#125FAD` | 相同 |
| 护岸桥梁 · 边框宽度<br>`roads.quay_elevated.border_width` | 明亮地图<br>`2` | ≥ 0 px | `3` | 相同 |
| 护岸桥梁 · 填充色<br>`roads.quay_elevated.fill` | 明亮地图<br>`#F2F4F7` | 颜色 | `#125FAD` | 相同 |
| 护岸桥梁 · 轮廓宽度倍率<br>`roads.quay_elevated.footprint_scale` | 明亮地图<br>`0.5` | ≥ 0.000001 比例 | `1.5` | 相同 |
| 护岸桥梁 · 无轮廓时的线宽<br>`roads.quay_elevated.line_width` | 明亮地图<br>约 5.688889 | ≥ 0.000001 px | 约 6.688889 | 相同 |
| 护岸隧道 · 边框颜色<br>`roads.quay_tunnel.border` | 明亮地图<br>`#E1E3E9` | 颜色 | `#125FAD` | 相同 |
| 护岸隧道 · 边框宽度<br>`roads.quay_tunnel.border_width` | 明亮地图<br>`1.6` | ≥ 0 px | `2.6` | 相同 |
| 护岸隧道 · 虚线（实线/空白）<br>`roads.quay_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 护岸隧道 · 填充色<br>`roads.quay_tunnel.fill` | 明亮地图<br>`#EEF0F3` | 颜色 | `#125FAD` | 相同 |
| 护岸隧道 · 轮廓宽度倍率<br>`roads.quay_tunnel.footprint_scale` | 明亮地图<br>`0.5` | ≥ 0.000001 比例 | `1.5` | 相同 |
| 护岸隧道 · 无轮廓时的线宽<br>`roads.quay_tunnel.line_width` | 明亮地图<br>约 5.688889 | ≥ 0.000001 px | 约 6.688889 | 相同 |
| 特殊道路 · 边框颜色<br>`roads.special.border` | 轻简现代<br>`#C3C8D2` | 颜色 | `#125FAD` | 相同 |
| 特殊道路 · 边框宽度<br>`roads.special.border_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 |
| 特殊道路 · 填充色<br>`roads.special.fill` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 特殊道路 · 轮廓宽度倍率<br>`roads.special.footprint_scale` | 轻简现代<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 特殊道路 · 无轮廓时的线宽（px）<br>`roads.special.line_width` | 轻简现代<br>`8.90003` | ≥ 0.000001 px | `9.90003` | 相同 |
| 特殊道路桥梁 · 边框颜色<br>`roads.special_elevated.border` | 明亮地图<br>`#B9BEC8` | 颜色 | `#125FAD` | 相同 |
| 特殊道路桥梁 · 边框宽度<br>`roads.special_elevated.border_width` | 明亮地图<br>约 3.4 | ≥ 0 px | `4.4` | 相同 |
| 特殊道路桥梁 · 填充色<br>`roads.special_elevated.fill` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 特殊道路桥梁 · 轮廓宽度倍率<br>`roads.special_elevated.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 特殊道路桥梁 · 无轮廓时的线宽<br>`roads.special_elevated.line_width` | 明亮地图<br>`8.90003` | ≥ 0.000001 px | `9.90003` | 相同 |
| 特殊道路隧道 · 边框颜色<br>`roads.special_tunnel.border` | 明亮地图<br>`#C3C8D2` | 颜色 | `#125FAD` | 相同 |
| 特殊道路隧道 · 边框宽度<br>`roads.special_tunnel.border_width` | 明亮地图<br>`2.6` | ≥ 0 px | `3.6` | 相同 |
| 特殊道路隧道 · 虚线（实线/空白）<br>`roads.special_tunnel.dash` | 明亮地图<br>`1.5`、`2` | 实线和空白 | `5`、`3` | 相同 |
| 特殊道路隧道 · 填充色<br>`roads.special_tunnel.fill` | 明亮地图<br>`#FAFAFC` | 颜色 | `#125FAD` | 相同 |
| 特殊道路隧道 · 轮廓宽度倍率<br>`roads.special_tunnel.footprint_scale` | 明亮地图<br>`1` | ≥ 0.000001 比例 | `2` | 相同 |
| 特殊道路隧道 · 无轮廓时的线宽<br>`roads.special_tunnel.line_width` | 明亮地图<br>`8.90003` | ≥ 0.000001 px | `9.90003` | 相同 |

## 铁路

轨道底色、芯线和装饰分别绘制。车站宽度用于站内轨道。横向装饰的长度、宽度与间距一起决定其形状。线路叠加的颜色请在[公共交通图](Public-Transit.md)中调整。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 缆车 · 芯线色<br>`railway.cablecar.dash` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 缆车 · 虚线笔宽<br>`railway.cablecar.dash_width` | 轻简现代<br>`2` | ≥ 0 px | `3` | 相同 |
| 缆车 · 装饰长度<br>`railway.cablecar.decoration_length` | 轻简现代<br>`2.2` | ≥ 0 px | `3.2` | 相同 |
| 缆车 · 装饰间距<br>`railway.cablecar.decoration_span` | 轻简现代<br>`14` | ≥ 0 px | `15` | 相同 |
| 缆车 · 装饰宽度<br>`railway.cablecar.decoration_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 |
| 缆车 · 线条色<br>`railway.cablecar.line` | 轻简现代<br>`#182023` | 颜色 | `#125FAD` | 相同 |
| 缆车 · 车站线宽<br>`railway.cablecar.station_width` | 轻简现代<br>`2.2` | ≥ 0 px | `3.2` | 相同 |
| 缆车 · 宽度<br>`railway.cablecar.width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 |
| 启用<br>`railway.enabled` | 明亮地图<br>开 | 开关 | 关 | **有变化** |
| 地铁 · 芯线色<br>`railway.metro.dash` | 轻简现代<br>`#F4DCEA` | 颜色 | `#125FAD` | **有变化** |
| 地铁 · 虚线笔宽<br>`railway.metro.dash_width` | 轻简现代<br>`0.85` | ≥ 0 px | `1.85` | **有变化** |
| 地铁 · 线条色<br>`railway.metro.line` | 轻简现代<br>`#714269` | 颜色 | `#125FAD` | **有变化** |
| 地铁 · 透明度<br>`railway.metro.line.alpha` | 明亮地图<br>`180` | 0 至 255 （不透明度） | `181` | **有变化** |
| 地铁 · 颜色<br>`railway.metro.line.color` | 明亮地图<br>`#AA82AA` | 颜色 | `#125FAD` | **有变化** |
| 地铁 · 虚线间隔<br>`railway.metro.pattern` | 轻简现代<br>`2.5`、`3` | 实线和空白 | `5`、`3` | **有变化** |
| 地铁 · 车站线宽<br>`railway.metro.station_width` | 轻简现代<br>`3.4` | ≥ 0 px | `4.4` | 相同 |
| 地铁 · 宽度<br>`railway.metro.width` | 轻简现代<br>`1.9` | ≥ 0 px | `2.9` | **有变化** |
| 单轨 · 连续芯线<br>`railway.monorail.continuous_core` | 轻简现代<br>开 | 开关 | 关 | 相同 |
| 单轨 · 芯线色<br>`railway.monorail.dash` | 轻简现代<br>`#ADC4C2` | 颜色 | `#125FAD` | 相同 |
| 单轨 · 虚线笔宽<br>`railway.monorail.dash_width` | 轻简现代<br>`0.85` | ≥ 0 px | `1.85` | 相同 |
| 单轨 · 装饰长度<br>`railway.monorail.decoration_length` | 明亮地图<br>`2` | ≥ 0 px | `3` | 相同 |
| 单轨 · 装饰间距<br>`railway.monorail.decoration_span` | 明亮地图<br>`27` | ≥ 0 px | `28` | 相同 |
| 单轨 · 装饰宽度<br>`railway.monorail.decoration_width` | 明亮地图<br>`1.2` | ≥ 0 px | `2.2` | 相同 |
| 单轨 · 线条色<br>`railway.monorail.line` | 轻简现代<br>`#263F4A` | 颜色 | `#125FAD` | 相同 |
| 单轨 · 站内绘制芯线<br>`railway.monorail.station_core` | 轻简现代<br>开 | 开关 | 关 | 相同 |
| 单轨 · 车站线宽<br>`railway.monorail.station_width` | 轻简现代<br>`3.8` | ≥ 0 px | `4.8` | 相同 |
| 单轨 · 宽度<br>`railway.monorail.width` | 轻简现代<br>`2.5` | ≥ 0 px | `3.5` | 相同 |
| 火车 · 芯线色<br>`railway.train.dash` | 轻简现代<br>`#FFFDF3` | 颜色 | `#125FAD` | **有变化** |
| 火车 · 虚线笔宽<br>`railway.train.dash_width` | 轻简现代<br>`1.2` | ≥ 0 px | `2.2` | **有变化** |
| 火车 · 线条色<br>`railway.train.line` | 轻简现代<br>`#495963` | 颜色 | `#125FAD` | **有变化** |
| 火车 · 虚线间隔<br>`railway.train.pattern` | 轻简现代<br>`3`、`4` | 实线和空白 | `5`、`3` | **有变化** |
| 火车 · 站内绘制芯线<br>`railway.train.station_core` | 轻简现代<br>开 | 开关 | 关 | 相同 |
| 火车 · 车站线宽<br>`railway.train.station_width` | 轻简现代<br>`4.4` | ≥ 0 px | `5.4` | 相同 |
| 火车 · 宽度<br>`railway.train.width` | 轻简现代<br>`2.7` | ≥ 0 px | `3.7` | **有变化** |
| 电车 · 芯线色<br>`railway.tram.dash` | 轻简现代<br>`#F2D0A2` | 颜色 | `#125FAD` | 相同 |
| 电车 · 虚线笔宽<br>`railway.tram.dash_width` | 轻简现代<br>`0.65` | ≥ 0 px | `1.65` | 相同 |
| 电车 · 线条色<br>`railway.tram.line` | 轻简现代<br>`#31200F` | 颜色 | `#125FAD` | 相同 |
| 电车 · 虚线间隔<br>`railway.tram.pattern` | 轻简现代<br>`3`、`7` | 实线和空白 | `5`、`3` | 相同 |
| 电车 · 道路上的电车外框色<br>`railway.tram.road_casing` | 轻简现代<br>`#392A21` | 颜色 | `#125FAD` | 相同 |
| 电车 · 电车外框宽度<br>`railway.tram.road_casing_width` | 轻简现代<br>`2.1` | ≥ 0 px | `3.1` | 相同 |
| 高速公路上的电车线色<br>`railway.tram.road_line.highway` | 城市白图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 电车 · 车站线宽<br>`railway.tram.station_width` | 轻简现代<br>`2` | ≥ 0 px | `3` | 相同 |
| 电车 · 宽度<br>`railway.tram.width` | 轻简现代<br>`1.1` | ≥ 0 px | `2.1` | 相同 |

## 路况

对应三档路况的颜色。仅有道路几何信息时，改变颜色不会补齐路况数据。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 拥堵<br>`traffic.busy` | 轻简现代<br>`#D85B4A` | 颜色 | `#125FAD` | **有变化** |
| 畅通<br>`traffic.free` | 轻简现代<br>`#61A96A` | 颜色 | `#125FAD` | **有变化** |
| 缓行<br>`traffic.slow` | 轻简现代<br>`#E6B54D` | 颜色 | `#125FAD` | **有变化** |

## 标注

文字总开关、名称类型和可用空间共同决定是否绘制。道路有分级尺寸时优先使用。PNG 中的路名间隔取设定间隔与文字宽度乘间隔系数两者中的较大值。未在此排版分支确认 `road_min_gap` 或 `name_z` 单独控制显示。参阅[调整名称](Themes-and-Layers.md#只显示需要的名称)。

末列为 2048 px 的复测结果。开启文字总开关、道路名称、行政区划名称和游戏自动道路名。空白表示没有复测。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px | 2048 px |
| --- | --- | --- | --- | --- | --- |
| 建筑文字颜色<br>`labels.building.color` | 轻简现代<br>`#596574` | 颜色 | `#125FAD` | 相同 |  |
| 建筑字体<br>`labels.building.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | 相同 |  |
| 建筑文字字号<br>`labels.building.size` | 轻简现代<br>`16` | ≥ 0 px | `17` | 相同 |  |
| 建筑文字描边颜色<br>`labels.building.stroke` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |  |
| 建筑文字描边宽度<br>`labels.building.stroke_width` | 明亮地图<br>`2.4` | ≥ 0 px | `3.4` | 相同 |  |
| 加粗<br>`labels.district.bold` | 轻简现代<br>开 | 开关 | 关 | 相同 | **有变化** |
| 区划文字颜色<br>`labels.district.color` | 轻简现代<br>`#344054` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 行政区字体<br>`labels.district.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | 相同 | **有变化** |
| 区划文字字号<br>`labels.district.size` | 轻简现代<br>`20.4` | ≥ 0 px | `21.4` | 相同 | **有变化** |
| 行政区文字描边颜色<br>`labels.district.stroke` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 光晕柔化<br>`labels.district.stroke_blur` | 轻简现代<br>`0` | ≥ 0 px | `1` | 相同 | **有变化** |
| 行政区文字描边宽度<br>`labels.district.stroke_width` | 轻简现代<br>`3.2` | ≥ 0 px | `4.2` | 相同 | 相同 |
| 内边距<br>`labels.padding` | 轻简现代<br>`4` | ≥ 0 px | `5` | 相同 |  |
| 园区文字颜色<br>`labels.park.color` | 轻简现代<br>`#557D52` | 颜色 | `#125FAD` | 相同 |  |
| 园区字体<br>`labels.park.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | 相同 |  |
| 园区文字字号<br>`labels.park.size` | 轻简现代<br>`14` | ≥ 0 px | `15` | 相同 |  |
| 功能区文字描边颜色<br>`labels.park.stroke` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |  |
| 功能区文字描边宽度<br>`labels.park.stroke_width` | 轻简现代<br>`1.5` | ≥ 0 px | `2.5` | 相同 |  |
| 景观道路路名 · 文字大小<br>`labels.road.by_level.beautification.size` | 轻简现代<br>`5.25` | ≥ 0 px | `6.25` | 相同 | 相同 |
| 景观道路路名 · 描边宽度<br>`labels.road.by_level.beautification.stroke_width` | 轻简现代<br>`0.75` | ≥ 0 px | `1.75` | 相同 | 相同 |
| 高速公路路名 · 文字大小<br>`labels.road.by_level.highway.size` | 轻简现代<br>约 11.2 | ≥ 0 px | 约 12.2 | 相同 | 相同 |
| 高速公路路名 · 描边宽度<br>`labels.road.by_level.highway.stroke_width` | 轻简现代<br>`1.6` | ≥ 0 px | `2.6` | 相同 | 相同 |
| 主干道路路名 · 文字大小<br>`labels.road.by_level.main.size` | 轻简现代<br>`8.75` | ≥ 0 px | `9.75` | 相同 | 相同 |
| 主干道路路名 · 描边宽度<br>`labels.road.by_level.main.stroke_width` | 轻简现代<br>`1.25` | ≥ 0 px | `2.25` | 相同 | 相同 |
| 护岸路名 · 文字大小<br>`labels.road.by_level.quay.size` | 轻简现代<br>`5.25` | ≥ 0 px | `6.25` | 相同 | 相同 |
| 护岸路名 · 描边宽度<br>`labels.road.by_level.quay.stroke_width` | 轻简现代<br>`0.75` | ≥ 0 px | `1.75` | 相同 | 相同 |
| 特殊道路路名 · 文字大小<br>`labels.road.by_level.special.size` | 轻简现代<br>`5.25` | ≥ 0 px | `6.25` | 相同 | 相同 |
| 特殊道路路名 · 描边宽度<br>`labels.road.by_level.special.stroke_width` | 轻简现代<br>`0.75` | ≥ 0 px | `1.75` | 相同 | 相同 |
| 道路文字颜色<br>`labels.road.color` | 轻简现代<br>`#566579` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 道路字体<br>`labels.road.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | 相同 | **有变化** |
| 步行/自行车道 · 路名缩放参数<br>`labels.road.name_z.beautification` | 明亮地图<br>`2.4` | 0 至 50 | `3.4` | 相同 | 相同 |
| 支路 · 路名缩放参数<br>`labels.road.name_z.branch` | 明亮地图<br>`1.6` | 0 至 50 | `2.6` | 相同 | 相同 |
| 高速/快速路 · 路名缩放参数<br>`labels.road.name_z.highway` | 明亮地图<br>`0.8` | 0 至 50 | `1.8` | 相同 | 相同 |
| 主路 · 路名缩放参数<br>`labels.road.name_z.main` | 明亮地图<br>`1.2` | 0 至 50 | `2.2` | 相同 | 相同 |
| 特殊道路 · 路名缩放参数<br>`labels.road.name_z.special` | 明亮地图<br>`2.4` | 0 至 50 | `3.4` | 相同 | 相同 |
| 道路文字字号<br>`labels.road.size` | 轻简现代<br>`7` | ≥ 0 px | `8` | 相同 | 相同 |
| 道路文字描边颜色<br>`labels.road.stroke` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 | **有变化** |
| 光晕柔化<br>`labels.road.stroke_blur` | 轻简现代<br>`0` | ≥ 0 px | `1` | 相同 | **有变化** |
| 道路文字描边宽度<br>`labels.road.stroke_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 | **有变化** |
| 路名最小间距<br>`labels.road_min_gap` | 明亮地图<br>`240` | 10 至 20000 | `241` | 相同 |  |
| 路名间隔<br>`labels.road_repeat` | 轻简现代<br>`400` | ≥ 0 px | `401` | 相同 | **有变化** |
| 路名间隔系数<br>`labels.road_repeat_ratio` | 明亮地图<br>`3`（超出） | 10 至 20000 | `10` | 相同 | **有变化** |
| 站点文字颜色<br>`labels.stop.color` | 轻简现代<br>`#2F6FA3` | 颜色 | `#125FAD` | 相同 |  |
| 站点字体<br>`labels.stop.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | 相同 |  |
| 站点文字字号<br>`labels.stop.size` | 轻简现代<br>`20` | ≥ 0 px | `21` | 相同 |  |
| 站点文字描边颜色<br>`labels.stop.stroke` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |  |
| 站点文字描边宽度<br>`labels.stop.stroke_width` | 明亮地图<br>`3` | ≥ 0 px | `4` | 相同 |  |

## 地点图标

圆点直径用于白底圆点。名称偏移改变名称与图标的相对位置，避让留白影响相邻名称或图标能否同时显示。要控制整体疏密，请看[地点显示](Preview-and-Places.md)。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 绘制白底圆点<br>`poi_icons.bg_circle` | 轻简现代<br>关 | 开关 | 开 | **有变化** |
| 白底圆点直径<br>`poi_icons.bg_circle_size` | 轻简现代<br>`26` | ≥ 0 px | — | — |
| 地点名称字体<br>`poi_icons.font` | 轻简现代<br>`SimHei` | 字体 | `Microsoft YaHei` | **有变化** |
| 图标间距<br>`poi_icons.icon_gap` | 轻简现代<br>`3` | ≥ 0 px | `4` | 相同 |
| 图标大小<br>`poi_icons.icon_size` | 轻简现代<br>`24` | ≥ 0 px | `25` | **有变化** |
| 名称颜色<br>`poi_icons.name_color` | 卫星暖色<br>`#F7F4EA` | 颜色 | `#125FAD` | **有变化** |
| 名称偏移<br>`poi_icons.name_offset` | 轻简现代<br>`3` | px | `4` | **有变化** |
| 名称避让留白<br>`poi_icons.name_padding` | 轻简现代<br>`4` | ≥ 0 px | `5` | **有变化** |
| 地点名称字号<br>`poi_icons.name_size` | 轻简现代<br>`13` | ≥ 0 px | `14` | **有变化** |
| 地点名称描边颜色<br>`poi_icons.name_stroke` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 名称描边（px）<br>`poi_icons.name_stroke_width` | 轻简现代<br>`2` | ≥ 0 px | `3` | **有变化** |
| 图标避让留白<br>`poi_icons.symbol_padding` | 轻简现代<br>`2` | ≥ 0 px | `3` | **有变化** |

## 线路和站点

按交通类型查找对应的宽度、颜色和虚线。实际线路还受视图选择、线路配色和站点设置影响。“站距”等主题参数不能代替[地铁示意图](Transit-Diagrams.md)生成面板的初始值。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 自动配色<br>`transports.auto_color` | 轻简现代<br>关 | 开关 | 开 | 相同 |
| 启用的交通类型<br>`transports.enabled` | 轻简现代<br>`Metro`、`Train`、`Monorail`、`Tram`、`CableCar`、`Ship`、`Ferry`、`Bus`、`Trolleybus`、`Airplane`、`Helicopter` | 交通类型 | `Train`、`Monorail`、`Tram`、`CableCar`、`Ship`、`Ferry`、`Bus`、`Trolleybus`、`Airplane`、`Helicopter` | 相同 |
| 浅色轮廓宽度<br>`transports.line.light_outline.width` | 轻简现代<br>`2.4` | 0 至 50 px | `3.4` | 相同 |
| 八方向布局<br>`transports.octilinear` | 明亮地图<br>开 | 开关 | 关 | 相同 |
| 平行间距<br>`transports.schematic.parallel_gap` | 明亮地图<br>`1.8`（超出） | 10 至 20000 | `10` | 相同 |
| 站距<br>`transports.schematic.spacing` | 明亮地图<br>`400` | 0 至 2000 | `401` | 相同 |
| 弯曲平滑度（采样数）<br>`transports.smooth` | 轻简现代<br>`10` | 0 至 200 采样数 | `11` | 相同 |
| 站点 · 边框宽度<br>`transports.station.border_width` | 轻简现代<br>`2` | ≥ 0 px | `3` | **有变化** |
| 站点 · 站点直径 (px)<br>`transports.station.diameter` | 轻简现代<br>`15` | ≥ 0.000001 px | `16` | **有变化** |
| 站点 · 站点圆圈<br>`transports.station.enabled` | 明亮地图<br>关 | 开关 | 开 | 相同 |
| 站点 · 填充色<br>`transports.station.fill` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | **有变化** |
| 站点 · 合并公交电车<br>`transports.station.merge_bus_tram` | 明亮地图<br>开 | 开关 | 关 | 相同 |
| 站点 · 就近合并<br>`transports.station.merge_enabled` | 明亮地图<br>开 | 开关 | 关 | 相同 |
| 站点 · 合并半径<br>`transports.station.merge_range` | 明亮地图<br>`48` | 0 至 50 米 | `49` | 相同 |
| 站点 · 合并火车地铁<br>`transports.station.merge_train_metro` | 明亮地图<br>关 | 开关 | 开 | 相同 |
| 站点 · 显示缩放门槛<br>`transports.station.min_zoom` | 明亮地图<br>`0.5` | 0 至 50 | `1.5` | 相同 |
| 站名 · 间距<br>`transports.station.names.gap` | 轻简现代<br>`5` | ≥ 0 px | `6` | 相同 |
| 站名 · 文字大小<br>`transports.station.names.size` | 轻简现代<br>`11` | ≥ 0 px | `12` | 相同 |
| 站名 · 描边宽度<br>`transports.station.names.stroke_width` | 轻简现代<br>`1` | ≥ 0 px | `2` | 相同 |
| 站点 · 描边色<br>`transports.station.outline` | 明亮地图<br>`#3A3F4A` | 颜色 | `#125FAD` | **有变化** |
| 飞机 · 颜色<br>`transports.types.Airplane.color` | 轻简现代<br>`#8F98A6` | 颜色 | `#125FAD` | 相同 |
| 飞机 · 虚线（实线/空白）<br>`transports.types.Airplane.dash` | 轻简现代<br>`10`、`8` | 实线和空白 | `5`、`3` | 相同 |
| 飞机 · 宽度<br>`transports.types.Airplane.width` | 轻简现代<br>`2.1` | ≥ 0 px | `3.1` | 相同 |
| 公交 · 颜色<br>`transports.types.Bus.color` | 轻简现代<br>`#5C6670` | 颜色 | `#125FAD` | 相同 |
| 公交 · 虚线（实线/空白）<br>`transports.types.Bus.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | **有变化** |
| 公交 · 宽度<br>`transports.types.Bus.width` | 轻简现代<br>`1.875` | ≥ 0 px | `2.875` | **有变化** |
| 缆车 · 虚线（实线/空白）<br>`transports.types.CableCar.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | 相同 |
| 缆车 · 宽度<br>`transports.types.CableCar.width` | 轻简现代<br>`2.1` | ≥ 0 px | `3.1` | 相同 |
| 渡轮 · 颜色<br>`transports.types.Ferry.color` | 轻简现代<br>`#3F7FBF` | 颜色 | `#125FAD` | 相同 |
| 渡轮 · 虚线（实线/空白）<br>`transports.types.Ferry.dash` | 轻简现代<br>`8`、`6` | 实线和空白 | `5`、`3` | **有变化** |
| 渡轮 · 宽度<br>`transports.types.Ferry.width` | 轻简现代<br>`2.325` | ≥ 0 px | `3.325` | **有变化** |
| 直升机 · 颜色<br>`transports.types.Helicopter.color` | 轻简现代<br>`#8F98A6` | 颜色 | `#125FAD` | 相同 |
| 直升机 · 虚线（实线/空白）<br>`transports.types.Helicopter.dash` | 轻简现代<br>`6`、`6` | 实线和空白 | `5`、`3` | 相同 |
| 直升机 · 宽度<br>`transports.types.Helicopter.width` | 轻简现代<br>约 1.65 | ≥ 0 px | 约 2.65 | 相同 |
| 地铁 · 虚线（实线/空白）<br>`transports.types.Metro.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | **有变化** |
| 地铁 · 宽度<br>`transports.types.Metro.width` | 轻简现代<br>`2.55` | ≥ 0 px | `3.55` | **有变化** |
| 单轨 · 虚线（实线/空白）<br>`transports.types.Monorail.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | 相同 |
| 单轨 · 宽度<br>`transports.types.Monorail.width` | 轻简现代<br>`2.25` | ≥ 0 px | `3.25` | 相同 |
| 渡轮 · 颜色<br>`transports.types.Ship.color` | 轻简现代<br>`#3F7FBF` | 颜色 | `#125FAD` | 相同 |
| 渡轮 · 虚线（实线/空白）<br>`transports.types.Ship.dash` | 轻简现代<br>`8`、`6` | 实线和空白 | `5`、`3` | 相同 |
| 渡轮 · 宽度<br>`transports.types.Ship.width` | 轻简现代<br>`2.325` | ≥ 0 px | `3.325` | 相同 |
| 火车 · 虚线（实线/空白）<br>`transports.types.Train.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | **有变化** |
| 火车 · 宽度<br>`transports.types.Train.width` | 轻简现代<br>`2.7` | ≥ 0 px | `3.7` | **有变化** |
| 电车 · 虚线（实线/空白）<br>`transports.types.Tram.dash` | 轻简现代<br>空列表 | 实线和空白 | `5`、`3` | 相同 |
| 电车 · 宽度<br>`transports.types.Tram.width` | 轻简现代<br>`2.1` | ≥ 0 px | `3.1` | 相同 |
| 无轨电车 · 颜色<br>`transports.types.Trolleybus.color` | 轻简现代<br>`#7C8590` | 颜色 | `#125FAD` | 相同 |
| 无轨电车 · 虚线（实线/空白）<br>`transports.types.Trolleybus.dash` | 轻简现代<br>`4`、`4` | 实线和空白 | `5`、`3` | 相同 |
| 无轨电车 · 宽度<br>`transports.types.Trolleybus.width` | 轻简现代<br>`1.875` | ≥ 0 px | `2.875` | 相同 |
| 线路粗细<br>`transports.width` | 轻简现代<br>`2.55` | ≥ 0 px | `3.55` | 相同 |

## 线路标签

普通地图的线路徽章按间隔、间距和数量限制排布。公共交通图另用下节的候选点布局。色块、阴影、标题等旧字段可出现在主题数据中，不能只凭字段存在推断它会更改当前徽章。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 标签底色<br>`transports.label.bg` | 轻简现代<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 圆角<br>`transports.label.border_radius` | 轻简现代<br>`27` | 0 至 50 px | `28` | 相同 |
| 边框宽度<br>`transports.label.border_width` | 轻简现代<br>`1.5` | ≥ 0 px | `2.5` | 相同 |
| 截取徽章时的留白<br>`transports.label.capture_padding` | 轻简现代<br>`3` | ≥ 0 px | `4` | 相同 |
| 列间距<br>`transports.label.column_gap` | 轻简现代<br>`84` | 10 至 20000 | `85` | 相同 |
| 启用线路标签<br>`transports.label.enabled` | 轻简现代<br>开 | 开关 | 关 | 相同 |
| 字体<br>`transports.label.font` | 轻简现代<br>`SimHei` | 字体 | `Microsoft YaHei` | **有变化** |
| 间距<br>`transports.label.gap` | 轻简现代<br>`28` | 10 至 20000 | `29` | 相同 |
| 外边距<br>`transports.label.margin` | 轻简现代<br>`70`（超出） | 0 至 50 | `0` | 相同 |
| 单线最多徽章<br>`transports.label.max_per_line` | 轻简现代<br>`4` | 0 至 200 数量 | `5` | 相同 |
| 最小间距<br>`transports.label.min_gap` | 轻简现代<br>`350` | ≥ 0 px | `351` | 相同 |
| 显示缩放门槛<br>`transports.label.min_zoom` | 轻简现代<br>`0.5` | 0 至 50 | `1.5` | 相同 |
| 内边距<br>`transports.label.padding` | 轻简现代<br>`8.5` | ≥ 0 px | `9.5` | 相同 |
| 重复间隔<br>`transports.label.repeat_interval` | 轻简现代<br>`600` | ≥ 0 px | `601` | 相同 |
| 阴影模糊<br>`transports.label.shadow_blur` | 轻简现代<br>`21` | 0 至 50 | `22` | 相同 |
| 阴影偏移<br>`transports.label.shadow_offset` | 轻简现代<br>`10` | 0 至 50 | `11` | 相同 |
| 文字大小<br>`transports.label.size` | 轻简现代<br>`14` | ≥ 0 px | `15` | 相同 |
| 色块高度<br>`transports.label.swatch_height` | 轻简现代<br>`48` | 0 至 50 | `49` | 相同 |
| 色块宽度<br>`transports.label.swatch_width` | 轻简现代<br>`132`（超出） | 0 至 50 | `0` | 相同 |
| 标题字号<br>`transports.label.title_size` | 轻简现代<br>`76` | 0 至 200 | `77` | 相同 |

## 公共交通图

候选点沿线路采样。附近候选可合并，再按站点等障碍和已有标签位置选择摆放处。公共交通图的五种标签预设会自行决定边框、留白和对比色。下列旧配色和尺寸项未必参与当前预设。参阅[公共交通图](Public-Transit.md)。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 合并共线路段<br>`transports.transit_view.composite_corridors` | 明亮地图<br>开 | 开关 | 关 | **有变化** |
| 共线色条最小宽度<br>`transports.transit_view.composite_min_stripe` | 明亮地图<br>`1.15` | ≥ 0 px | `2.15` | 相同 |
| 共线色条宽度比例<br>`transports.transit_view.composite_stripe_ratio` | 明亮地图<br>`0.46` | 0 至 50 | `1.46` | 相同 |
| 标签边框宽度<br>`transports.transit_view.label_border_width` | 明亮地图<br>`8` | ≥ 0 px | `9` | 相同 |
| 候选点采样间隔<br>`transports.transit_view.label_candidate_interval` | 轻简现代<br>`110` | ≥ 0 px | `111` | **有变化** |
| 候选点数量限制<br>`transports.transit_view.label_candidate_limit` | 明亮地图<br>`72` | 0 至 2000 | `73` | 相同 |
| 避让留白<br>`transports.transit_view.label_clearance_padding` | 轻简现代<br>`14` | ≥ 0 px | `15` | 相同 |
| 亮度阈值<br>`transports.transit_view.label_luminance_threshold` | 明亮地图<br>`165`（超出） | 0 至 50 | `0` | 相同 |
| 每条线路的标签上限<br>`transports.transit_view.label_max_per_line` | 复古风格<br>`12` | 0 至 2000 | `13` | 相同 |
| 候选点合并距离<br>`transports.transit_view.label_merge_dist` | 轻简现代<br>`40` | ≥ 0 px | `41` | 相同 |
| 标签最小间距<br>`transports.transit_view.label_min_gap` | 复古风格<br>`180` | ≥ 0 px | `181` | 相同 |
| 外框不透明度<br>`transports.transit_view.label_outer_border_alpha` | 明亮地图<br>`0.55` | 0 至 50 | `1.55` | 相同 |
| 外框色<br>`transports.transit_view.label_outer_border_color` | 明亮地图<br>`#101828` | 颜色 | `#125FAD` | 相同 |
| 标签内边距<br>`transports.transit_view.label_padding` | 明亮地图<br>`36` | ≥ 0 px | `37` | 相同 |
| 标签重复间隔<br>`transports.transit_view.label_repeat_interval` | 复古风格<br>`300` | ≥ 0 px | `301` | 相同 |
| 拼接处宽度<br>`transports.transit_view.label_seam_width` | 明亮地图<br>`12` | ≥ 0 px | `13` | 相同 |
| 标签字号<br>`transports.transit_view.label_size` | 轻简现代<br>`15` | ≥ 0 px | `16` | **有变化** |
| 深色底上的文字色<br>`transports.transit_view.label_text_on_dark` | 明亮地图<br>`#FFFFFF` | 颜色 | `#125FAD` | 相同 |
| 浅色底上的文字色<br>`transports.transit_view.label_text_on_light` | 明亮地图<br>`#101828` | 颜色 | `#125FAD` | 相同 |
| 底图淡化<br>`transports.transit_view.mask_intensity` | 轻简现代<br>`0.6` | 0 至 1 比例 | 约 0.1 | 相同 |

## 水印

“内容”开关控制所列项目是否显示。外边距以地图边缘为参照，内边距控制文字与底色边缘的距离。水印文字和是否显示文字分别设置。路况时间需要文件里有对应数据。

| 参数与主题路径 | 预设与原值 | 类型或范围 | 测试值 | 1024 px |
| --- | --- | --- | --- | --- |
| 背景色<br>`watermark.background` | 轻简现代<br>`transparent` | 文字 | `#345678` | **有变化** |
| 圆角<br>`watermark.border_radius` | 轻简现代<br>`6` | ≥ 0 px | `7` | 相同 |
| 城市文字色<br>`watermark.city_color` | 轻简现代<br>`#1D1D1F` | 颜色 | `#125FAD` | **有变化** |
| 显示 · 城市名<br>`watermark.content.city_name` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 显示 · 自定义文字<br>`watermark.content.custom_text` | 轻简现代<br>关 | 开关 | 开 | 相同 |
| 显示 · 水印内容<br>`watermark.content.mod_name` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 显示 · 渲染时间<br>`watermark.content.render_time` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 显示 · 分辨率<br>`watermark.content.resolution` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 显示 · 主题名<br>`watermark.content.style_name` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 显示 · 路况时间<br>`watermark.content.traffic_time` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 启用<br>`watermark.enabled` | 轻简现代<br>开 | 开关 | 关 | **有变化** |
| 字体<br>`watermark.font` | 轻简现代<br>`Microsoft YaHei` | 字体 | `SimHei` | **有变化** |
| 字号<br>`watermark.font_size` | 轻简现代<br>`12` | ≥ 0 px | `13` | 相同 |
| 信息文字色<br>`watermark.info_color` | 轻简现代<br>`#3A3A3C` | 颜色 | `#125FAD` | **有变化** |
| 外边距 · 横向<br>`watermark.margin.x` | 轻简现代<br>`20` | ≥ 0 px | `21` | 相同 |
| 外边距 · 纵向<br>`watermark.margin.y` | 轻简现代<br>`20` | ≥ 0 px | `21` | 相同 |
| 元数据文字色<br>`watermark.meta_color` | 轻简现代<br>`#8E8E93` | 颜色 | `#125FAD` | **有变化** |
| 水印内容<br>`watermark.mod_name` | 轻简现代<br>`CSLModernMap` | 文字 | `双湾 ABC` | **有变化** |
| 内边距 · 横向<br>`watermark.padding.x` | 轻简现代<br>`12` | ≥ 0 px | `13` | 相同 |
| 内边距 · 纵向<br>`watermark.padding.y` | 轻简现代<br>`6` | ≥ 0 px | `7` | 相同 |
| 位置<br>`watermark.position` | 轻简现代<br>左下角 `left_bottom` | 左上角、右上角、左下角、右下角 | 左上角 `left_top` | 相同 |
| 间隔符<br>`watermark.separator` | 轻简现代<br>` · ` | 文字 | `双湾 ABC` | **有变化** |
| 时间格式<br>`watermark.time_format` | 轻简现代<br>`%Y-%m-%d %H:%M:%S` | 文字 | `%H:%M` | **有变化** |
