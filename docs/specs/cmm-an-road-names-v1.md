# CMM 二代 Addresses & Names 路名附件 v1

启用 Addresses & Names（A&N）的城市可以把同一条原版道路拆成多个命名组，也可以把不同道路的路段合为一组。导出器通过 [A&N 的路段查询方法](https://github.com/klyte45/CS2-AddressesMod/blob/0184312066ee0f69c805a07ba5ec677c46c01f38/BelzontAdr/Utils/AdrRoadAddressNumbering.cs#L87-L99) 获取命名组。没有有效分组时省略附件和声明。

二代 CMM 1.2 归档在 `city.json` 顶层以 `"an_road_names": "an-road-names.json"` 声明附件。该 ZIP 成员只允许出现一次，采用 UTF-8 JSON，解压后上限 32 MiB。

```json
{
  "version": 1,
  "roads": [
    {"name": "环湖路", "source": "custom", "segments": [101, 102]},
    {"name": "G-2 北 京沪高速", "source": "game", "segments": [103]}
  ]
}
```

每组的名称和路段列表均须非空。每个路段 ID 对应主地图中唯一的 `ROAD`，且在附件中只能出现一次。高速公路的编号、方向与名称合为单行纯文本。手动命名用 `custom`，自动生成用 `game`，沿用查看器的自动道路名开关。

查看器只覆盖组内路段的显示名，未分组路段沿用主地图字段。另存时恢复主地图中的原路名并保留附件。匿名化时清除路名并移除附件。缺少已声明的附件或路段引用无效时，读取失败。旧版查看器可能忽略附件，重新保存时可能丢失分组名称。

## 在查看器中使用

启用 A&N 后重新导出城市。在查看器打开“道路名称”查看手动命名的路段。词库生成的名称还需开启“使用游戏自动道路名”。接收地图的人无需安装 A&N。
