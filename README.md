# Arkstar Host

> 让好用的机器人框架，跑在一台闲置的低端安卓手机上。
> 一个 APK，装完即用，不需要 root，不需要常开的电脑。

> **非商业授权**：源码可见，但**禁止任何商业使用**（详见 [LICENSE](LICENSE)）。
> 它**不是** OSI 开源项目，请勿用 "open source" 宣传。

[![Release](https://img.shields.io/github/v/release/Yehua-1145/arkstar?style=flat-square&label=release&color=2ad4c6)](https://github.com/Yehua-1145/Arkstar-Host/releases)
[![Platform](https://img.shields.io/badge/Android-7.0%2B-3DDC84?style=flat-square&logo=android&logoColor=white)](https://github.com/Yehua-1145/Arkstar-Host)
[![License](https://img.shields.io/badge/license-NonCommercial-orange?style=flat-square)](LICENSE)

## 我们解决什么问题

```
好用的机器人框架（AstrBot 等）默认要一台常开的电脑或 VPS
旧手机性能够、还省电，却因为"环境装不上 / 装完跑不动"被白白闲置
```

Arkstar Host 就是这中间那一层：**它不自己实现机器人逻辑，而是当宿主**——
把容器、运行时、保活、日志、扫码、备份都做好，让框架专心做框架。

```
┌──────────────────────────────────────────┐
│ Arkstar Host（本 APK）                    │
│  · 容器：内置 PRoot Ubuntu 22.04           │
│  · 运行时：内置 Python 3 + 依赖，装完不联网  │
│  · 保活：前台服务 + 唤醒锁 + 电池白名单      │
│  · 控制台：状态/日志/任务/设置/扫码          │
│  · 内置能力：抓图、发消息、设备状态、截图     │
├──────────────────────────────────────────┤
│ 框架（可插拔）                             │
│  · 本版内置：Linux QQ + NapCat + 机器人服务  │
│  · 下一版：AstrBot 等以"框架包"方式接入      │
└──────────────────────────────────────────┘
```

## 当前版本（2.2.x）

这一版是**内置 QQ 机器人的完整版**：装完就能扫码登录、群里对话、看图、查电量、定提醒。

| 能力 | 说明 |
|---|---|
| 内置 QQ 协议端 | Linux QQ + NapCat，全在 APK 内，无需自建 |
| 一键准备 | 选 QQ 安装包 → 自动建容器、装依赖、装协议端、启动 |
| 扫码登录 | 协议端没跑会自动拉起；码过期自动换（最多 3 次） |
| 保活 | 前台服务 + 唤醒锁 + 电池白名单 + 子进程上限自检 |
| 掉线自愈 | 检测到离线自动重连；可配邮件通知 |
| 内置能力 | 抓图、发消息、设备状态、截图、图库轮换 |
| 老机型适配 | 见下节 |

## 为什么能跑在老机型上

```
· PRoot 以原生库方式运行，绕开 Android 链接器命名空间限制
· 纯 Java 解 tar（自己处理符号链接），不依赖系统 tar 的差异
· 首次安装零联网：rootfs 与依赖都在包内，弱网/小存储也能一次装完
· 状态判定用"标记 + 一次试跑"，不再周期性真跑 proot
· 取码/重启避免全盘 IO；出码期间保留上一张图，不闪断
· 唤醒锁 + 电池白名单 + phantom process 上限自检
```

## 快速开始

```
1. 准备一个 arm64 的 Linux QQ 安装包（.deb）—— 版权原因不能随包分发
   —— 下载地址在 App 内「下载 Linux 版 QQ」里有跳转
2. 安装 APK，打开，填 QQ 号、选 .deb、点「开始准备」（首次约 4~6 分钟）
3. 下一步 → 权限（自动申请）→ 下一步 → 进入控制台
4. 右上「扫码」→ 手机 QQ 扫码确认 → 机器人上线
```

要求：Android 7.0+ / arm64 / 建议 3 GB 内存以上 / 约 1.5 GB 可用空间。

## 内置能力（框架可共享）

框架不需要 import 我们的代码，直接调本机 HTTP 即可（同一个 WebUI token 鉴权，按框架包的 `tools` 白名单授权）：

| 能力 | 接口 |
|---|---|
| 抓图 | `GET /api/tools/grab?kind=safe\|r18&n=5` |
| 发消息 | `POST /api/tools/send_qq?to=<uin>&text=` |
| 设备状态 | `GET /api/tools/device` |
| 截图 | `GET /api/tools/screenshot` |
| 图库轮换 | `POST /api/tools/rotate` |

统一返回 `{"ok":bool,"data":...,"err":""}`。

## 接入新框架

一个框架 = 一个 `tar.gz` + 一个 `manifest.json`（启动命令、端口、健康检查、依赖步骤）。
规范见 [docs/framework-spec.md](docs/framework-spec.md)，定位与路线见 [docs/positioning-and-roadmap.md](docs/positioning-and-roadmap.md)。

```
安装：解包 → 跑 install.steps → 标记 installed
启动：分配端口 → 后台启动 → HTTP 健康探测
停止：按 pid 杀进程组
升级：保留 data/，替换 root/
```

## 和常见方案的区别

| | 常见手机 bot | Arkstar Host |
|---|---|---|
| 要 root 吗 | 部分要 | **不要** |
| 首次部署 | 要电脑配合 | **一个 APK，手机上完成** |
| 掉登录 | 等人工发现 | **自动换码 + 通知通道** |
| 框架可换吗 | 绑定单一框架 | **manifest 驱动，可插拔** |
| 数据去哪 | 常走第三方中转 | **全在本机** |

诚实说明：

```
· 首次部署不是"一键"：QQ 客户端要你自己准备（版权原因）
· 无 root / 无 Shizuku 时，App 被系统冻结，协议端仍会掉（会自愈，但会短暂离线）
· phantom process 上限在非 shell 身份下读不到，只能显示子进程数
. AI太好用了你们知道吗？完美解决了只会单一编程语言的问题。
```

## 文档

- [定位与路线](docs/positioning-and-roadmap.md)
- [框架接入规范](docs/framework-spec.md)
- [下一轮计划](docs/roadmap-next.md)

## License

源码可见，**禁止商业使用**。详见 [LICENSE](LICENSE)。
