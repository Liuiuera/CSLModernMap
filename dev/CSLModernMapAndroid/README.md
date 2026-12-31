# CMM 安卓客户端

手机端复用 CMM Viewer，支持离线浏览、兴趣点搜索、驾车和公交路线规划及模拟导航。当前最低系统版本为 Android 10（API 29）。

## 打开地图

- 在电脑上打开地图，点击「开始」中的「发送到手机」。也可以从 HTML 导出结果进入。保持分享窗口打开，让手机和电脑连接同一局域网。
- 首次使用时点击蓝色「安装 CMM」，用手机相机扫码。Android 浏览器会尝试下载安装包，也可点击下载按钮。iPhone 和 iPad 可按页面指引添加到主屏幕。
- 打开 CMM，输入电脑上的六位字母数字连接码。Android 和 iOS 都能从连接码还原完整的局域网 IPv4 地址，输入时不区分大小写，可粘贴带空格的连接码。iOS 在电脑地址变更时会显示「连接」和新地址，轻点后切换。手机核对完整连接码后接收。也可在电脑窗口展开「局域网地址」，在手机上手动输入。Android 暂停自动查找，可以在接收设置中选择是否自动打开。
- 也可从文件打开已保存的 HTML。更换地图或回到本机地图列表可从右上角设置进入「返回 CMM 主界面」。
- 窗口打开期间，同一张地图可以重复接收。电脑使用所选地址的 TCP 6868 端口，通过 UDP 6868 向组播组 239.255.68.68 和所选网卡的子网广播地址发布连接码。关闭窗口停止分享。
- 两个入口在写入应用私有文件时定位场景，将位置和长度写入文件扩展属性 `user.cmm.scene`。已有地图首次打开时补建索引。WebView 只读取场景数据，不执行文件中的脚本。从文件导入的地图载入成功后替换上次导入的地图。电脑发送的地图接收完成后逐份保存，冷启动时可在首页「本机地图」中打开或移除。

在探索页点右上角设置，可切换「2D」「3D」和「3D 桥梁与地形」。第三档需要 HTML 包含高程数据。规划路线和模拟导航时，3D 只显示立体建筑，退出路线后恢复探索时的视图。

## 修改入口

- 独立 HTML、桌面内嵌预览和 Android 共用 `../CSLModernMapRenderer/viewer/src/`。布局在 `responsive.css`，浏览控件和视角在 `map-controls.ts`、`browse-camera.ts`，路线与模拟导航在 `routing/`。
- `app/src/main/` 负责系统文件选择、查找电脑、接收、系统返回和 WebView 本地资源读取。`boot.js` 把场景交给 Viewer。
- 桌面端入口在 `../CSLModernMapRenderer/winui/PhoneWindow.xaml.cs`，单文件传输在 `csmodernmap/engine/phone_share.py`。源码运行的 WinUI 调试版提供已构建的调试 APK。可在「局域网地址」中选择本机安卓模拟器，在模拟器中手动输入 10.0.2.2。
- `load.py` 直接构建共享 Viewer。正式版使用桌面导出的同一套资源，调试版在 `build/debug-viewer` 输出带调试探针的资源。Android 仅替换启动入口，打包脚本、样式和地图线程文件。

## Windows 构建

在本目录用 PowerShell 执行。已验证 Python 3.13、Node.js 24、JDK 21、Gradle 8.13 和 Android SDK 36。请安装 SDK Platform 36、Build Tools 35.0.0 和 Platform Tools，设置 `JAVA_HOME`、`ANDROID_HOME`，确保命令行可调用 Python、npm、Gradle 和 adb。首次构建会按锁文件和 Gradle 配置下载依赖，已有缓存时可加 `--offline`。

~~~powershell
python .\load.py --build-only
~~~

脚本运行 Viewer 类型检查和构建，生成 `app/build/outputs/apk/debug/app-debug.apk`。调试版包名为 `com.liuiuera.cmm.debug`，可与正式版 `com.liuiuera.cmm` 同时安装。构建不需要地图样本，地图不会打进 APK。

## 正式签名

在 Windows 发布机上安装 PowerShell 7，将 `pwsh.exe` 和 Android Build Tools 的 `apksigner.bat` 加入 PATH。设置 `ANDROID_USER_HOME`，在其下的 `cmm-signing` 目录保存以下文件，限制为发布账户可读。

- `cmm.p12` 是正式 PKCS12 密钥库，别名为 `cmm`。
- `password.dpapi` 是同一 Windows 账户通过 `ConvertFrom-SecureString` 保护的密钥库口令，单行保存。换机前需单独安全备份密钥库和原始口令，DPAPI 文件不能代替口令备份。

运行 `python .\load.py --release` 构建 R8 裁剪包，自动签名并核对证书 SHA-256，成功后输出 `app/build/outputs/apk/release/CMM.apk`。每次发布新的 Android 版本时，在仓库根目录的 `version.json` 递增 `android_version_code` 并更新 `android_version`（iOS 单独使用 `ios_version`），沿用原密钥。无密钥时可用 `--unsigned` 检查 Release 构建，生成的 `app-release-unsigned.apk` 不用于分发。

## 模拟器验证

启动 Android 16 模拟器后，运行以下命令安装并打开调试版。连接了多个模拟器时，用 `ANDROID_SERIAL` 指定目标设备号。

~~~powershell
python .\load.py
~~~

打开地图后可用 `node .\inspect.mjs state` 检查页面状态。桌面布局回归需要调试版 Viewer、Python Playwright、Chromium 和含泉都大学、泉都动物园的泉都 HTML 样本。将 `CMM_QUAN_HTML` 设置为样本路径后运行 `python .\test-layout.py`，截图写入 `build/screenshots/`。
