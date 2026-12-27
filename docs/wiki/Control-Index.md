# 功能区的初始值

[功能百科](Reference.md) · [图层参数](Layer-Settings.md) · [主题字段](Field-Index.md) · [原始读数](../maintenance/CMM-Parameters.json)

在 Windows 中打开“图层”或“样式”。查找一个设置的名称，再对照它在“轻简现代”中的初始值。例如，搜索“区域填色”会找到行政区划和功能区划两项。先找到你在编辑的区域类型，再看数值。

表中列出引擎提供的 116 项设置。部分设置只在特定窗口或视图中提供，有的只供内部调用。用[功能百科](Reference.md)查界面入口。数值范围取自字段说明，具体输入框可能另有限制。图片对照和测试值来自 `2c1cfb2`，初始值按 `9d4b7e5f` 更新。“—”表示没有对应的历史对照。使用全新配置打开双湾市后逐项改值并读回。测试值只用于比较图片。每次改一项，再检查普通地图 1024 px PNG 的像素是否改变。“相同”只适用于本次[测试条件](../maintenance/CMM-6.8.md#图片对照)。

**怎样对照主题**　箭头指向引擎报告的主题路径。“未列出”表示没有报告路径。一个开关可能对应数值，一个主题字段也可能由两个控件共同修改。部分路径只在运行时补充。写入前请查明单位，勿将控件值直接复制到主题文件。

[建筑](#建筑) · [建成区](#建成区) · [行政区划](#行政区划) · [标注](#标注) · [规划网格](#规划网格) · [地点](#地点) · [PO 对象](#po-对象) · [铁路](#铁路) · [道路](#道路) · [卫星图](#卫星图) · [地形](#地形) · [路况](#路况) · [公共交通](#公共交通) · [水域](#水域) · [水印](#水印) · [功能区划](#功能区划)

## 建筑

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 建筑轮廓 | `#B7BDB2` | 颜色 | `building.border`<br>→ `buildings.border` | `#125FAD` | **有变化** |
| 建筑填色方式 | 自动 POI 取色 `poi` | 自动 POI 取色、分类自定义上色、统一颜色 | `building.color_mode`<br>→ `buildings.color_mode` | 分类自定义上色 `category` | 相同 |
| 统一建筑颜色 | `#DADCD5` | 颜色 | `building.default`<br>→ `buildings.default` | `#125FAD` | 相同 |
| 地点着色对比度 | `38` | 0 至 100 | `building.poi_tint.contrast`<br>→ `buildings.poi_tint.contrast` | `39` | **有变化** |

## 建成区

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 建成区填色 | `#F1F0EB` | 颜色 | `built_area.color`<br>→ `built_area.color` | `#125FAD` | **有变化** |

## 行政区划

区域填色以百分比表示。主题中对应 0 至 255 的不透明度。115 ÷ 255 约为 45.1%。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 边界颜色 | `#A6A6AD` | 颜色 | `district.color`<br>→ `district.border` | `#125FAD` | 相同 |
| 区域填色 | 约 45.098039 | 0 至 100 | `district.opacity`<br>→ `district.fill_alpha` | 约 46.098039 | 相同 |
| 边界粗细 | `1.5` | ≥ 0 | `district.width`<br>→ `district.border_width` | `2.5` | 相同 |

## 标注

文字描边的开关和宽度可能对应同一路径。描边关闭时，设置中保留的宽度不代表图上已有描边。请同时查看“文字与图标”总开关、类别和名称开关。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 建筑文字颜色 | `#596574` | 颜色 | `label.color.building`<br>→ `labels.building.color` | `#125FAD` | 相同 |
| 区划文字颜色 | `#344054` | 颜色 | `label.color.district`<br>→ `labels.district.color` | `#125FAD` | 相同 |
| 园区文字颜色 | `#557D52` | 颜色 | `label.color.park`<br>→ `labels.park.color` | `#125FAD` | 相同 |
| 道路文字颜色 | `#566579` | 颜色 | `label.color.road`<br>→ `labels.road.color` | `#125FAD` | 相同 |
| 站点文字颜色 | `#2F6FA3` | 颜色 | `label.color.stop`<br>→ `labels.stop.color` | `#125FAD` | 相同 |
| 区划名称 | 关 | 开关 | `label.districts`<br>→ 未列出 | 开 | **有变化** |
| 建筑字体 | `Microsoft YaHei` | 字体 | `label.font.building`<br>→ `labels.building.font` | `SimHei` | 相同 |
| 行政区字体 | `Microsoft YaHei` | 字体 | `label.font.district`<br>→ `labels.district.font` | `SimHei` | 相同 |
| 园区字体 | `Microsoft YaHei` | 字体 | `label.font.park`<br>→ `labels.park.font` | `SimHei` | 相同 |
| 道路字体 | `Microsoft YaHei` | 字体 | `label.font.road`<br>→ `labels.road.font` | `SimHei` | 相同 |
| 站点字体 | `Microsoft YaHei` | 字体 | `label.font.stop`<br>→ `labels.stop.font` | `SimHei` | 相同 |
| 建筑文字描边 | 关 | 开关 | `label.outline.building`<br>→ `labels.building.stroke_width` | 开 | 相同 |
| 区划文字描边 | 开 | 开关 | `label.outline.district`<br>→ `labels.district.stroke_width` | 关 | 相同 |
| 园区文字描边 | 开 | 开关 | `label.outline.park`<br>→ `labels.park.stroke_width` | 关 | 相同 |
| 道路文字描边 | 开 | 开关 | `label.outline.road`<br>→ `labels.road.stroke_width` | 关 | 相同 |
| 站点文字描边 | 关 | 开关 | `label.outline.stop`<br>→ `labels.stop.stroke_width` | 开 | 相同 |
| 道路名称 | 关 | 开关 | `label.roads`<br>→ 未列出 | 开 | 相同 |
| 建筑文字字号 | `16` | ≥ 0 | `label.size.building`<br>→ `labels.building.size` | `17` | 相同 |
| 区划文字字号 | `20.4` | ≥ 0 | `label.size.district`<br>→ `labels.district.size` | `21.4` | 相同 |
| 园区文字字号 | `14` | ≥ 0 | `label.size.park`<br>→ `labels.park.size` | `15` | 相同 |
| 道路文字字号 | `7` | ≥ 0 | `label.size.road`<br>→ `labels.road.size` | `8` | 相同 |
| 站点文字字号 | `20` | ≥ 0 | `label.size.stop`<br>→ `labels.stop.size` | `21` | 相同 |
| 建筑文字描边颜色 | `#FFFFFF` | 颜色 | `label.stroke_color.building`<br>→ `labels.building.stroke` | `#125FAD` | 相同 |
| 行政区文字描边颜色 | `#FFFFFF` | 颜色 | `label.stroke_color.district`<br>→ `labels.district.stroke` | `#125FAD` | 相同 |
| 功能区文字描边颜色 | `#FFFFFF` | 颜色 | `label.stroke_color.park`<br>→ `labels.park.stroke` | `#125FAD` | 相同 |
| 道路文字描边颜色 | `#FFFFFF` | 颜色 | `label.stroke_color.road`<br>→ `labels.road.stroke` | `#125FAD` | 相同 |
| 站点文字描边颜色 | `#FFFFFF` | 颜色 | `label.stroke_color.stop`<br>→ `labels.stop.stroke` | `#125FAD` | 相同 |
| 建筑文字描边宽度 | `2` | ≥ 0 | `label.stroke_width.building`<br>→ `labels.building.stroke_width` | `3` | 相同 |
| 行政区文字描边宽度 | `3.2` | ≥ 0 | `label.stroke_width.district`<br>→ `labels.district.stroke_width` | `4.2` | 相同 |
| 功能区文字描边宽度 | `1.5` | ≥ 0 | `label.stroke_width.park`<br>→ `labels.park.stroke_width` | `2.5` | 相同 |
| 道路文字描边宽度 | `1` | ≥ 0 | `label.stroke_width.road`<br>→ `labels.road.stroke_width` | `2` | 相同 |
| 站点文字描边宽度 | `2` | ≥ 0 | `label.stroke_width.stop`<br>→ `labels.stop.stroke_width` | `3` | 相同 |

## 规划网格

开启规划网格后再检查浓度。主题中 110 ÷ 255 约为 43.1%。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 显示规划网格 | 关 | 开关 | `land_use.grid`<br>→ `land_use.enabled` | 开 | **有变化** |
| 规划网格浓度 | 约 43.137255 | 0 至 100 | `land_use.opacity`<br>→ `land_use.alpha` | 约 44.137255 | 相同 |

## 地点

浅色、深色、线条在功能区分别对应 `modern`、`modern-dark`、`line`，在主题中对应 `light`、`dark`、`line`。名称描边字段按参考像素读取，部分窗口标成百分比。参阅[地点显示](Preview-and-Places.md)。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 地点名称字体 | `SimHei` | 字体 | `poi.font`<br>→ `poi_icons.font` | `Microsoft YaHei` | **有变化** |
| 使用游戏自动建筑名 | 关 | 开关 | `poi.game_names`<br>→ 未列出 | 开 | 相同 |
| 地点名称字号 | `13` | ≥ 0 | `poi.name_size`<br>→ `poi_icons.name_size` | `14` | **有变化** |
| 地点名称描边颜色 | `#FFFFFF` | 颜色 | `poi.name_stroke`<br>→ `poi_icons.name_stroke` | `#125FAD` | 相同 |
| 名称描边（px） | `2` | ≥ 0 | `poi.name_stroke_width`<br>→ `poi_icons.name_stroke_width` | `3` | **有变化** |
| 图标风格 | 浅色 `modern` | 浅色、深色、线条 | `poi.set`<br>→ `poi_icons.appearance` | 深色 `modern-dark` | **有变化** |
| 图标大小 | `24` | ≥ 0 | `poi.size`<br>→ `poi_icons.icon_size` | `25` | **有变化** |

## PO 对象

“物体填色”在 PNG 中改变轮廓用色。请在主题的 PO 对象分类中调整内部颜色。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 显示轮廓 | 开 | 开关 | `procedural_objects.border`<br>→ `procedural_objects.border_width` | 关 | 相同 |
| 物体填色 | `#BDBDB5` | 颜色 | `procedural_objects.color`<br>→ `procedural_objects.border` | `#125FAD` | 相同 |

## 铁路

本次样本中，这两项设置的变化均未改变图片。调整铁路外观时，请优先使用[分类型轨道参数](Field-Index.md#铁路)，例如火车的线条色和宽度。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 轨道颜色 | `#707780` | 颜色 | `railway.color`<br>→ `railway.line` | `#125FAD` | 相同 |
| 显示枕木 | 开 | 开关 | `railway.sleepers`<br>→ `railway.sleepers` | 关 | 相同 |

## 道路

按道路等级查找重复的字段。填充与边框分开设置，实测轮廓和中心线的宽度也有不同的控制项。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 准确交叉关系 | 开 | 开关 | `road.accurate_intersections`<br>→ 未列出 | 关 | **有变化** |
| 显示桥梁 | 开 | 开关 | `road.bridge`<br>→ `roads.bridge.enabled` | 关 | 相同 |
| 使用游戏自动道路名 | 关 | 开关 | `road.game_names`<br>→ 未列出 | 开 | 相同 |
| 景观道路 · 边框颜色 | `#D5D5CE` | 颜色 | `road.level.beautification.border`<br>→ `roads.beautification.border` | `#125FAD` | 相同 |
| 景观道路 · 边框宽度 | `0.5` | ≥ 0 | `road.level.beautification.border_width`<br>→ `roads.beautification.border_width` | `1.5` | 相同 |
| 景观道路 · 填充色 | `#E6E5DD` | 颜色 | `road.level.beautification.fill`<br>→ `roads.beautification.fill` | `#125FAD` | 相同 |
| 景观道路 · 轮廓宽度倍率 | `1` | ≥ 0.000001 | `road.level.beautification.footprint_scale`<br>→ `roads.beautification.footprint_scale` | `2` | 相同 |
| 景观道路 · 无轮廓时的线宽（px） | `1.697` | ≥ 0.000001 | `road.level.beautification.line_width`<br>→ `roads.beautification.line_width` | `2.697` | 相同 |
| 支路 · 边框颜色 | `#C4C8C0` | 颜色 | `road.level.branch.border`<br>→ `roads.branch.border` | `#125FAD` | **有变化** |
| 支路 · 边框宽度 | `0.8` | ≥ 0 | `road.level.branch.border_width`<br>→ `roads.branch.border_width` | `1.8` | **有变化** |
| 支路 · 填充色 | `#FFFFFF` | 颜色 | `road.level.branch.fill`<br>→ `roads.branch.fill` | `#125FAD` | **有变化** |
| 支路 · 轮廓宽度倍率 | `1` | ≥ 0.000001 | `road.level.branch.footprint_scale`<br>→ `roads.branch.footprint_scale` | `2` | **有变化** |
| 支路 · 无轮廓时的线宽（px） | `2.9` | ≥ 0.000001 | `road.level.branch.line_width`<br>→ `roads.branch.line_width` | `3.9` | 相同 |
| 高速公路 · 边框颜色 | `#8995A7` | 颜色 | `road.level.highway.border`<br>→ `roads.highway.border` | `#125FAD` | **有变化** |
| 高速公路 · 边框宽度 | `1.5` | ≥ 0 | `road.level.highway.border_width`<br>→ `roads.highway.border_width` | `2.5` | **有变化** |
| 高速公路 · 填充色 | `#A4ADBD` | 颜色 | `road.level.highway.fill`<br>→ `roads.highway.fill` | `#125FAD` | **有变化** |
| 高速公路 · 轮廓宽度倍率 | `1` | ≥ 0.000001 | `road.level.highway.footprint_scale`<br>→ `roads.highway.footprint_scale` | `2` | **有变化** |
| 高速公路 · 无轮廓时的线宽（px） | `3.8` | ≥ 0.000001 | `road.level.highway.line_width`<br>→ `roads.highway.line_width` | `4.8` | 相同 |
| 主干道路 · 边框颜色 | `#ADB6C2` | 颜色 | `road.level.main.border`<br>→ `roads.main.border` | `#125FAD` | **有变化** |
| 主干道路 · 边框宽度 | `1.2` | ≥ 0 | `road.level.main.border_width`<br>→ `roads.main.border_width` | `2.2` | **有变化** |
| 主干道路 · 填充色 | `#D1D7DF` | 颜色 | `road.level.main.fill`<br>→ `roads.main.fill` | `#125FAD` | **有变化** |
| 主干道路 · 轮廓宽度倍率 | `1` | ≥ 0.000001 | `road.level.main.footprint_scale`<br>→ `roads.main.footprint_scale` | `2` | **有变化** |
| 主干道路 · 无轮廓时的线宽（px） | `5.3` | ≥ 0.000001 | `road.level.main.line_width`<br>→ `roads.main.line_width` | `6.3` | 相同 |
| 护岸 · 边框颜色 | `#D5D5CE` | 颜色 | `road.level.quay.border`<br>→ `roads.quay.border` | `#125FAD` | 相同 |
| 护岸 · 边框宽度 | `0.5` | ≥ 0 | `road.level.quay.border_width`<br>→ `roads.quay.border_width` | `1.5` | 相同 |
| 护岸 · 填充色 | `#E6E5DD` | 颜色 | `road.level.quay.fill`<br>→ `roads.quay.fill` | `#125FAD` | 相同 |
| 护岸 · 轮廓宽度倍率 | `0.5` | ≥ 0.000001 | `road.level.quay.footprint_scale`<br>→ `roads.quay.footprint_scale` | `1.5` | 相同 |
| 护岸 · 无轮廓时的线宽（px） | 约 5.688889 | ≥ 0.000001 | `road.level.quay.line_width`<br>→ `roads.quay.line_width` | 约 6.688889 | 相同 |
| 特殊道路 · 边框颜色 | `#C3C8D2` | 颜色 | `road.level.special.border`<br>→ `roads.special.border` | `#125FAD` | 相同 |
| 特殊道路 · 边框宽度 | `1` | ≥ 0 | `road.level.special.border_width`<br>→ `roads.special.border_width` | `2` | 相同 |
| 特殊道路 · 填充色 | `#FFFFFF` | 颜色 | `road.level.special.fill`<br>→ `roads.special.fill` | `#125FAD` | 相同 |
| 特殊道路 · 轮廓宽度倍率 | `1` | ≥ 0.000001 | `road.level.special.footprint_scale`<br>→ `roads.special.footprint_scale` | `2` | 相同 |
| 特殊道路 · 无轮廓时的线宽（px） | `8.90003` | ≥ 0.000001 | `road.level.special.line_width`<br>→ `roads.special.line_width` | `9.90003` | 相同 |
| 显示道路名 | 关 | 开关 | `road.names`<br>→ 未列出 | 开 | 相同 |
| 显示隧道 | 开 | 开关 | `road.tunnel`<br>→ `roads.tunnel.enabled` | 关 | 相同 |

## 卫星图

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 质感强度（%） | `100` | 0 至 100 | `satellite.intensity`<br>→ `satellite.intensity` | `99` | 相同 |
| 影像质感 | 原图 `original` | 原图、薄雾与散射、感光颗粒、模糊与采样损失、成像失真、组合成像 | `satellite.preset`<br>→ `satellite.preset` | 薄雾与散射 `haze` | **有变化** |
| 图像质量 | 原始（原图分辨率） `original` | 原始（原图分辨率）、流畅（最长边 2048 像素）、标准（最长边 4096 像素） | `satellite.quality`<br>→ `satellite.quality` | 流畅（最长边 2048 像素） `smooth` | **有变化** |

## 地形

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 陆地颜色 | `#F2F0E6` | 颜色 | `terrain.color`<br>→ `terrain.elevation_colors.0.color` | `#125FAD` | **有变化** |
| 植被颜色 | `#BFE89D` | 颜色 | `terrain.forest`<br>→ `forest.color` | `#125FAD` | 相同 |
| 林区显示范围 | 标准 `standard` | 很少、较少、标准、较多、很多 | `forest.coverage`<br>→ `forest.coverage` | — | — |
| 地形表现 | 分层设色 `simple` | 分层设色、连续过渡、连续过渡加光影 | `terrain.mode`<br>→ `terrain.mode` | 连续过渡 `continuous` | **有变化** |
| 山影强度 | `30` | 0 至 100 | `terrain.shade`<br>→ `terrain.hillshade.intensity` | `31` | 相同 |
| 光照方向 | `315` | 0 至 360 | `terrain.sun`<br>→ `terrain.hillshade.azimuth` | `316` | 相同 |

## 路况

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 拥堵 | `#D85B4A` | 颜色 | `traffic.busy`<br>→ `traffic.busy` | `#125FAD` | **有变化** |
| 畅通 | `#61A96A` | 颜色 | `traffic.free`<br>→ `traffic.free` | `#125FAD` | **有变化** |
| 缓行 | `#E6B54D` | 颜色 | `traffic.slow`<br>→ `traffic.slow` | `#125FAD` | **有变化** |

## 公共交通

这些读数是功能区字段。普通地图、公共交通图和示意图各有独立的视图选项。例如，请勿用这里的合并距离替代地点显示中的合并距离。参阅[公共交通图](Public-Transit.md)。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 站点直径 (px) | `15` | ≥ 0.000001 | `transport.diameter`<br>→ `transports.station.diameter` | `16` | 相同 |
| 合并距离 (m) | `48` | 0 至 200 | `transport.distance`<br>→ 未列出 | `49` | 相同 |
| 底图淡化 | `0.6` | 0 至 100 | `transport.mask`<br>→ `transports.transit_view.mask_intensity` | `1.6` | 相同 |
| 合并邻近站点 | 开 | 开关 | `transport.merge`<br>→ 未列出 | 关 | 相同 |
| 显示站名 | 开 | 开关 | `transport.names`<br>→ 未列出 | 关 | **有变化** |
| 站名 | 关 | 开关 | `transport.station_names`<br>→ `transports.station.names.enabled` | 开 | **有变化** |
| 站点圆圈 | 开 | 开关 | `transport.stations`<br>→ `transports.station.enabled` | 关 | 相同 |
| 线路粗细 | `2.55` | ≥ 0 | `transport.width`<br>→ `transports.width` | `3.55` | 相同 |

## 水域

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 岸线颜色 | `#72C3E2` | 颜色 | `water.border`<br>→ `water.border` | `#125FAD` | 相同 |
| 水域填色 | `#8DDBF6` | 颜色 | `water.color`<br>→ `water.color` | `#125FAD` | **有变化** |
| 岸线宽度 | `1` | ≥ 0 | `water.width`<br>→ `water.border_width` | `2` | 相同 |

## 水印

功能区的水印位置只列底部两个角。主题字段还可记录顶部位置，两套选项的存储值不同。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 水印透明度 | `40` | 0 至 100 | `watermark.opacity`<br>→ `watermark.opacity` | `41` | 相同 |
| 水印位置 | 左下角 `bl` | 右下角、左下角 | `watermark.position`<br>→ `watermark.position` | 右下角 `br` | 相同 |
| 水印内容 | 空文本 | 文字 | `watermark.text`<br>→ 未列出 | `双湾 ABC` | **有变化** |

## 功能区划

同名的“区域填色”只针对功能区划。初始值 100 对应完全不透明。

| 设置 | 初始值 | 类型或范围 | 功能区字段与主题路径 | 测试值 | 图片 |
| --- | --- | --- | --- | --- | --- |
| 边界颜色 | `#A89880` | 颜色 | `zone.color`<br>→ `zone.border` | `#125FAD` | 相同 |
| 区域填色 | `100` | 0 至 100 | `zone.opacity`<br>→ `zone.fill_alpha` | `99` | 相同 |
