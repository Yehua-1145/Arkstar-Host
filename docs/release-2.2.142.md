# Arkstar Host 2.2.142 · 发布说明（两个版本）

> 发布日期：2026-12-05
> 定位：把 QQ 协议端 + 机器人服务跑在自己手机上的**宿主**，不实现机器人逻辑本身。

## 一、两个版本怎么选

| | 单机版 | 全内置版 |
|---|---|---|
| 文件 | Arkstar-Host-2.2.142.apk | Arkstar-Host-2.2.142-full.apk |
| 体积 | 358.8 MB | 383.3 MB |
| 内置机器人 | ✅ | ✅ |
| 框架包 | 无（用「导入框架包」添加） | 4 个全内置 |
| 适合谁 | 只想要机器人、或按需装框架 | 想直接试多个框架 |

额外提供 **Arkstar-Frameworks-2.2.142.zip**（4 个框架包 + README + SHA256），
单机版用户「需要哪个解压哪个」，再在控制台「框架 → 导入框架包」里导入。

## 二、这一版新增

```
· 多框架真机验证 4 个：AstrBot 4.26.7 / NoneBot2 2.5.0 / Koishi 4.18.11 / Trss-Yunzai 3.1.3
· 框架导入：控制台「导入框架包」（系统文件选择器）+ 可导入列表
· 插件入口（新增）：每个框架卡片带「插件管理」（打开框架自己的面板）
  与「插件商店」（跳到该框架的插件仓库）；控制页新增「插件」卡片
· 性能卡：本机 CPU 占用 / 线程 / 可用内存 / 运行中框架数（MIUI 可读）
· 页面不可见时停止所有轮询（更省电、更跟手）
· 协议端/Xvfb 启动参数可配：nice、QQ flags、Xvfb 分辨率（默认 720x1280x24）
· 扫码/换码路径与冷启动路径的 Xvfb 分辨率统一
```

## 三、框架矩阵（真机实测）

```
AstrBot 4.26.7    7.2MB 包  ~300MB 依赖  首装 7~8 分钟  启动 ~80s  端口 6185
NoneBot2 2.5.0    6.8KB 包  ~26MB 依赖   1~3 分钟      启动 ~7s   端口 6187
Koishi 4.18.11    4.3MB 包  Node 共享    首装 55s/复用 4s  启动 3.6s  端口 6186
Trss-Yunzai 3.1.3 13.1MB 包 Node+Redis   首装 56s      启动 9.9s  端口 6230
```

关于 Koishi（这一版的重点之一）：

```
· 一键安装：不用装 Node、不用配 OneBot，首装 55 秒、启动 4 秒
· 预置消息防护（arkstar-guard）：反注入 / 超长 / @全体 / 刷屏，可在配置里关
· 内存上限 192MB + 掉线由宿主自愈
（说明：这是"宿主预置配方"，不是 Koishi 分支；改动清单见框架包内 PATCHES.md）
```

## 四、插件入口说明

```
插件由各框架自己管理，宿主提供入口：
  · 框架卡片 →「插件管理」= 打开该框架自己的面板
  · 框架卡片 →「插件商店」= 打开该框架的插件仓库
      AstrBot    https://plugins.astrbot.app/
      Koishi     https://koishi.chat/zh-CN/plugins/
      NoneBot2   https://nonebot.dev/store/plugins
      Trss-Yunzai https://github.com/yhArcadia/Yunzai-Bot-plugins-index
内置机器人没有插件系统（它的能力在「模型/图库/任务」里直接配置）。
```

## 五、校验

```
单机版   358.8 MB  SHA256 04CBF1C3C5C4D88DACB11F8D042C1EDA7EFA984DD2484C1524E72B60E9DDE93A
全内置版 383.3 MB  SHA256 320066846D75A9A9388CE9CA1A5FE004B953B26F0CD342C3EBE25E4F2DAFD2B3
框架包   24.5 MB  SHA256 48CA027FD91D602767766B5AF1AD6EECB1F884277386689B71865F3773B355C8
版本     versionCode 305 / versionName 2.2.142
签名     apksigner 校验通过
```

## 六、已知限制

```
1. QQ 协议端上游已死（NapCat 2026-11-12 清库）→ 仍可用但不再更新，风控风险存在
2. 同一 QQ 只能由一个机器人接管（内置或某个框架）
3. 框架内存成本：NoneBot2 ≈ +300MB、AstrBot 常驻 ≈ +235MB
4. 导入框架时：Android 11+ 请用「导入框架包」文件选择器；
   Download/Arkstar 目录扫描在部分机型读不到（已在 UI 提示）
5. 远控 APK 目前验证了回环/局域网，异地需主机开放 Tailscale 网段（下一版）
6. 许可证：AGPL/GPL 框架随包或随 zip 分发需遵守各自许可；建议关注后续"按需下载"方案
```

## 七、下一版计划

```
P0 稳定性与流畅：UI 帧率指标、proot 层负载实验、SSE 日志
P1 协议端可插拔：OneBot v11 后端抽象 + 至少 2 个后端
P2 通用能力：MCP 客户端 + 对齐 Agent Skills（SKILL.md）
P3 跨端宿主：host_core 已有 Docker/Linux 版（nonebot2 在容器内跑通）
```
