# CSLModernMap 渲染器

Windows WinUI 和 macOS AppKit 查看器共用 Python 渲染引擎与网页预览。

| 路径 | 职责 |
|---|---|
| `winui/` | WinUI 界面、引擎进程协议与 Windows 组装 |
| [`csmodernmap/cli/`](../../docs/CLI.md) | 主题、地图查询和导出命令 |
| `csmodernmap/` | CMM／历史格式读取、共享业务与地图渲染 |
| `resources/`、`styles/` | 翻译、字体、图标与主题 |
| `viewer/` | 共用 MapLibre 网页预览 |
| `main.py` | `engine` 协议入口与引擎自检 |
| `build_nuitka.py` | 使用标准 Nuitka 打包 `CSLModernMapEngine.exe` |

Windows 界面使用 WinUI 可执行文件启动。[macOS 查看器](../CSLModernMapRenderer.macOS/README.md)提供单独的构建和启动说明。构建与资源维护工具位于 `tools/renderer/`。

道路与分区几何使用 Shapely 和 GEOS。

地图文字使用系统已安装的字体。请先在操作系统中安装所需字体，重启应用后按字体族名选择。旧主题中的字体文件路径和未安装的字体会回退到系统字体。程序不再扫描或迁移旧字体目录。导出的 HTML 只引用字体族名，在其他设备上显示的字形可能不同。

构建网页预览后，可从仓库根目录运行引擎自检。

```powershell
python -m pip install -r dev/CSLModernMapRenderer/requirements.txt
.\cmm.cmd list themes
.\cmm.cmd info examples/cli-lines.cmm --json
.\cmm.cmd export examples/cli-lines.cmm -o map.png --view transit --line 1
.\cmm.cmd export examples/cli-lines.cmm -o map.html
python dev/CSLModernMapRenderer/main.py self-check
```

完整编译与源码界面启动见 [构建说明](../../docs/构建说明.md)。
