# 自己构建 Arkstar Host 的 APK

不需要 Gradle，不需要 Android Studio。全程命令行：`aapt2 + javac + d8 + zipalign + apksigner`。

## 0. 准备

```
JDK 21
Android SDK：platforms;android-34 + build-tools;34.0.0
环境变量：ANDROID_SDK_ROOT、JAVA_HOME
```

## 1. 三份二进制资源（不进仓库，体积大）

```
apk_src_v2/assets/runtime.zip        内置 Python 运行时      约 16.6 MB
apk_src_v2/assets/rootfs.tar.gz      PRoot Ubuntu 底包       约 247 MB（必需）
apk_src_v2/napcat_assets/            NapCat 官方包            约 34 MB
apk_src_v2/aibot_assets/prefetch.bin 加密后的抓图模块（可选）  约 13 KB
```

获取方式：
- 本机打包：从已有 release 或本地 Docker 产物拷进来
- CI：`.github/workflows/build-apk.yml` 会自动从"最近一条含必需资产的 release"下载

## 2. 注入机器人代码

```
mkdir apk_src_v2\aibot_assets
copy aibot\*.py apk_src_v2\aibot_assets\
```

`prefetch.bin` 由私有明文生成（不进仓库）：

```
cd aibot && python -X utf8 tools/pack_prefetch.py
```

## 3. 构建

```
cd apk_src_v2
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1 -Out ..\ArkstarHost.apk
```

成功会打印 `OK -> ...apk`。

## 4. 框架包（可选）

框架以"包"的形式提供，不放 APK 里：

```
<框架id>.fwpkg       tar.gz 改后缀
<框架id>.manifest.json  见 docs/framework-spec.md
```

放进 `apk_src_v2/assets/frameworks/` 就会打进 APK（体积小的内置包，例如 demo）。
大的框架包建议走 release 下载，由使用者在 App 内安装。

## 常见坑

```
· aapt2 在 Windows 上会把嵌套资源写成反斜杠
  → 读 assets 时按 "/" 归一化（Frameworks.openAsset 已处理）
· AndroidManifest.xml 必须 UTF-8 无 BOM
  → 别用 PowerShell 的 Set-Content 直接改中文注释，会写成 GBK 导致 aapt2 失败
· d8 不支持匿名内部类
  → 需要 Runnable 一律写命名类
· 首次安装要解压 247 MB rootfs，弱机会慢，别以为是卡死
```
