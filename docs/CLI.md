# 用 cmm 导出城市地图

`cmm` 读取两代《城市：天际线》Mod 已导出的地图。可以查找道路和建筑、修改主题，导出 PNG、离线 HTML、城市发展 GIF 或 RMG 轨道工程。

```powershell
cmm export "泉都.cmm.gz" -o "泉都.png"
cmm export "泉都.cmm.gz" -o "泉都夜景.html" --theme dark --quality fine
```

把 `泉都.cmm.gz` 换成自己的地图路径。相对路径从当前终端所在的目录算起。**已有文件默认保留**，只有明确传入 `--overwrite` 才允许替换目标。程序不会修改输入地图、启动游戏或打开查看器。

[找到命令](#找到命令) · [按线路出图](#按线路出图) · [随机特写与立交拼图](#随机特写与立交拼图) · [范围与图层](#范围与图层) · [主题字段](#主题字段) · [地图查询](#地图查询) · [城市发展与轨道工程](#城市发展与轨道工程) · [参数速查](#参数速查) · [脚本与 AI](#脚本与-ai) · [错误处理](#错误处理)

本页沿用命令行帮助中的名称。“城市发展”对应查看器的[城市生长](wiki/City-Growth.md)，“立交拼图”对应[立交合集](wiki/Close-Ups.md)。参阅[使用指南](wiki/Home.md)和[术语词典](wiki/Glossary.md)。

## 找到命令

| 使用方式 | 从哪里运行 |
|---|---|
| Windows 文件夹版 | 在 `cmm.exe` 所在目录打开 PowerShell，用 `.\cmm.exe` 代替示例里的 `cmm`。保留旁边的 `engine` 目录 |
| macOS 应用包 | 使用 `"/Applications/CSLModernMap Renderer.app/Contents/MacOS/cmm"`。如果应用放在其他目录，按实际位置调整 |
| Windows 源码 | 在仓库根目录用 `.\cmm.cmd`。需要 Python 3.13 和 `dev/CSLModernMapRenderer/requirements.txt` 中的依赖 |
| Python 模块 | 在 `dev/CSLModernMapRenderer/` 目录用 `python -m csmodernmap.cli`。源码导出 HTML 前需构建 `dev/CSLModernMapRenderer/viewer/dist/` |

**试用随附样本。** 在 Windows 文件夹版或源码根目录打开 PowerShell。第一行只给当前会话设置简写，源码用户把 `.\cmm.exe` 换成 `.\cmm.cmd`。macOS 应用内的样本放在 `Contents/Resources/examples/`。

```powershell
Set-Alias -Name cmm -Value (Resolve-Path .\cmm.exe).Path
cmm info "examples/cli-lines.cmm"
cmm export "examples/cli-lines.cmm" -o "示例地图.png" --view transit --size 1024
```

`cmm --help` 查看全部命令，`cmm export --help` 查看导出选项。输入格式沿用查看器，支持 `.cmm`、`.cmm.gz` 及兼容的旧地图文件，例如 `.mmap`。

## 按线路出图

样本里有两条在中心站换乘的公交线路。下面用城市白图主题单独绘制红色的“测试公交 1”。

**1. 找到线路 ID。** 输入文件不同，线路 ID 也可能不同。同名线路以 ID 区分。

```powershell
$city = "examples/cli-lines.cmm"
cmm list lines $city
```

```text
ID  名称        类型  站点
1   测试公交 1  Bus   3
8   测试公交 8  Bus   3
共 2 项
```

**2. 先看导出计划。** `--dry-run` 会检查地图、选线、范围、目标冲突和所需资源。它不会创建输出目录、渲染图片或编译网页。

```powershell
cmm export $city -o "公交 1.png" --view transit --line 1 --theme urban_white --size 2048 --dry-run
```

样本的全城范围是正方形，计划输出 2048 × 2048 像素。核对终端中的线路 ID 为 `1`，主题为 `urban_white`。

**3. 确认尺寸和路径后，去掉 `--dry-run`。**

```powershell
cmm export $city -o "公交 1.png" --view transit --line 1 --theme urban_white --size 2048
```

成图应有红色的 1 号线，蓝色的 8 号线不会出现。把 `--line 1` 换成 `--line 8` 并换个文件名即可对照。要画多条线路就重复 `--line`，例如 `--line 1 --line 8`。省略它会沿用交通视图的默认选线。若想在普通地图上叠加公共交通，用 `--show transit`。

如果自己的地图只显示站点，可用 `cmm list lines $city --fields id,name,length_m` 检查线路长度。二代地图中，缺少路径的线路可能仍有站点，长度为 0。

### 按类型筛选，淡化底图

```powershell
cmm export $city -o "公交网络.html" --view transit --transit-types Bus --transit-mask 0.75
```

- **筛选线路**　从 `cmm list lines $city` 的“类型”列取值。多个类型用逗号隔开，例如 `--transit-types "Bus,Metro"`。可以再用 `--line` 缩小范围，指定的每条线路都要属于所选类型。
- **突出线路**　`--transit-mask` 控制底图淡化程度，默认 0.6。设为 0 保留底图原色。设为 1 时，PNG 使用白底，HTML 仍保留淡淡的道路轮廓。线路本身不随底图淡化。
- **缺少数据**　只有部分类型能匹配时，命令会给出警告并绘制匹配的线路。没有任何匹配时停止导出。随附样本只有 `Bus`。

## 随机特写与立交拼图

### 选一块有道路的区域

下面两条命令可用随附样本运行。第一条查看取景范围，第二条用同一个种子出图。

```powershell
$city = "examples/cli-lines.cmm"
cmm export $city -o "道路特写.png" --random roads --seed 42 --size 1024 --dry-run
cmm export $city -o "道路特写.png" --random roads --seed 42 --size 1024
```

| 想看什么 | `--random` 后接的场景 |
|---|---|
| 综合城区、建筑密集区、道路 | `overall`、`buildings`、`roads` |
| 公共交通站点、水域、PO 对象和公交站点 | `transports`、`water`、`poi` |

每次选一个范围。普通地图和公共交通图都能用，支持 PNG 和 HTML。场景决定取景位置，图层决定画面内容。地图缺少相应要素时会提示无法取景（`FEATURE_UNAVAILABLE`）。

在 6.8 开发版中，有的地图在 `transports` 和 `poi` 场景会返回 `INTERNAL_ERROR`，其中包含 `NoneType`。可以先用 `--random roads` 预检，或去掉 `--random` 和 `--seed`，用 `--bounds` 指定范围。

**复现取景**　同一版本、同一地图、同一场景和种子会选中相同范围。省略 `--seed` 会自动生成种子，预检后请带上返回的种子再导出。也可以把结果中的四个坐标直接交给 `--bounds`，此时去掉 `--random` 和 `--seed`。

### 把几处立交拼成一张图

请把 `泉都.cmm.gz` 换成含高速立交的城市文件。随附的双线样本没有立交。

```powershell
cmm list layers --view interchanges
cmm export "泉都.cmm.gz" -o "立交.png" --view interchanges --count 4 --tile-size 384 --theme urban_white --hide label
```

`--count 4` 表示最多取 4 处。识别到 4 处时，每格 384 × 384 像素，加上 6 像素的间隔和外框，整张图是 **786 × 786**。不足 4 处时按实际数量排列，末行可能留空。没有可识别的立交时退出码为 3。

拼图只导出 PNG。默认开启地形、水域、道路、建筑、地点图标和标注。上例用 `--hide label` 一起隐藏标注和地点图标，突出道路结构。每格范围由引擎识别，尺寸用 `--tile-size` 设置。

## 范围与图层

### 裁一块地图

```powershell
cmm info $city --fields bounds,worldBounds
cmm export $city -o "中心区.png" --bounds -1200 -800 1200 800 --rotate 90 --size 2048
```

`--bounds` 接受两个对角点的世界坐标，顺序是 `X0 Z0 X1 Z1`，单位为米。未指定取景方式时导出城市范围 `bounds`。手动取景可用的范围是 `worldBounds`，二代地图可能包含城市外围地形。部分越界会裁剪并提示，完全越界或面积为零会报错。

默认方向下，画布的宽沿 Z 轴，高沿 X 轴。上例选取 2400 × 1600 米，顺时针旋转 90° 后，长边 2048 像素，成图为 **2048 × 1365**。

### 换主题、开关图层

```powershell
cmm list themes
cmm list layers
cmm list layers --view transit
cmm export $city -o "路网.png" --theme urban_white --hide building --hide built_area
cmm export $city -o "轻简现代深色.html" --theme modern_dark --show poi
```

- 参数使用第一列的 ID。默认主题是 `modern`。每次运行都从引擎初始配置开始，不读取个人主题和上次选区，不改写偏好或最近文件。
- 轻简现代、城市白图、明亮地图、暖色自然、复古风格的深色版依次为 `modern_dark`、`urban_white_dark`、`bright_dark`、`warm_natural_dark`、`vintage_dark`。原有的暗黑风格继续使用 `dark`。
- 同一个图层不能同时 `--show` 和 `--hide`。显示地点图标 `poi` 会打开标注 `label`。交通视图单独管理线路、站点和标注，支持的图层以该视图的清单为准。
- 先用 `cmm info $city --fields features` 查看是否有路况或卫星影像。缺少数据时，显式请求 `--show traffic` 或 `--show satellite` 会报错。
- `--theme satellite` 只选择配色。要显示影像，请加 `--show satellite`。这会关闭遮挡影像的地形、水域、建筑等图层。需要叠加建筑时，可同时加 `--show building`。地形与影像不能同时开启。

### 按图层 ID 查找开关

例如，要在普通地图上叠加公共交通线路，请加 `--show transit`。要单独制作公共交通图，请改用 `--view transit`。在这个视图里，线路由 `--line` 和 `--transit-types` 控制，再加 `--show transit` 会得到 `UNKNOWN_LAYER`。

下表按 `cmm list layers --view 视图名` 的结果列出初始状态。“无”表示这个视图没有该图层开关。实际显示还取决于地图数据、主题和导出阶段。

| Windows 查看器中的内容 | 命令行 ID | 普通地图 | 公共交通图 | 立交拼图 |
| --- | --- | --- | --- | --- |
| 地形、水域、建筑、道路 | `terrain`、`water`、`building`、`road` | 开 | 开 | 开 |
| 建成区 | `built_area` | 开 | 开 | 无 |
| 区域上色、规划网格 | `poi_area`、`land_use` | 关 | 关 | 无 |
| 铁路、路况 | `railway`、`traffic` | 关 | 关 | 无 |
| 行政区划、功能区划 | `district`、`zone` | 关 | 关 | 无 |
| PO 对象、水印 | `procedural_objects`、`watermark` | 关 | 关 | 无 |
| 卫星影像、公共交通 | `satellite`、`transit` | 关 | 无 | 无 |
| 地点图标、标注 | `poi`、`label` | 关 | 无 | 开 |

在简体中文命令行中，“建筑区上色”对应区域上色，“区划边界”对应行政区划，“区域边界”对应功能区划，“PO 魔物”对应 PO 对象。“区划名、道路名”使用 `label`，这个开关也会影响地点图标。

### 加上自定义水印

```powershell
cmm export $city -o "署名地图.png" --watermark-text "双线示例城 · 公交组"
```

`--watermark-text` 自动开启水印，不能和 `--hide watermark` 同用。只需默认水印时，用 `--show watermark`。普通地图和公共交通图都支持，立交拼图不加水印。

## 主题字段

### 先查字段，再试改

例如，想把道路文字换成微软雅黑，字号设为 16 像素。先查看当前主题的道路文字设置，再从本机可用字体中找到字体 ID。

```powershell
cmm theme get modern --section labels.road
cmm list fonts --search "微软雅黑"
cmm theme get modern --section labels.road.size --set labels.road.size=16 --json
```

省略 `--section` 会列出整个主题的可编辑字段。脚本可从 `data.fields` 读取路径、当前值 `value`、类型 `kind`，以及适用的范围、单位或候选值。第三条命令只检查修改后的值，不写文件。

只列出主题明确规定的数值限制。`low` 和 `high` 包含端点，`exclusiveMinimum` 要求数值严格大于下限。编辑器的滑块范围不限制命令行输入。例如，建成区外扩距离可以从 60 米调为 59 米。

```powershell
$city = "examples/cli-lines.cmm"
cmm export $city -o "道路文字.png" --show label `
  --set "labels.road.font=Microsoft YaHei" --set labels.road.size=16
```

每个 `--set` 改一个字段，只影响当前命令。字体请使用本机列出的 ID。`--show label` 用于显示标注。若某级道路有独立字号，修改对应的 `labels.road.by_level` 子项，例如 `labels.road.by_level.highway.size`。导出 PNG 时，文字大小还会受 `--element-scale` 影响。

### 核对命令行能修改哪些字段

1. 用 `cmm theme get modern --json` 读取当前主题。换用其他主题时，把 `modern` 换成对应的 ID 或文件路径。
2. 在 `data.fields` 里查找路径。`--section water` 会列出水域分组，`--section water.color` 只查水域填色。没有匹配项时返回 `UNKNOWN_THEME_FIELD`。
3. 用 `theme get` 加上 `--set` 试改。查看 `themeOverrides` 和改动后字段的 `value`，再决定是否保存。对同一路径重复传入有效值时，最后一个值生效。

**修改色板**　数组下标从 0 开始。例如，输入以下命令可试改行政区划色板中的第一种颜色。

```powershell
cmm theme get modern --section district.fill_colors.0 --set "district.fill_colors.0=#001122" --json
```

在同一条命令中改整组色板和其中一个颜色会返回 `THEME_FIELD_CONFLICT`。一次只用一种写法。

**如果字体原值无法使用**　主题文件可以保留另一台电脑上的字体名。指定 `--set` 时，必须使用当前电脑上 `cmm list fonts` 返回的字体 ID。例如，某些预设记录的是 `PingFang SC`。如果这台电脑没有该字体，请先查询可用字体，或省略字体修改。

### 另存一份可复用的主题

```powershell
cmm theme save modern -o "湖畔.yaml" --set "name=湖畔" `
  --set "water.color=#679FBC" --set "canvas.background=#F8F6ED"
cmm theme get "湖畔.yaml" --section water.color
cmm export $city -o "湖畔.html" --theme "湖畔.yaml"
```

`theme save` 把完整主题写入 YAML，可在桌面端导入。`theme get`、`theme save` 和 `export --theme` 都能读取内置 ID 或 `.yaml`、`.yml` 文件。不会自动安装主题，也不会修改桌面偏好。可加 `--dry-run` 预检另存目标。

- 颜色使用 `"#RRGGBB"`，允许透明度的字段也可填 `"#RRGGBBAA"`。布尔值写 `true` 或 `false`。数组使用 JSON，整组与单项分开修改。
- 例如，要把**所有商业建筑**设为红色，先启用按类别配色，再启用商业类别并设置颜色。建筑 ID 用于查询，不能用来给单栋建筑单独着色。要调整成品中的图标密度，请使用查看器的[地点显示](wiki/Preview-and-Places.md)。命令行能读写 `poi_icons.grid_size`，但它不能代替地点显示中的密度选项。

```powershell
cmm export "泉都.cmm.gz" -o "商业建筑.png" --show building `
  --set buildings.color_mode=category `
  --set buildings.category_colors.commercial.enabled=true `
  --set "buildings.category_colors.commercial.color=#CC4545"
```

## 地图查询

```powershell
$map = "泉都.cmm.gz"
cmm info $map --fields features,stats --json
cmm list districts $map --fields id,name
cmm list buildings $map --search "医院" --fields id,name,category
cmm list roads $map --search "桥" --fields id,name,level,width_m --limit 5
cmm list traffic $map --id 20 --fields id,name,congestion,vehicles
```

把 `20` 换成查到的路段 ID。线路、行政区、建筑、道路和路况都支持 `--id` 精确查询和 `--search` 文本搜索。两者同时使用时需都匹配。先筛选再分页，`total` 是匹配总数。同名道路可包含多个路段。

`stats` 按道路等级、建筑服务、交通类型计数，并给出路况路段数和信号灯数。路况按路段 ID 排列，`congestion` 在 0 到 1 之间，缺测为 `null`。没有路况记录时列表为空。

### 按名称查找并选取字段

用 `--search` 查找一行中的文字。输入英文时不区分大小写，也可以只输入名称或资产名中的一部分。`--fields` 决定显示哪些列。即使没有显示资产名，仍可按它搜索。已知数字 ID 时请使用 `--id`。

| 命令 | 默认返回的字段 | 怎样读结果 |
| --- | --- | --- |
| `info` | `name`、`game`、`version`、`exportedAt`、`bounds`、`worldBounds`、`counts`、`features` | `version` 是地图格式版本。`features` 中的 `satellite`、`traffic`、`growth` 分别表示卫星影像、路况和城市生长是否可用。需统计分类时加 `--fields stats`。 |
| `list themes`、`list fonts` | `id`、`name` | 将 `id` 交给 `--theme` 或字体字段。字体可以搜索和分页。 |
| `list layers` | `id`、`name`、`default`、`formats` | `default` 是初始开关。`formats` 列出该视图的常规图片和网页格式，阶段图和 GIF 另有限制。 |
| `list lines` | `id`、`name`、`type`、`stops` | `stops` 是站点数。另可选 `length_m`（米）和 `color`（红、绿、蓝、透明通道）。 |
| `list districts` | `id`、`name`、`type`、`available` | `available` 表示有可供绘制的网格点或至少 3 个边界点。 |
| `list buildings` | `id`、`name`、`category`、`service`、`asset`、`parentId` | 依次为编号、显示名、分类、游戏服务、资产名和主建筑编号。`parentId` 为空时没有记录上级建筑。 |
| `list roads` | `id`、`name`、`level`、`mode`、`width_m`、`asset`、`class`、`startId`、`endId` | 可查道路等级、敷设方式、宽度（米）、资产、类别和两端节点编号。 |
| `list traffic` | `id`、`name`、`congestion`、`directions`、`vehicles` | 对照同一 ID 的道路，查看加权拥堵程度、分方向拥堵程度和车辆数。 |

### 为什么数量对不上

先确认你在数什么。`info` 统计地图中的记录，`list` 只列出符合查询条件的对象。以双湾市测试地图为例。

- **道路**　`counts.networks` 有 226 条记录。`list roads` 列出 198 条道路，其余 28 条是 20 段站间线路路径、6 段地铁轨道和 2 段铁路。
- **行政区**　`counts.districts` 为 6。`list districts` 列出 4 个行政区。北岸校园和双湾港属于功能区，另在查看器中选择。
- **建筑**　`list buildings` 分别列出北岸大学和校史馆。校史馆的 `parentId` 为 101，指向北岸大学。能正常加载[建筑列表](wiki/Buildings.md)的查看器会将这两栋建筑合为一项。

要核对一栋附属建筑，可以先查它的 `parentId`，再按该编号查询主建筑。请将 `$map` 指向双湾市测试地图，或把下面的 ID 改为自己地图里的编号。

```powershell
cmm list buildings $map --id 102 --fields id,name,parentId
cmm list buildings $map --id 101 --fields id,name,asset
```

## 城市发展与轨道工程

### 导出阶段图片和动画

先用 `info` 查看 `features.growth`。为 `true` 时可按建设顺序选择进度。百分比表示建设进度，不能换算成游戏日期。

```powershell
$city = "examples/cli-lines.cmm"
cmm info $city --fields features --json
cmm export $city -o "阶段.png" --growth-stage 45 --size 512
cmm export $city -o "发展.gif" --size 512 `
  --growth-start 35 --growth-end 65 --duration-ms 2000
```

随附样本在这段区间内的变化较少。实测导出的 GIF 只有两帧，总时长仍为 2 秒。换成自己的城市后，可用 `--bounds` 限制范围，或加 `--set "water.color=#679FBC"` 调整水色。建设进度不足 100% 的 PNG 和回放 GIF 可用 `terrain`、`water`、`road`、`building`、`railway`、`label`、`poi`、`watermark`。例如，在 50% 的阶段图中加 `--show traffic` 会返回 `OPTION_NOT_APPLICABLE`。

### 导出轨道工程

```powershell
$map = "泉都.cmm.gz"
cmm list lines $map --fields id,name,type
cmm export $map --view rmg -o "轨道工程" --dry-run --json
cmm export $map --view rmg -o "轨道工程"
```

需要包含地铁、火车或单轨的地图。随附的双线样本只有公交。默认导出全部可用轨道线路，可重复传 `--line ID` 指定线路。预检的 `lineIds` 和 `files` 给出可写出的工程，`warnings` 说明哪些线路因拓扑限制被跳过。

`-o` 必须指定**尚不存在的目录**。每条成功导出的线路对应一个 `.rmg.json`，`manifest.json` 记录线路与文件的对应关系。RMG 不接受 `--overwrite`、主题或图片参数。

## 参数速查

| 命令 | 返回内容 |
|---|---|
| `cmm info FILE` | 城市名称、游戏来源、文件版本、导出时间、范围、实际对象数和可用数据 |
| `cmm check FILE` | 读取与引用检查。显示严重度、问题代码、涉及的对象及跳过的记录 |
| `cmm list themes` | 内置主题 ID 和名称 |
| `cmm list layers [--view VIEW]` | 该视图的图层 ID、名称、默认开关和支持格式 |
| `cmm list lines FILE` | 线路 ID、名称、类型及站点数。用 `--fields id,name,color,length_m` 获取 RGBA 颜色和线路长度 |
| `cmm list fonts` | 本机可选字体的 ID 和显示名称 |
| `cmm list districts FILE`、`buildings`、`roads`、`traffic` | 行政区、建筑、路段、路况。用对应命令的 `--help` 查看全部可选字段 |
| `cmm theme get THEME` | 查看字段及当前值。可用 `--section` 缩小范围 |
| `cmm theme save THEME -o PATH` | 另存为 YAML 主题 |
| `cmm export FILE -o PATH` | 同步写出一个文件或一个 RMG 工程目录，返回实际路径 |

### 导出选项

| 选项 | 生效范围 | 用法 |
|---|---|---|
| `-o PATH` 或 `--output PATH` | 必填 | 根据扩展名选择 PNG、HTML 或 GIF。RMG 指定新目录 |
| `--view` | 通用 | `normal` 普通地图（默认），`transit` 公共交通图，`interchanges` 立交拼图，`rmg` 轨道工程 |
| `--theme THEME` | 除 rmg 外 | 内置主题 ID 或 YAML 路径，默认 `modern` |
| `--set PATH=VALUE` | 除 rmg 外 | 设置主题字段，可重复。也适用于 `theme get` 和 `theme save` |
| `--growth-stage N` | normal PNG | 建设进度 0 至 100，需要地图包含建设顺序 |
| `--growth-start N`、`--growth-end N` | normal GIF | 默认从 0 播到 100，起点必须小于终点 |
| `--duration-ms N` | normal GIF | 500 至 60000 毫秒，100 的整数倍，默认 3000 |
| `--size N` | normal GIF | 长边可选 512、1024（默认）、2048 像素 |
| `--size N` | 单图 PNG | 长边 512 至 32768 像素，默认 4096。保持范围比例，抗锯齿由引擎决定 |
| `--element-scale N` | 单图 PNG | 正数，控制文字、图标等元素的倍率。默认与长边同比缩放，2048 对应 0.5 |
| `--quality` | HTML | `smooth`、`standard`（默认）、`fine` |
| `--rotate DEG` | 除 rmg 外 | 顺时针 0、90、180 或 270 度，默认 0 |
| `--bounds X0 Z0 X1 Z1` | normal、transit | 手动取景，与 `--random` 互斥 |
| `--random SCENE` | normal、transit | 按场景选一处特写 |
| `--seed TEXT` | 随机特写 | 复现取景，省略时自动生成 |
| `--watermark-text TEXT` | normal、transit | 开启水印并加入非空文字 |
| `--show ID`、`--hide ID` | 除 rmg 外 | 逐个打开或关闭图层，可重复 |
| `--line ID` | transit、rmg | 仅选择给定线路，可重复 |
| `--transit-types TYPES` | transit | 逗号分隔的类型，如 `Bus,Metro`，忽略大小写 |
| `--transit-mask N` | transit | 白色蒙版强度，0 至 1，默认 0.6 |
| `--count N` | interchanges | 最多选取 1 至 24 处立交，默认 3 |
| `--tile-size PX` | interchanges | 单格边长 256 至 4096 像素，默认 1024 |
| `--dry-run` | 通用 | 返回计划。实际写入仍可能遇到内存不足、权限限制或新出现的同名文件 |
| `--overwrite` | 文件 | 允许替换已有目标。禁止覆盖输入地图或输入主题 |

## 脚本与 AI

给任一命令加 `--json`，标准输出只返回一个 UTF-8 JSON 对象，末尾换行。日志走标准错误。不要合并两条输出流。命令无需交互，也不会连接 AI 服务。

1. **发现参数。** `cmm --help --json` 列出命令，`cmm export --help --json` 给出参数类型、取值范围、适用格式和视图。程序版本见 `cmm --version --json`。
2. **只取需要的字段。** `info` 和 `list` 可用 `--fields` 指定逗号分隔的字段名。地图对象、字体和检查明细每页默认 20 条，`--limit` 为 1 至 200，`--offset` 从 0 开始。按 `nextOffset` 取下一页，值为 `null` 表示结束。问题汇总覆盖全部记录。
3. **使用返回的 ID。** 将地图名称、线路名称当作数据传递。脚本调用时逐项传参数，避免把名称插入 shell 命令字符串。
4. **区分计划和文件。** `data.status` 为 `planned` 时还没有产物。只有 `written` 才表示已写入，`target` 是绝对路径，`bytes` 是实际文件大小。

| 任务 | 预检和导出都可读取的 `data` 字段 |
|---|---|
| 随机特写 | `scene`、`seed`、`bounds`。重放时保留种子，或使用原始坐标 |
| 立交拼图 | `count` 为实际数量，`regions` 按从左到右、从上到下排列。`columns` 为列数，`tileSize` 为单格边长，`width` 和 `height` 为整图尺寸 |
| 公共交通图 | `transitTypes`、`transitMask` 记录类型和蒙版设置。`lineIds` 为 `null` 表示未按 ID 进一步筛选 |
| 自定义水印 | `watermarkText` 返回实际采用的文字 |
| 主题字段 | 使用 `--set` 时，`themeOverrides` 列出实际传入的字段和值 |
| 城市发展 | PNG 返回 `growthStage`。GIF 返回 `growthStart`、`growthEnd` 和 `durationMs` |
| RMG | `lineIds`、`files` 和 `skippedLineCount` 分别记录成功选中的线路、文件清单和跳过数量 |

下面的命令只查询第一条线路的 ID、名称和类型。

```powershell
cmm list lines "examples/cli-lines.cmm" --fields id,name,type --limit 1 --json
```

会得到以下结果，已排版便于阅读。

```json
{
  "schemaVersion": 1,
  "ok": true,
  "warnings": [],
  "data": {
    "items": [
      { "id": 1, "name": "测试公交 1", "type": "Bus" }
    ],
    "total": 2,
    "nextOffset": 1
  }
}
```

`schemaVersion` 表示命令行返回结构的版本。脚本应按退出码和 `error.code` 判断结果，消息文字供人阅读。下面的 PowerShell 示例只在预检成功后写入，遇到重名文件就停下。

```powershell
$job = @("export", "examples/cli-lines.cmm", "-o", "线路预览.png",
         "--view", "transit", "--line", "1", "--size", "1024", "--json")
$plan = cmm @job --dry-run | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $plan.ok) { throw $plan.error.message }
$result = cmm @job | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or -not $result.ok) { throw $result.error.message }
$result.data.target
```

## 错误处理

| 退出码 | 含义 | 怎么处理 |
|---|---|---|
| 0 | 成功，可能有警告 | 查看 `warnings`。检查明细在 `data.items` |
| 1 | 启动或内部错误 | 检查程序目录是否完整，保留命令和错误信息 |
| 2 | 参数或组合错误 | HTML 不接受 `--size`，改用 `--quality`。`INVALID_THEME_VALUE` 可用 `theme get` 核对范围。`LINE_TYPE_CONFLICT` 请核对线路类型 |
| 3 | 地图或主题不可用、检查发现错误、数据缺失 | 如 `INVALID_MAP`、`INVALID_THEME`、`LINE_NOT_FOUND`、`FEATURE_UNAVAILABLE`。核对文件和线路 ID。若能读取，`check` 会保留检查明细 |
| 4 | 目标冲突或写入失败 | `OUTPUT_EXISTS` 时换个路径。只有用户明确同意替换才加 `--overwrite`。遇到 `OUTPUT_WRITE_FAILED` 请检查目标和临时目录是否可写 |
| 5 | 渲染或网页资源错误 | `RENDER_FAILED` 时查看具体原因。遇到 `VIEWER_ASSETS_MISSING`，请检查安装包或重新构建 Viewer |
| 130 | 用户取消 | 检查任务是否仍需执行 |

程序先在目标旁写入临时文件或目录，完成后再交付。正常取消或失败时清理临时文件，并保留原有目标。
