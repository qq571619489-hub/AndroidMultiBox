AndroidMultiBox Windows 云端编译包

此包不是已编译的 EXE，而是用于 GitHub Actions 在 Windows 云端自动编译的项目源码。

请按 ChatGPT 提供的步骤，在 GitHub 新建一个空仓库，然后把本文件夹内的所有内容上传到仓库根目录。
上传后进入仓库顶部的 Actions，选择 “Build AndroidMultiBox for Windows”，点击 Run workflow。
等待工作流完成后，进入该次运行页面底部的 Artifacts，下载 AndroidMultiBox-Windows-x64。

编译会先运行 pytest 测试；测试失败则不会发布 EXE。
成品压缩包内有 AndroidMultiBox.exe 和使用说明。

要求：Windows 10/11 x64。Android 模拟器功能需要另外安装 Android Studio / Android SDK Emulator 并创建 AVD。
当前源码不具备 SOCKS5 全流量转发、UDP 转发、DNS/IPv6 防泄漏或 Fail-Closed 网络隔离能力。
