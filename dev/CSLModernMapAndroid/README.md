# CMM 安卓客户端

手机端复用 CMM Viewer，支持离线浏览、兴趣点搜索、驾车和公交路线规划及模拟导航。当前最低系统版本为 Android 10（API 29）。

## 打开地图

- 打开地图，在「开始」中点「发送到手机」，选择 Android 和手机可达的电脑局域网地址。也可以从 HTML 导出结果进入。手机和电脑需连接到同一可信局域网。
- 首次安装时点「生成安装码」，用手机相机扫码，在安装引导页点「下载 Android 版」，打开下载的 `CMM.apk`，按系统提示安装。安装码五分钟内可重复下载。源码运行时先用 `python .\load.py --release` 构建正式 APK，装配版直接使用 `engine/CMM.apk`。
- 安装完成或已有 CMM 时，点「生成地图码」。这会关闭安装包下载并准备地图。取消或关闭窗口会停止当前分享。
- 手机点「扫码连接电脑」，扫码后核对城市和大小，点「接收并打开」。也可点「从手机选择文件」选择已保存的 HTML。更换地图从右上角设置进入「打开地图」。
- 传输使用明文 HTTP，仅适合可信局域网。地图码在两分钟内可领取一次。电脑端按 HTTP 请求使用一级 gzip 流式压缩，安卓系统自动解压。进度、长度和 SHA-256 均按原始 HTML 计算。
- 两个入口在写入应用私有文件时定位场景，将位置和长度写入文件扩展属性 `user.cmm.scene`。已有地图首次打开时补建索引。WebView 只读取场景数据，不执行文件中的脚本。载入成功后原子替换旧地图，载入失败则删除临时文件。

在探索页点右上角设置，可切换「2D」「3D」和「3D 桥梁与地形」。第三档需要 HTML 包含高程数据。规划路线和模拟导航时，3D 只显示立体建筑，退出路线后恢复探索时的视图。

## 修改入口

- 独立 HTML、桌面内嵌预览和 Android 共用 `../CSLModernMapRenderer/viewer/src/`。布局在 `responsive.css`，浏览控件和视角在 `map-controls.ts`、`browse-camera.ts`，路线与模拟导航在 `routing/`。
- `app/src/main/` 负责系统文件选择、扫码、接收、系统返回和 WebView 本地资源读取。`boot.js` 把场景交给 Viewer。
- 桌面端入口在 `../CSLModernMapRenderer/winui/PhoneWindow.xaml.cs`，单文件传输在 `csmodernmap/engine/phone_share.py`。WinUI 调试版另提供本机安卓模拟器地址，模拟器后置摄像头需开启。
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

运行 `python .\load.py --release` 构建 R8 裁剪包，自动签名并核对证书 SHA-256，成功后输出 `app/build/outputs/apk/release/CMM.apk`。每次发布新的 Android 版本时，在 `app/build.gradle` 递增 `versionCode` 并更新 `versionName`，沿用原密钥。无密钥时可用 `--unsigned` 检查 Release 构建，生成的 `app-release-unsigned.apk` 不用于分发。

## 模拟器验证

启动 Android 16 模拟器后，运行以下命令安装并打开调试版。连接了多个模拟器时，用 `ANDROID_SERIAL` 指定目标设备号。

~~~powershell
python .\load.py
~~~

打开地图后可用 `node .\inspect.mjs state` 检查页面状态。桌面布局回归需要调试版 Viewer、Python Playwright、Chromium 和含泉都大学、泉都动物园的泉都 HTML 样本。将 `CMM_QUAN_HTML` 设置为样本路径后运行 `python .\test-layout.py`，截图写入 `build/screenshots/`。
