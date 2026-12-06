# Arkstar Host

> 让好用的机器人框架，跑在一台闲置的低端安卓手机上。
> 一个 APK，装完即用：不需要 root，不需要 Shizuku，不需要常开的电脑。

> **非商业授权**：源码可见，但禁止任何商业使用（详见 [LICENSE](LICENSE)）。
> 它不是 OSI 开源项目，请勿用 "open source" 宣传。

[![Release](https://img.shields.io/github/v/release/Yehua-1145/Arkstar-Host?style=flat-square&label=release&color=2ad4c6)](https://github.com/Yehua-1145/Arkstar-Host/releases)
[![Platform](https://img.shields.io/badge/Android-7.0%2B-3DDC84?style=flat-square&logo=android&logoColor=white)](https://github.com/Yehua-1145/Arkstar-Host)
[![License](https://img.shields.io/badge/license-NonCommercial-orange?style=flat-square)](LICENSE)

## 我们解决什么问题

```
好用的机器人框架（AstrBot / NoneBot2 / Koishi / Yunzai）默认要一台常开的电脑或 VPS
旧手机性能够、还省电，却因为"环境装不上 / 装完跑不动 / 不会保活"被白白闲置
```

Arkstar Host 是中间那一层：**它不实现机器人逻辑，只当宿主**——
把容器、运行时、保活、自愈、扫码、配置、远程都做好，让框架专心做框架；
框架全挂的时候，内置机器人还能顶上。

```
┌────────────────────────────────────────────────┐
│ Arkstar Host（本 APK）                          │
│  · 容器：内置 PRoot Ubuntu，免 root / 免 Shizuku  │
│  · 运行时：内置 Python / rootfs，首装可离线       │
│  · 保活：前台服务 + 唤醒锁 + 电池白名单 + 看门狗   │
│  · 自愈：协议端掉线自动拉起，框架崩溃自动重启       │
│  · 控制台：状态 / 扫码 / 框架 / 插件 / 模型 / 日志 │
│  · 兜底：内置 QQ 机器人（不依赖任何框架）          │
├────────────────────────────────────────────────┤
│ 协议端：Linux QQ + NapCat（OneBot v11 :3001）    │
├────────────────────────────────────────────────┤
│ 框架（manifest 驱动，可插拔）                     │
│  AstrBot · NoneBot2 · Koishi · Trss-Yunzai       │
└────────────────────────────────────────────────┘
```

## 下载（1.1 Beta）

👉 **[发布页](https://github.com/Yehua-1145/Arkstar-Host/releases)**（有网时上传，当前构建号 2.2.166）

| 文件 | 说明 | 体积 |
|---|---|---|
| `Arkstar-Host-2.2.166-单机版.apk` | **单机版**：内置机器人 + 控制台，不含框架包 | 359.1 MB |
| `Arkstar-Host-2.2.166-全内置版.apk` | **全内置版**：多内置 4 个框架包 | 383.6 MB |
| `Arkstar-Frameworks-2.2.166-框架包.zip` | 框架包：单机版按需解压导入 | 24.5 MB |
| `SHA256SUMS.txt` | 校验值 | — |

两个版本的区别：

```
单机版  = 装完就能用（扫码 + 填 Key），需要框架时再导入
全内置版 = 装完还能直接启动 AstrBot/NoneBot2/Koishi/Yunzai
```

签名：正式密钥（`CN=Arkstar Host`），SHA-256 证书指纹
`71be6e45505eb26da144f1867d288b2577a692866629fd382dd0277ce87285fe`。
从旧的测试版（debug 签名）升级需要先卸载再安装。

## 1.1 Beta 新增了什么

```
· 插件市场：一个入口装 AstrBot / Koishi 插件（本地导入一直保留）
· 四框架统一聊天：AstrBot / NoneBot2 / Koishi / Yunzai 都能私聊回复、群聊 @ 回复
· 能力共享：宿主/其它框架可以调用框架里的命令插件（能力桥 + 插件中间人）
· 接管模式：内置机器人 / 框架接管，一键切换，状态实时
· 事件技能：进群欢迎、退群通知、被戳回应、撤回提醒（宿主直接处理，不依赖框架）
· 共享文件夹：宿主与所有框架零拷贝共享文件（配额可调、可清理）
· 4GB 适配：框架堆上限自动下调、插件体积阻断、一次只跑一个框架的建议
· 合规：THIRD_PARTY_NOTICES、市场抓取限速、第三方框架许可证说明
```

## 已知限制（务必阅读）

```
1. QQ 协议端上游已停更（NapCat 2026-11 清库）：
   仍可用但不再更新，账号有风控/踢号风险；协议端可插拔在 v1.2
2. Koishi 官方市场索引在境外：国内直连会失败，需要代理；
   失败时请用「本地导入」或「打开 Koishi 面板」手动安装
3. AstrBot 较重（常驻 250~460MB），4GB 设备不建议与其它框架同时运行
4. 4GB 真机尚未做 72 小时长稳验收（当前验收机为 6GB 小米 6）
5. 依赖框架内部 API（AstrBot 安装接口/平台配置、Koishi 事件管线）：
   框架升级可能导致对应功能失效，属预期
6. 非消息事件/异步主动推送/真实管理员权限操作暂不支持跨框架共享
```

## 支持哪些框架（真机验证）

| 框架 | 安装 | 启动到健康 | 端口 | 备注 |
|---|---|---|---|---|
| 内置机器人 | 开箱 | 秒级 | — | 默认方案，不依赖框架 |
| AstrBot 4.26.7 | 7~8 分钟 | ~80 s | 6185 | 功能最全，配置可在本控制台改 |
| NoneBot2 2.5.0 | 1~3 分钟 | ~7 s | 6188 | 最轻，适合低端机 |
| Koishi 4.18 | 首装 55 s | ~4 s | 6187 | 预置反注入/刷屏防护、192 MB 上限 |
| Trss-Yunzai 3.1.3 | 首装 56 s | ~10 s | 6230 | 走 OneBot v11（不用 icqq） |

所有框架都**只连 `127.0.0.1:3001`**（NapCat 的 OneBot v11），不会自己登录 QQ——
同一个 QQ 只应有一个机器人接管，避免双回复。

## 快速开始

```
1. 装 APK（Android 7.0+ / arm64 / 建议 3 GB 内存 / 约 2 GB 可用空间）
2. 准备一个 arm64 的 Linux QQ 安装包（.deb）—— 版权原因不随包分发，App 内有跳转
3. 打开 App → 准备容器 → 扫码登录 → 等「QQ 在线」（首次 40~90 秒）
4. 控制 → 模型：填 OpenAI 兼容的 Key，点「测当前模型」
5. 群聊：设置群白名单（群里需 @ 机器人）
```

需要框架时：`控制 → 框架 → ＋导入框架包`，选 `.fwpkg` 文件（或解压框架包 zip 后导入）。

## 控制台能做什么

```
4 个 tab：对话 / 控制 / 市场 / 设置

对话：和机器人聊天 + 顶栏状态（QQ/协议端/框架接管实时显示）
控制：6 个分组（概览 · 机器人 · 群与消息 · 扩展 · 媒体 · 运行与诊断）
      胶囊导航，日志/任务合并进控制页
市场：AstrBot 市场 / Koishi 市场 / 本地导入，一个入口装各框架插件
设置：关于 / Root / 备份与恢复 / 抓图模式 / 第三方许可
```

## 自动做的事（代替你跑重复步骤）

```
· 协议端没跑 → 自动拉起；4 分钟不通 → 看门狗重拉
· 二维码过期 → 自动换码（最多 3 次）
· 框架崩溃 → 宿主重启它；全挂 → 内置机器人继续回消息
· 页面切到后台 → 停止轮询，省电省 CPU
· 过夜采样：电量 / 内存 / 进程 / 掉线，每 5 分钟一条
```

## 为什么能跑在老机型上

```
· PRoot 以原生库方式运行，绕开 Android 链接器命名空间限制
· 纯 Java 解 tar（自己处理符号链接），不依赖系统 tar 差异
· 首装可离线：rootfs 与运行时都在包内（框架依赖才需联网）
· 状态判定用"标记 + 一次试跑"，不周期性真跑 proot
· 唤醒锁 + 电池白名单 + phantom process 自检
```

## 内置能力（框架可共享）

框架不需要 import 我们的代码，直接调本机 HTTP（同一个 WebUI token 鉴权）：

| 能力 | 接口 |
|---|---|
| 抓图 | `GET /api/tools/grab?kind=safe\|r18&n=5` |
| 发消息 | `POST /api/tools/send_qq?to=<uin>&text=` |
| 设备状态 | `GET /api/tools/device` |
| 截图 | `GET /api/tools/screenshot` |
| 图库轮换 | `POST /api/tools/rotate` |

统一返回 `{"ok":bool,"data":...,"err":""}`。

## 接入新框架

一个框架 = 一个 `tar.gz` + 一个 `manifest.json`（启动命令、端口、健康检查、安装步骤），
可选 `console.json` 让它的配置出现在本控制台。

- 规范：[docs/framework-spec.md](docs/framework-spec.md)
- 控制台配置：[docs/framework-spec.md](docs/framework-spec.md)（「控制台配置」章节）
- 信息架构：[docs/ux-layout.md](docs/ux-layout.md)

## 和常见方案的区别

| | 常见手机 bot | Arkstar Host |
|---|---|---|
| 要 root 吗 | 部分要 | 不要 |
| 要 Shizuku 吗 | 部分要 | 不要 |
| 首次部署 | 要电脑配合 | 一个 APK，手机上完成 |
| 掉登录 | 等人工发现 | 自动换码 + 自愈 + 通知 |
| 框架可换吗 | 绑定单一框架 | manifest 驱动，4 个已真机验证 |
| 插件入口 | 各自找 | 控制台内置各家仓库与面板入口 |
| 数据去哪 | 常走第三方中转 | 全在本机（Key 只存手机） |

## 诚实说明（已知限制）

```
1. QQ 协议端上游已停止更新（NapCat 2026-11 清库）：
   已装版本仍可用，但风控/踢号风险存在；协议端可插拔是下一版重点
2. 首次部署不是"一键"：QQ 客户端要你自己准备（版权原因不能随包分发）
3. 无 root / 无 Shizuku 时，App 被系统冻结协议端仍会掉（会自愈，但会短暂离线）
4. 框架内存成本真实：NoneBot2 ≈ +300 MB，AstrBot 常驻 ≈ +235 MB
5. 同一 QQ 只能有一个机器人接管（内置或某个框架），不能并行
6. 框架包遵循各自许可证（AGPL/GPL/MIT），详见各框架包内说明
```

## 文档

- [定位与路线](docs/positioning-and-roadmap.md)
- [框架接入规范](docs/framework-spec.md)
- [部署指南](docs/deploy-guide.md)
- [控制台布局规范](docs/ux-layout.md)
- [生态位调研](docs/research-ecosystem-position.md)
- [插件通用化调研](docs/research-plugin-standard.md)

## 许可

非商业许可：源码可见、可自行修改使用，**禁止任何商业用途**。
详见 [LICENSE](LICENSE)。

> v1.1.0 起：全内置版约 545MB，容器约 4.3GB，建议设备 ≥10GB 可用存储。
