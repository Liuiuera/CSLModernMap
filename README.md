# CSLModernMap

[中文](#中文) · [English](#english)

## 中文

### 简介

CSLModernMap 渲染器用于查看和绘制《城市：天际线》和《城市：天际线 II》导出的城市地图。

两代游戏的[导出模组](codemod/README.zh-CN.md)负责从游戏中导出城市数据。查看器读取导出的地图，支持浏览和出图。

离线 HTML 的压缩图层需要浏览器支持 `DecompressionStream('gzip')`。该接口从 Chrome / Edge 80、Firefox 113、Safari / iOS 16.4 起提供。打开地图还需要 WebGL 2 和对网页脚本的支持。桌面应用的普通预览不依赖此解压接口。

Windows 查看器使用 WinUI，macOS 查看器使用 AppKit 和 WKWebView。两端共用渲染引擎，支持 `.cmm`、`.cmm.gz` 及历史 `.mmap`、`.mmap.gz` 文件。可以导出 PNG 图片、HTML 网页地图、RMG 和 RMP 线路项目；内嵌的 Rail Map Painter（RMP）用于编辑线路图。

本项目包含由 OpenAI Codex 辅助生成的代码。

### 开始使用

1. 安装并启用对应游戏的 CSLModernMap Mod，载入城市。
2. 在 Mod 的设置页面选择导出城市数据，或选择“导出并打开”。
3. 在查看器中打开导出的文件，调整主题、图层和显示范围，再选择所需的导出格式。

阅读 [CMM 使用指南](docs/wiki/Home.md)，或查阅[功能百科](docs/wiki/Reference.md)和[术语词典](docs/wiki/Glossary.md)。使用 [cmm 命令行](docs/CLI.md)可以查询城市数据、调整主题并导出图片、离线网页或 RMG 工程。

macOS 构建及运行说明见 [macOS 查看器](dev/CSLModernMapRenderer.macOS/README.md)。

自行编译请参阅[构建说明](docs/构建说明.md)。Windows 查看器支持 x64、Windows 10 19041 及以上版本。

### 项目构造与构建

| 目录 | 内容 |
| --- | --- |
| `codemod/CS1/`、`codemod/CS2/` | 两代游戏的导出模组 |
| `dev/CSLModernMapRenderer/winui/` | Windows 查看器 |
| `dev/CSLModernMapRenderer.macOS/` | Intel macOS 13+ 查看器（AppKit 和 WKWebView） |
| `dev/CSLModernMapRenderer/csmodernmap/` | Python 数据读取、地图渲染与导出引擎 |
| `dev/CSLModernMapRenderer/viewer/` | MapLibre 网页预览 |
| `dev/third_party/rmp/` | 固定版本的 RMP 源码及本地修改 |
| `assets/` | 地图图标与来源声明 |
| `tools/` | 构建、打包、翻译与资源生成工具 |

构建使用 Python 3.13、Node.js 24 和 .NET SDK 10。WinUI 功能区使用 RibbonSpace。依赖许可见[许可说明](LICENSING.md)。

单仓库维护两个平台客户端。Windows 使用 .NET SDK、WinUI 和 Windows 打包工具；macOS 使用 Xcode 命令行工具、AppKit、WKWebView 及 DMG 打包工具。网页预览与线路编辑器从同一份源码构建，macOS 构建设置 `CSLMM_MACOS_BUILD=1` 以兼容 Safari 16；Windows 使用默认构建目标。

### 版权与许可

CSLModernMap 自有代码版权归 Liuiuera（少糖烧仙草）及相应贡献者所有。本仓库中的自有游戏模组、查看器、引擎和工具采用 GPL-3.0-only。第三方代码、字体、图标和衍生部分保留各自的版权与许可。

许可范围见 [LICENSING.md](LICENSING.md)，GPL 正文见 [LICENSE](LICENSE)，第三方说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。发行时需保留各组件的完整许可，并核对最终包内的实际依赖。

《城市：天际线》及相关名称、标识归各自权利人所有。本项目是社区项目，与游戏开发商、发行商及交通运营机构无隶属或背书关系。

### 鸣谢

感谢 CSLMapView 的城市数据导出工作，以及 [Rail Map Painter](https://github.com/railmapgen/rmp) 的线路图编辑器。感谢 MapLibre、Shapely、Map Icons、Tabler Icons、Fluent UI System Icons、Noto Sans 及其他依赖项目的作者，也感谢提供翻译、问题反馈和城市数据验证的贡献者。许可与来源详见第三方说明。

## English

### Introduction

The CSLModernMap renderer displays and renders city maps exported from Cities: Skylines and Cities: Skylines II.

The [in-game mods](codemod/README.md) export city data. The viewer reads those files to display and export maps.

Compressed layers in offline HTML require `DecompressionStream('gzip')`, available from Chrome / Edge 80, Firefox 113 and Safari / iOS 16.4. The map also requires WebGL 2 and JavaScript support. The desktop app's normal preview does not use this decompression API.

The Windows viewer uses WinUI; the macOS viewer uses AppKit and WKWebView. Both share the rendering engine and read `.cmm`, `.cmm.gz`, and legacy `.mmap` and `.mmap.gz` files. Outputs include PNG images, HTML web maps, and RMG and RMP transit projects. An embedded Rail Map Painter (RMP) editor lets you edit transit diagrams.

This project contains code generated with assistance from OpenAI Codex.

### Getting started

1. Install and enable the CSLModernMap mod for your game, then load a city.
2. Open the mod's settings and export the city data, or choose the export-and-open action.
3. Open the exported file in the viewer, adjust the theme, layers and map extent, then choose an output format.

See the [user guide](docs/wiki/Getting-Started.md) for everyday use. The [cmm command line](docs/CLI.md) (Chinese) lets you query city data, edit themes and export images, offline maps or RMG projects.

See [Build instructions](docs/构建说明.md) (Chinese) to compile the application. The Windows viewer supports x64 Windows 10 build 19041 or later.

### Structure and building

| Directory | Contents |
| --- | --- |
| `codemod/CS1/`, `codemod/CS2/` | In-game map exporters for both games |
| `dev/CSLModernMapRenderer/winui/` | Windows viewer |
| `dev/CSLModernMapRenderer.macOS/` | Intel macOS 13+ viewer (AppKit and WKWebView) |
| `dev/CSLModernMapRenderer/csmodernmap/` | Python data reader, map renderer and export engine |
| `dev/CSLModernMapRenderer/viewer/` | MapLibre web preview |
| `dev/third_party/rmp/` | Pinned RMP source and local modifications |
| `assets/` | Map icons and provenance notices |
| `tools/` | Build, packaging, translation and resource generation tools |

Building uses Python 3.13, Node.js 24 and .NET SDK 10. The WinUI ribbon uses RibbonSpace. See [Licensing](LICENSING.md) for dependency terms.

Both platform clients are maintained in this repository. Windows uses WinUI and the Windows packaging tools; macOS uses Xcode command-line tools, AppKit, WKWebView and DMG packaging. Both build the same web preview and editor sources; set `CSLMM_MACOS_BUILD=1` for the macOS Safari 16 target, and use the default target for Windows.

### Copyright and licensing

CSLModernMap-owned code is copyright Liuiuera (少糖烧仙草) and its respective contributors. The project-owned game mods, viewer, engine and tools in this repository use GPL-3.0-only. Third-party code, fonts, icons and derived portions retain their respective copyrights and licenses.

See [LICENSING.md](LICENSING.md) for license scope, [LICENSE](LICENSE) for the GPL text, and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for third-party notices. Distributions must retain each component's full license and be checked against their actual bundled dependencies.

Cities: Skylines and related names and marks belong to their respective owners. This community project is not affiliated with or endorsed by the game developers, publishers or transit operators.

### Acknowledgements

Thanks to CSLMapView for its city export work and [Rail Map Painter](https://github.com/railmapgen/rmp) for its transit diagram editor. Thanks also to the authors of MapLibre, Shapely, Map Icons, Tabler Icons, Fluent UI System Icons, Noto Sans and other dependencies, and to contributors who provide translations, issue reports and city data validation. See the third-party notices for licenses and provenance.
