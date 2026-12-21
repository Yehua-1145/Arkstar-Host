# Arkstar Host 生态位调研

> 调研时间：2026-12-04（UTC+8）
> 方法：GitHub API / 仓库 README / 搜索引擎；星数与最近提交均为 **2026-12-04 当天快照**
> 口径说明：`pushed_at` 表示最近一次 push，不代表最近发版；取整星数（如"约 4k"）来自 shields 徽章，已标注
> 结论边界：2026 年 11 月是 QQ 机器人生态的分水岭，本文结论只对"当前这一版 + 当前生态"负责

---

## 1. 结论先行

### 1.1 生态位一句话

> **Arkstar Host 是"安卓旧手机上的机器人宿主"：不是机器人框架，也不是协议端，而是让 AstrBot / NoneBot2 / Koishi / Trss-Yunzai 这类框架，在一台 2~3 GB、无 root 的旧安卓机上装完即用、稳定跑起来的"安卓运行时 + 统一控制台"。**

用生态语言说：我们处在 **宿主/运行环境层（L4）**，向下依赖协议端与框架，向上承接"闲置手机 + 普通 QQ 号 + 零月费"这批用户。这个层在本轮检索范围内，**没有第二个项目明确做"多框架可插拔"**——这是目前唯一的结构性差异。

### 1.2 三个差异化点

| # | 差异点 | 现状证据 | 为什么守得住（或守不住） |
|---|---|---|---|
| 1 | **多框架可插拔宿主**（框架包 = tar.gz + manifest，AstrBot / NoneBot2 / Koishi / Trss-Yunzai 同一套装载） | 最强同层对手 [astrbot-for-android](https://github.com/JunWan666/astrbot-for-android)（453★）只服务 AstrBot 单框架；Termux 方案每个框架都要自己配一遍 | 结构性差异，但要靠"至少 2 个框架跑通"证明；只接 AstrBot 时差异不成立 |
| 2 | **一个 APK、装完即用、首装可离线**（内置 PRoot Ubuntu + Python 运行时 + 默认机器人，弱网/小存储一次装完） | 本仓库 README 与 `docs/positioning-and-roadmap.md`；其他方案要么要 Shizuku、要么要用户自己折腾 Termux | 离线 rootfs 是真门槛（体积/包管理/老机型），但对手可以追 |
| 3 | **统一控制台 + 跨框架设备能力 API**（扫码/自动换码/掉线通知/截图/发消息/设备状态，框架 HTTP 直接调用） | 本仓库 README「内置能力（框架可共享）」一节；社区工具如 [napcat-guardian](https://github.com/wjy2468/napcat-guardian) 只解决守护、不解决控制台 | 控制台本身可被抄；"框架无关的能力层"才是差异，需要文档化 + 白名单授权 |

**必须诚实的修正**：早期调研说"免 root"是我们的差异，但 [astrbot-for-android 1.5.1](https://github.com/JunWan666/astrbot-for-android) 已明确"无需手机 Root"（Shizuku 仅作可选增强，用于子进程上限/权限）。所以"免 root"已不是独占；我们真正独占的组合是 **免 root + 免 Shizuku + Android 7 + 离线首装 + 多框架**。

### 1.3 三个最大风险

| # | 风险 | 事实（含日期与来源） | 对我们的含义 |
|---|---|---|---|
| 1 | **协议端塌方**（生存级） | NapCat 仓库 2026-11-12 清空为单 README，提交信息只有 `Ending`（[NapCatQQ](https://github.com/NapNeko/NapCatQQ)）；SnowLuma 2026-11-09 收到腾讯律师函后转私有（[dsh-napcat-bridge 说明](https://www.npmjs.com/package/dsh-napcat-bridge)、[社区存档说明](https://github.com/dubeshik/NapCat-docker-new-method)）；无头 NTQQ 被服务端反复"登录已失效"踢号（[New-QQbot 背景](https://github.com/WuZihang-bit/New-QQbot-After-NapCat-Revived)） | 我们内置的 Linux QQ + NapCat 链路随时失效；"协议端可插拔"从设计加分项变成**必须落地的保命项** |
| 2 | **同层竞品 + 框架自己上移** | astrbot-for-android（453★，2026-12-04 仍在更新，已转向 QQ 官方 Bot / 微信 ClawBot 官方通道）；AstrBot 官方 desktop 版 1,123★（[AstrBot-desktop](https://github.com/AstrBotDevs/AstrBot-desktop)）；Koishi 有官方 Android APK（早期，社区反馈长期未更新，[官方文档](https://koishi.chat/zh-CN/manual/starter/android.html)、[论坛](https://forum.koishi.xyz/t/topic/10896/1)） | 单框架场景会被"框架自带 Android 化"吃掉；我们只能守"多框架 + 低端机" |
| 3 | **政策 / 厂商限制** | 腾讯持续打击第三方协议端（律师函、清库、踢号）；QQ 官方 Bot 自 2025-04 起主动消息被大幅收紧（社区实测基本只能被动回复；官方文档要求带 event_id 且在单聊 60 分钟/群聊 5 分钟内，[官方消息收发文档](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html)）；Android 12+ phantom process 上限 32（[Android-Docs 说明](https://raw.githubusercontent.com/agnostic-apollo/Android-Docs/master/en/docs/apps/processes/phantom-cached-and-empty-processes.md)） | 合规通道能做但不能替代普通 QQ 号体验；普通号通道随时可能被收紧；后台保活有物理上限 |

补充一条**冷启动风险**：本项目仓库 [Yehua-1145/Arkstar-Host](https://github.com/Yehua-1145/Arkstar-Host) 目前 6★，同层最强竞品 453★，说明"手机跑机器人宿主"这个需求真实但小众；没有外部流量时，技术再好也会被埋。

---

## 2. 生态地图

### 2.1 分层总览

```
┌─ L6 场景/用户 ────────────────────────────────────────────────┐
│  QQ 群陪伴/管理 · AI 助手 · 自动化操作 · 个人站长/学生/小团队      │
├─ L5 云托管与面板 ─────────────────────────────────────────────┤
│  宝塔面板 Docker 应用商店 · 1Panel · Docker Compose · Sealos · cpolar │
├─ L4 宿主 / 运行环境（★我们在这里）───────────────────────────┤
│  Termux+proot-distro · Podroid(Alpine VM) · Termux-containers ·    │
│  astrbot-for-android · phone-ai-body · Arkstar Host · OpenClaw Android │
├─ L3 框架 ────────────────────────────────────────────────────┤
│  AstrBot(47.9k) · LangBot(19.4k) · NoneBot2(7.8k) · MaiBot(7.2k)   │
│  Koishi(6.4k) · LLBot(3.9k) · Trss-Yunzai(634) · ZeroBot(393)       │
├─ L2 协议端 ──────────────────────────────────────────────────┤
│  QQ 官方 Bot API · OneBot 11（NapCat† / Lagrange v1† / go-cqhttp† /  │
│  LLBot / QSICK / 各类复活项目）· Milky（Lagrange.Core v2 / Lagrange.Milky）│
├─ L1 技能与插件 ──────────────────────────────────────────────┤
│  MCP(92.5k) · Agent Skills(204k) · Dify(162k) · Coze Studio(21.8k)  │
│  AstrBot 1000+ 插件 · Koishi/NoneBot 插件商店 · Extism(5.8k)        │
├─ L0 端侧 AI / Agent ─────────────────────────────────────────┤
│  llama.cpp(137k) · MNN(16.7k) · PocketPal(10k) · Mika(10.7k)        │
│  Mobile-Agent(9.4k) · Open-AutoGLM(26.7k) · OpenClaw(395k)           │
└──────────────────────────────────────────────────────────────┘
† = 已停止维护 / 仓库清空 / 被律师函
```

### 2.2 我们在图里的位置

- **上游依赖**：L2 协议端（当前 NapCat，风险最高）、L3 框架（我们托管，不修改）、L0 端侧模型（未来可选的"本地大脑"）。
- **下游交付**：L6 用户拿到的是"一台会回消息的手机"，不是"一个框架"。
- **同层竞争**：L4 的通用容器 App（Podroid、Termux）与单框架 App（astrbot-for-android）。
- **最容易被误认成竞品、其实是替代路径**：L5 云托管（用户不买手机、直接买 VPS）与 L0 OpenClaw/手机 Agent（用户不要 QQ，只要"手机替我干活"）。
- **战略上最该盯的不是同层，而是 L1**：技能标准已经被 MCP + Agent Skills 统一，如果我们自造"Arkstar Skill DSL"，等于在别人的标准之外另开一条没人走的路（详见第 5、8 节）。

---

## 3. 逐项目卡片

> 星数/更新时间：2026-12-04 快照。卡片顺序按层排列，**"与我们的关系"里，上游=我们依赖它，下游=它可能用我们，竞争=抢同一批用户，互补=能一起用**。

### 3.1 同类宿主（L4，最直接）

**astrbot-for-android（453★，Kotlin / MIT，2026-12-04 push）**
- 定位：AstrBot 的 Android 运行管理器——一个 APK 内置 PRoot Ubuntu + AstrBot，支持环境初始化/启停/日志/备份/SSH/cpolar。
- 形态：单 APK（Android 8.0+ / arm64），无需 Root，Shizuku 可选（用于权限与子进程上限），内置 WebUI。
- 目标用户：想在手机上跑 AstrBot、接入 QQ 官方机器人或微信官方 ClawBot 的人。
- 与我们的关系：**最直接竞争**。它已放弃内置 NapCat/SnowLuma（1.5.0 起），转向官方通道——这是它比我们"少一个雷"的地方，也是它只能单框架的代价。

**phone-ai-body（linxin-520，0★，JavaScript / MIT，2026-11-23 push）**
- 定位："让手机成为 AI 的身体"：Linux QQ + NapCat + DSH（DeepSeek Harness App）读屏/点击/跑命令，通过 QQ 远程指挥手机。
- 形态：proot Ubuntu + bridge.mjs + DSH App；README 明确"Shizuku 给 shell 权限就够"。
- 目标用户：想远程操作手机、要"AI 有手"的个人玩家。
- 与我们的关系：**邻接/互补**，不是竞争——它把"大脑"放在 DSH，把"身体"放在手机；我们是宿主，理论上可以是它的运行底座。0★ 说明这类实验很多但都还很早期。

**Podroid（约 4k★，Kotlin，2026 年内活跃；shields 取整）**
- 定位：免 root 的安卓容器 App——内置 Alpine 虚拟机（真内核，非 proot），跑 Docker/Podman/LXC 和完整 Linux 桌面（[ExTV/Podroid](https://github.com/ExTV/Podroid)）。
- 形态：单 APK（Android 8+ / arm64）；有发布版与文档站。
- 目标用户：想在手机上跑容器/自建服务的折腾型用户，常配 1Panel、cpolar 做远程管理。
- 与我们的关系：**竞争（间接）**。技术路线比我们"更通用、更强"，但完全没有机器人场景：没有扫码、没有框架包、没有 QQ 链路。用户如果只是想跑 Docker，会选它。

**termux-containers（66★）**
- 定位：在 Termux 里用容器（无需 root）的工具（[BHznJNs/termux-containers](https://github.com/BHznJNs/termux-containers)）。
- 形态：Termux 之上的脚本/工具链。
- 与我们的关系：**同层替代**，面向极客；用户要自己解决保活、扫码、框架安装——正是我们想省掉的部分。

**Termux（66,300★）+ proot-distro（3,688★）**
- 定位：安卓上的终端模拟器与 proot 容器管理器，是整个"手机跑 Linux"路线的底座。
- 活跃度：Termux 2026-11-05 push，proot-distro 2026-12-01 push，均活跃。
- 与我们的关系：**上游技术 + 用户教育来源**。大量教程（如 Termux + proot-distro + NapCat）证明了路线可行，也把"要折腾"变成了用户预期——我们的卖点就是"不用折腾"。

**OpenClaw Android / ApkClaw / openclaw-termux（生态 395,639★ 的 OpenClaw 主仓库）**
- 定位：个人 AI Agent 的 Android 化——OpenClaw 官方提供 Google Play 与 sideload APK（[openclaw/openclaw](https://github.com/openclaw/openclaw)），社区有 [apkclaw](https://github.com/hudawei996/ApkClaw)、[openclaw-termux](https://github.com/mithun50/openclaw-termux) 等一键方案。
- 形态：官方 APK / Termux Flutter 壳 / 无障碍自动化 App。
- 目标用户：想把旧手机变成 24 小时 AI 助手、用 Telegram/Discord 等通道的人。
- 与我们的关系：**叙事竞争 + 潜在上游**。它抢的是"旧手机当 AI 主机"的心智（395k★ 对 6★），但通道不是 QQ、也不托管第三方框架；长期看它也可能成为我们的"框架/技能"来源。

**长尾（各 0~2★）**：[DeepShawn/QQBot](https://github.com/DeepShawn/QQBot)（2026-11-08 建，Linux QQ + NapCat + Python + MIUIX App）、[ENDDREAM-ZM/qqbot-termux](https://github.com/ENDDREAM-ZM/qqbot-termux)（Termux 一键 MaiBot + NapCat）。
- 与我们的关系：**同期竞争者/信号**——两个月内出现多个同类尝试，说明需求在，但都没形成产品；也说明这个坑很深（NapCat 一死，这些项目立刻失去底座）。

### 3.2 框架层（L3，我们的"货"）

**AstrBot（47,945★，Python / AGPL-3.0，2026-12-04 push，1,344 open issues）**
- 定位：一站式 Agent 聊天机器人平台，多 IM 平台 + LLM + 1000+ 插件一键安装 + WebUI + Agent 沙箱 + MCP。
- 形态：Python 框架 + 内置 WebUI，Docker/宝塔/源码部署，另有官方 desktop 版（1,123★）。
- 目标用户：从个人陪伴 bot 到小团队客服/知识库；中文社区最大。
- 与我们的关系：**上游（第一个要接的框架）+ 潜在竞争**。它越"开箱即用"，用户越不需要宿主；但它自己不解决 Android 低端机/保活/扫码，这正是我们存在的理由。

**LangBot（19,365★，Python / Apache-2.0，2026-12-04 push）**
- 定位：生产级多平台智能机器人开发平台（Agent、知识库、插件、Discord/Slack/LINE/Telegram/企微/QQ 等）。
- 形态：服务端部署（Docker 等）。
- 目标用户：偏企业/团队的多平台客服与 Agent。
- 与我们的关系：**上游候选**（Apache-2.0 对分发友好），但目标用户不是"旧手机玩家"，短期优先级低。

**NoneBot2（7,792★，Python / MIT，2026-12-03 push）**
- 定位：Python 异步聊天机器人框架，开发者向，适配器 + 插件商店（社区统计 500+ 插件）。
- 形态：纯 Python 库 + CLI，无自带 WebUI；官方系统要求 Windows/macOS/Linux，**没有 Android 版**。
- 目标用户：会写 Python 的开发者/学生。
- 与我们的关系：**上游**。我们已真机验证；它是"多框架宿主"故事里最有说服力的第二块招牌（跨平台、MIT、生态大）。

**MaiBot（7,183★，Python / GPL-3.0，2026-12-01 push）**
- 定位：拟人化 LLM Agent（"数字生命"路线），强调活人感与关系。
- 形态：Python 服务，通常配 NapCat 接入 QQ。
- 目标用户：要"像人"的陪伴型 QQ bot 用户。
- 与我们的关系：**下游候选**（GPL-3.0，打包分发需合规），可作为"拟人 bot"场景的框架包；也是 NapCat 死亡后的重灾区项目。

**Koishi（6,370★，TypeScript / MIT，2026-10-08 push）**
- 定位：跨平台聊天机器人框架，Cordis 依赖注入 + 插件市场 + 内置控制台；官方有 Android APK（早期、长期未更新）。
- 形态：Node.js 框架 + Web 控制台；官方 APK 说明"早期开发中"。
- 目标用户：JS/TS 开发者，插件市场是它最强的资产。
- 与我们的关系：**上游 + 潜在竞争**。官方 APK 与我们重叠，但它不解决协议端/保活/低端机；若它恢复更新，单框架场景会被它直接吃掉。

**LLBot（LuckyLilliaBot，3,964★，TypeScript / GPL-2.0，2026-12-02 push）**
- 定位：原 LLOneBot 团队维护的 NTQQ 机器人框架，支持 OneBot 11 / Satori / Milky，可 Win/macOS/Linux/Docker 部署（[luckylillia.com](https://luckylillia.com)）。
- 形态：Node.js 框架 + WebUI；`LLOneBot/LLOneBot` 已重定向到本项目。
- 目标用户：从 LLOneBot/NapCat 迁移出来的用户。
- 与我们的关系：**上游（协议端/框架二合一）**，是 NapCat 死亡后最现实的替换路径之一。

**Trss-Yunzai（634★，JavaScript / GPL-3.0，2026-11-01 push）**
- 定位：云崽（Yunzai）生态的维护分支，支持多账号与多协议端（OneBot、QQ 官方、微信、KOOK、Telegram、Discord 等）。
- 形态：Node.js，插件生态以"云崽插件仓库"形式散落。
- 目标用户：QQ 群管理/娱乐插件玩家（云崽生态）。
- 与我们的关系：**上游（已列入接入计划）**；注意原版 `Le-niao/Yunzai-Bot` 主仓库已不可访问（shields 返回 invalid，未确认原因），生态正在向维护分支收拢。

**ZeroBot（393★，Go / MIT，2026-04-07 push）**
- 定位：基于 OneBot 的 Go 机器人框架；配套插件项目 [ZeroBot-Plugin](https://github.com/FloatTech/ZeroBot-Plugin) 2,648★。
- 形态：Go 库，部署成一个二进制。
- 目标用户：Go 开发者、追求低资源占用的用户。
- 与我们的关系：**上游候选**（二进制小、适合低端机），但生态规模与活跃度都偏弱，优先级低。

### 3.3 协议端（L2，最危险的一层）

**NapCat（12,955★ → 2026-11-12 清库）**
- 定位：把 OneBot 协议注入官方 NTQQ 客户端的协议端，是过去两年 QQ 机器人事实标准。
- 现状：仓库只剩一个 README，内容为 `Ending`（[NapCatQQ](https://github.com/NapNeko/NapCatQQ)）；社区存档与镜像仍在（如 [社区存档](https://github.com/kongdaokeji/NapCatQQ)）。
- 与我们的关系：**当前内置依赖 = 最大单点风险**。必须完成"可换协议端"。

**SnowLuma / SnowCat（SnowLuma 404；SnowCat 353★，已 archived）**
- 定位：NapCat 的衍生/融合客户端（SnowCat = NapCat + SnowLuma，社区接力维护）。
- 现状：SnowLuma 2026-11-09 收腾讯律师函转私有；SnowCat 2026-11-11 建仓、2026-11-14 后归档（[SnowCatQQ](https://github.com/DandanLLab/SnowCatQQ)）。
- 与我们的关系：**前车之鉴**——社区接力也顶不住法务，协议端不能作为长期资产。

**Lagrange.Core（3,092★，C#，2026-11-17 push）**
- 定位：纯 C# 的 NTQQ 协议实现；当前 master 是 V2，**V1（含 OneBot 11 的 Lagrange.OneBot）已于 2025-10-10 归档停维**，V2 不再支持 OneBot 11（[Lagrange.Core](https://github.com/LagrangeDev/Lagrange.Core)、[Lagrange 文档](https://lagrangedev.github.io/Lagrange.Doc/v2/)）。
- 形态：.NET 库 + `Lagrange.Milky`（Milky 协议的 WebSocket 服务）；另有 NativeAPI 供其他语言调用。
- 与我们的关系：**上游（替代协议端）**。它不注入官方客户端，设备指纹/keystore 可持久化，理论上是"不依赖 QQ 客户端版本"的更稳路线；但走的是 **Milky**，不是 OneBot 11。

**Milky（协议标准，[milky.ntqqrev.org](https://milky.ntqqrev.org)）**
- 定位：基于 HTTP/WebSocket 的"新时代 QQ 机器人应用接口标准"，明确是对 OneBot 11 设计理念的反思与改进，由 Lagrange 生态主推。
- 与我们的关系：**上游标准**。如果 OneBot 11 生态继续塌，Milky 是最可能的接替者；我们的协议抽象层应把 Milky 作为一等公民，而不是只做 OneBot 11 兼容。

**go-cqhttp（10,586★，Go / AGPL-3.0，最后提交 2024-05-09）**
- 定位：Mirai 时代的 OneBot 11 Go 实现；README 明写"已无力继续维护，建议迁移至无头 NTQQ 项目"（[go-cqhttp](https://github.com/Mrs4s/go-cqhttp)）。
- 与我们的关系：**已淘汰**，只作为历史兼容参考。

**QSICK / New-QQbot / icqq-onebot（各 4~15★，2026-11~12 新建）/ napcat-guardian 等守护工具**
- 定位：NapCat 倒下后的各种"复活/守护"尝试——Windows NTQQ 桥接（[QSICK](https://github.com/ZY-Zone/QSICK--QQ_NT-Bridge)）、纯 JS 无头桥接（[New-QQbot](https://github.com/WuZihang-bit/New-QQbot-After-NapCat-Revived)）、Rust OneBot 11（[icqq-onebot](https://github.com/icqqjs/icqq-onebot)）、保活守护（[napcat-guardian](https://github.com/wjy2468/napcat-guardian)，活跃度未量化）。
- 与我们的关系：**信号 + 潜在上游**。说明"协议端真空"是真实市场缺口，但也说明这个位置极不稳定，不能重仓。

**QQ 官方 Bot API（[bot.q.qq.com](https://bot.q.qq.com/wiki/)）**
- 定位：腾讯官方机器人通道；个人主体可建 5 个机器人，群聊需被动回复（自 2025-04 起主动消息受限）。
- 与我们的关系：**合规替代通道**。体验不如"普通 QQ 号"（不能主动聊天、需 @/触发、要认证），但它是政策上唯一稳的路；astrbot-for-android 已经把它做成首屏入口。

### 3.4 端侧 AI / Agent（L0，上游能力与叙事竞争者）

**Mika（10,762★，Apache-2.0，2026-12-04 push）**
- 定位：Android 端侧 AI Agent，用无障碍操作 App 与网页（[wangzan101/Mika](https://github.com/wangzan101/Mika)）。
- 与我们的关系：**互补 + 叙事竞争**。它证明"手机可以被 AI 驱动"，但它不做 QQ 协议、不做框架托管；我们的"设备能力 API"与它的能力天然互补（我们甚至可以借它的无障碍实现）。

**Mobile-Agent（9,428★，MIT，2026-11-03 push）** / **Open-AutoGLM（26,721★，Apache-2.0，2026-03-06 push，已约 9 个月未更新）**
- 定位：GUI Agent 家族——让模型看屏幕、点按钮、完成手机任务（[MobileAgent](https://github.com/X-PLUG/MobileAgent)、[Open-AutoGLM](https://github.com/zai-org/Open-AutoGLM)）。
- 与我们的关系：**上游能力**（未来"手机操作"技能可调用），**不是竞品**——它们的用户要"AI 替我操作手机"，我们的用户要"手机替我回 QQ"。

**llama.cpp（137,251★，MIT，2026-12-04 push）/ MNN（16,708★，Apache-2.0，2026-12-03 push）/ PocketPal（10,025★，MIT，2026-12-02 push）**
- 定位：端侧推理引擎（llama.cpp / MNN）与"手机本地跑 LLM"的 App（PocketPal）。
- 与我们的关系：**上游**。我们的"全在本机"里，最后一块是"模型也在本机"；短期不现实（低端机算力/内存不够），但可作为高端机型的可选能力，也是隐私叙事的一部分。

**PocketClaw（pocketclaw.dev，已停更，详见 [docs/research-pocketclaw.md](research-pocketclaw.md)）**
- 定位：用 20 美元旧手机（1 GB RAM）跑 OpenClaw 网关，靠内核漏洞提权，靠 Termux 保活。
- 与我们的关系：**路线验证 + 反面教材**。它证明了"旧手机当常驻主机"成立，也证明了"靠漏洞提权/靠单点上游"必然翻车。

### 3.5 技能与插件标准（L1，决定我们"技能层"该怎么做）

**MCP（[modelcontextprotocol.io](https://modelcontextprotocol.io/)；[servers](https://github.com/modelcontextprotocol/servers) 92,529★，[spec](https://github.com/modelcontextprotocol/modelcontextprotocol) 9,838★，2026-12-03/04 push）**
- 定位：AI 调用外部工具/数据的标准（tool 描述 + 调用协议）。
- 与我们的关系：**上游标准**。我们的设备能力 API（抓图/发消息/截图/设备状态）应直接以 MCP tool 形式暴露，而不是自定义 HTTP 私有协议。

**Agent Skills（[anthropics/skills](https://github.com/anthropics/skills) 204,276★，2026-12-03 push）**
- 定位：Anthropic 2025-12 公开、2026 年交给 AAIF 基金会治理的开放技能标准；一个 Skill = 一个带 `SKILL.md` 的文件夹；据报道已被 70+ Agent 平台集成、累计 100 万份 Skills、约 2.8 亿次安装（[TechRepublic 报道](https://www.techrepublic.com/article/news-anthropic-agent-skills-foundation-handover/)）。
- 与我们的关系：**必须对齐的上游标准**。`docs/research-plugin-standard.md` 提出的"Arkstar Skill DSL"已落后于生态——正确姿势是"宿主实现 SKILL.md 加载 + MCP 导出 + 每框架瘦适配器"，而不是新造一套 YAML DSL。

**Dify（162,416★，2026-12-04 push）/ Coze Studio（21,838★，Apache-2.0，2026-07-29 push）**
- 定位：可视化 Agent/工作流平台与插件体系。
- 与我们的关系：**上游能力源**（可作为"外部大脑"被框架调用），不是同层竞品；它们没有"手机常驻 + QQ"场景。

**Extism（5,858★，BSD-3-Clause，2026-10-09 push）/ 小明（xiaoming，约 3★，已停更）**
- 定位：WASM 通用插件 ABI（Extism）；插件接口标准（小明，见 [docs/research-plugin-standard.md](research-plugin-standard.md)）。
- 与我们的关系：**参考设计**，不建议整体引入（体积 + 生态不配合 + 项目停更）。

### 3.6 云托管与面板（L5，争夺同一笔预算）

**宝塔面板（bt.cn，非 GitHub 项目）**
- 定位：国内最普及的服务器面板；AstrBot 已上架其 Docker 应用商店，**一键安装**（[AstrBot 官方部署文档](https://docs.astrbot.app/deploy/astrbot/btpanel.html)，另有大量社区教程）。
- 与我们的关系：**最强间接竞品**。对"想稳定跑 bot、愿意花 30~60 元/月"的用户，宝塔 + Docker 是默认答案，且体验比我们成熟。

**1Panel（37,592★，Go / GPL-3.0，2026-12-04 push）**
- 定位：现代化 Linux 服务器面板，常被用来部署 AstrBot/NapCat 容器。
- 与我们的关系：**间接竞品 + 可借鉴控制台**；Podroid 用户常用"Podroid + 1Panel"组合，等于"手机里的云服务器"，是我们最像的替代品。

**Docker / Sealos / cpolar 等**
- 定位：容器化部署与内网穿透；有文章做过"本地电脑 / 闲置手机 / 云服务器"四种挂机方案横评（[Sealos 云端部署指南](https://sealos.cn/use-cases/deepseek-harness)），手机方案的核心卖点是"电费 15~30 元/月、硬件零成本"。
- 与我们的关系：**环境与叙事**。云托管卖"稳定"，我们卖"零月费 + 数据全在本机 + 自带电池的 UPS"；两者不是替代关系，而是不同预算用户的分流。

---

## 4. 谁在和我们抢同一批用户

### 4.1 用户画像

同一批用户 = **有一台闲置安卓机（2~3 GB，可能 Android 7/8）+ 想 7×24 跑一个"像真人"的 QQ 机器人 + 不想花月费、也不想天天折腾**。

### 4.2 竞争分层

| 层级 | 对手 | 用户为什么会选它 | 我们的胜负手 |
|---|---|---|---|
| **直接** | [astrbot-for-android](https://github.com/JunWan666/astrbot-for-android)（453★） | 同样一个 APK、更成熟的原生 UI、已转向官方 QQ/微信通道、社区更大 | 我们是多框架；它只能 AstrBot。用户"只想跑 AstrBot"时我们赢不了，要把故事讲成"以后想换框架不用换 App" |
| **直接** | Termux 一键脚本/教程（qqbot-termux、phone-ai-body 等长尾） | 免费、教程多、极客可控 | "装完即用"与"不折腾"；但极客用户会嫌我们黑盒 |
| **间接** | Podroid + 1Panel（约 4k★ + 37.6k★） | 通用、能力更强、生态成熟 | 它没有机器人场景（扫码/框架包/掉线自愈）；但一旦有人写一篇"Podroid 跑 AstrBot"教程，我们就被绕开 |
| **间接** | 宝塔/云服务器（30~60 元/月） | 稳定、公网可达、有人工客服式教程 | 零月费 + 数据本机 + 断电有电池；但稳定性我们确实不如 |
| **间接** | AstrBot desktop（1,123★）/ Koishi Android APK | 官方出品、单框架足够 | 多框架 + 低端机；单框架用户会直接选官方 |
| **潜在替代** | OpenClaw Android / ApkClaw（395k★ 生态） | "旧手机当 AI 主机"心智已被占，功能更酷 | 我们解决"QQ 群里的机器人"，它解决"个人 AI 助手"；但两者会被用户混为一谈 |
| **潜在** | AstrBot 官方出 Android 版 / LangBot 移动端 | 官方支持、更新有保障 | 我们的唯一壁垒是"多框架 + 低端机 + 离线"；必须在它们之前把"框架包生态"做出来 |

### 4.3 结论

- **单框架市场我们打不过 astrbot-for-android**（它先发、更成熟、已避雷）。
- **多框架市场目前是我们的**，但窗口期取决于"框架自己 Android 化"的速度。
- 我们真正的护城河不是"免 root"（已不独占），而是 **"框架包"这个分发位**：如果 AstrBot/NoneBot2/Koishi 的官方文档里出现"在 Arkstar Host 上安装"的指引，生态位才算坐实。

---

## 5. 空缺在哪（哪些需求没人做好）

| 空缺 | 现状 | 机会判断 |
|---|---|---|
| **低端机（Android 7/8、2~3 GB、小存储）** | astrbot-for-android 要求 Android 8.0+；Termux 方案默认用户能折腾；Podroid 要 Android 8+ | ✅ 真实空缺，我们已有 Android 7 支持与离线 rootfs；需把"2 GB 能跑、首装 6 分钟、24h 不掉"做成可验证指标 |
| **无 root / 无 Shizuku 的稳定托管** | phone-ai-body 明确要 Shizuku；astrbot-for-android Shizuku 可选但能力更强 | ✅ 空缺 + 物理上限（冻结、phantom 32）并存；产品里要把"会短暂离线但能自愈"写清楚 |
| **多框架 + 统一控制台** | 无同层项目；框架自带 Android 化都是单框架 | ✅ 我们唯一的结构性差异，必须用"2 个以上框架真机跑通"证明 |
| **协议端可插拔** | NapCat 死后全是"绑死一个协议端"的项目；只有我们的 `docs/proto-backends.md` 做了抽象 | ✅ 刚需，且是保命项；但要做成"用户可见的切换开关 + 官方验证组合" |
| **手机上的机器人运维** | 社区有 napcat-guardian/心跳守护等零散工具，无一体化 | ✅ 我们的控制台（扫码/换码/邮件/备份/恢复）正是这块；可吸收守护类项目做法 |
| **跨框架技能/能力层** | 无人做成；小明已停更；插件生态各自为政 | ⚠️ 看似空缺，但**不要自造标准**：Agent Skills（204k★、70+ 平台）+ MCP 已成事实标准，正确做法是"宿主实现标准 + 做适配器" |
| **"框架包"分发市场** | 无（框架分发自建 WebUI/插件商店） | ✅ 长期最大机会：框架 × 机型的兼容性矩阵、一键安装、回滚，只有宿主能提供 |

---

## 6. 我们的位置与话术

### 6.1 对用户（一句话版本）

> 把闲置手机变成 7×24 的机器人主机：**一个 APK，不用 root、不用电脑、不用交月费**；扫码就能用，想换框架不用换 App。

三句展开：
1. 装完就能扫码上线，自带一个能用的 QQ 机器人（不需要先学 AstrBot/NoneBot）。
2. 想升级玩法，可以在同一个控制台里装 AstrBot / NoneBot2 / Koishi / 云崽，互不干扰。
3. 数据都在你手机里；协议只监听本机，端口不暴露到局域网。

诚实边界（必须保留，否则差评）：
- 首次部署不是"一键"：QQ 客户端要用户自备（版权原因）。
- 无 root/无 Shizuku 时，系统冻结 App 会造成短暂离线（能自愈）。
- **QQ 协议端全行业都在被收紧**（NapCat 已停止、SnowLuma 收律师函）；我们会持续接可替换的协议端，但不能承诺"永不掉线"。

### 6.2 对开发者 / 框架作者

> 写一个 `manifest.json`，你的框架就能跑在几百万台闲置安卓机上；proot、保活、扫码、权限、日志、备份、机型适配我们全包。

要给的证据（比话术更重要）：
- 框架包规范 + 一键打包脚本 + 两个官方验证样例（AstrBot、NoneBot2）。
- **真实机型测试矩阵**（Mi 6 3 GB、Android 7 老机等）× 24h/72h 稳定性报告。
- 设备能力 API（抓图/发消息/截图/设备状态/图库轮换）的 MCP 形式文档 + 权限白名单。

### 6.3 对上游框架（AstrBot / NoneBot / Koishi / Yunzai）

> 我们不是替代你，是你的 **Android 分发渠道**：你的 WebUI、插件、配置原样保留，我们只做宿主；不改你的代码，不抢你的插件生态。

可以主动给的东西：Android 运行环境适配补丁/文档 PR、低端机性能数据、框架包维护、issue 分流（把"手机部署"类问题从她们仓库接走）。

### 6.4 不要说的话

- ❌ "开源"（仓库 README 声明非商业许可；且目前 LICENSE 文件是 MIT 模板、版权人还是占位符——口径冲突，先修正再说）。
- ❌ "插件互通"（`docs/research-plugin-standard.md` 已论证不可行）。
- ❌ "免 root 永不掉线" / "替代云服务器"（过度承诺，且政策风险不由我们控制）。
- ❌ "我们是最好的机器人框架"（我们不是框架）。

---

## 7. 风险与依赖

| # | 风险 | 证据 | 影响 | 缓解 |
|---|---|---|---|---|
| 1 | **NapCat 死亡 / 协议端断供** | 2026-11-12 清库 `Ending`；SnowLuma 律师函；无头 NTQQ 被踢号 | 内置机器人失效、用户流失 | 协议抽象落地（napcat/LLBot/Milky/官方 Bot API/remote）；内置 bot 默认用"当前最稳组合"；vendor 快照 + 校验 |
| 2 | **OneBot 11 生态整体退潮** | Lagrange.OneBot V1 归档（2025-10-10）、V2 不支持 OneBot 11；go-cqhttp 2024 年停更；NapCat 清库 | 我们与大量框架的对接基础被削弱 | 以 **Milky** 为一等协议；OneBot 11 只做兼容层；协议层版本化 + 可回滚 |
| 3 | **平台政策 / AUP** | 腾讯律师函与清库；QQ 官方 Bot 主动消息受限（2025-04 起）、个人主体限 5 个、群聊需被动回复 | 账号封禁、通道收缩、合规成本 | 默认真实号走"自担风险"提示；官方 Bot 通道作为合规选项；坚决不碰微信个人号；所有服务只绑 127.0.0.1 |
| 4 | **Android 厂商限制** | Android 12+ phantom process 上限 32；Doze/冻结/电池优化；root/Shizuku 用户占比低 | 掉线、体验天花板 | 已做唤醒锁/白名单/子进程自检；把"无特权会短暂离线"写进预期；有 root/Shizuku 时自动增强 |
| 5 | **上游框架许可证** | AstrBot AGPL-3.0、MaiBot/Trss-Yunzai/LLBot GPL-3.0、LangBot Apache-2.0、NoneBot2/Koishi MIT | 打包分发 = 分发 GPL 代码，需附源码/许可声明；AGPL 还有网络服务条款 | 框架包内置 LICENSE/SOURCE 链接；只分发未修改上游；建立"许可证清单"随包发布 |
| 6 | **本项目自身口径** | README 写"禁止商业使用"，但仓库 LICENSE 是 MIT 模板且版权人仍是 `<你的名字或昵称>`；GitHub 检测为 MIT；6★ | 社区不敢贡献、上游不愿背书、法律状态含糊 | 尽快统一 LICENSE 与 README；若坚持非商业，用明确的自定义许可并写清"源码可见 ≠ 开源" |
| 7 | **冷启动** | 6★ vs 同层 453★；单人维护 | 没人知道、没人用、没人提 PR | 先做"可验证的稳定性报告 + 两框架样例 + 真机矩阵"；主动给上游框架提适配 PR；在小红书/B站/酷安做"旧手机改造"内容（这是该品类主要流量入口） |
| 8 | **被大厂/上游做掉** | AstrBot desktop、Koishi Android APK、OpenClaw Android 官方 APK | 叙事与用户被截流 | 做窄而深：中文 QQ 场景 + 低端机 + 多框架；不与通用 Agent 拼功能 |

---

## 8. 路线建议（6 个月：先做什么、不做什么）

> 原则：**先保命（协议端），再证伪（多框架真机），最后才做技能层**；任何"技能标准"都必须先看 Agent Skills/MCP 的脸色。

### P0（0~4 周）保命 + 合规
- 协议抽象从文档变成产品：`napcat → LLBot → Milky(Lagrange.Milky) → QQ 官方 Bot API → remote` 五选一，控制台可见、可切换、可回滚。
- 内置默认机器人给出"推荐组合"（优先不注入官方客户端的路线），并写清各组合的掉线率。
- 许可证清单 + LICENSE/README 口径修正。
- 24h/72h 真机稳定性报告（至少 2 台低端机）。

### P1（1~2 月）宿主产品化
- AstrBot 框架包正式验收（端口分配/日志分栏/备份恢复/强制恢复/健康检查），"低端机连续 24h 不掉线"写进 release notes。
- `manifest.json` v1 冻结，做一键打包脚本 + 两个样例（AstrBot、NoneBot2）。
- 控制台补齐：WebView 内存显示、rootfs 瘦身选项、Wi-Fi 断线自愈。

### P2（2~4 月）多框架
- NoneBot2（与 AstrBot 共用大半 Python 依赖）、Koishi、Trss-Yunzai 适配器，按社区需求排序。
- 设备能力 API 以 **MCP tool** 形式重写文档；框架包 `tools` 白名单。
- 公开机型测试矩阵；建立"框架作者提 issue"模板。

### P3（4~6 月）技能层（对齐，不自造）
- 宿主实现 **SKILL.md（Agent Skills）** 加载 + **MCP** 导出；每框架 100~200 行瘦适配器。
- 轻量技能市场：签名 + 来源标识 + 能力声明（`requires`），默认拒绝未声明能力。
- 与上游框架谈"官方 Android 运行环境"合作（哪怕只是文档互链）。

### 明确不做
- ❌ 插件代码互通 / "通用编译"（`research-plugin-standard.md` 已论证；Agent Skills 已占标准位）。
- ❌ 自造 Skill DSL（会被 MCP/Agent Skills 吞掉；我们的价值在"宿主运行时"，不在"标准"）。
- ❌ GUI 自动化 Agent（Mika/AutoGLM 的地盘；最多作为可选能力接入）。
- ❌ 默认公网暴露/内网穿透（安全风险 > 便利）。
- ❌ 自研协议端（法务风险最高、投入产出最差）。
- ❌ 商业版承诺（当前许可证不允许；先解决口径再谈）。

---

## 9. 引用清单

**宿主/同类**
- astrbot-for-android：https://github.com/JunWan666/astrbot-for-android
- astrbot-for-android-snowluma 分支：https://github.com/HZP-BT/astrbot-for-android-snowluma
- phone-ai-body：https://github.com/linxin-520/phone-ai-body
- Podroid：https://github.com/ExTV/Podroid
- termux-containers：https://github.com/BHznJNs/termux-containers
- Termux：https://github.com/termux/termux-app ；proot-distro：https://github.com/termux/proot-distro
- Shizuku：https://github.com/RikkaApps/Shizuku
- DeepShawn/QQBot：https://github.com/DeepShawn/QQBot
- ENDDREAM-ZM/qqbot-termux：https://github.com/ENDDREAM-ZM/qqbot-termux
- OpenClaw：https://github.com/openclaw/openclaw ；ApkClaw：https://github.com/hudawei996/ApkClaw ；openclaw-termux：https://github.com/mithun50/openclaw-termux
- Arkstar Host（本项目）：https://github.com/Yehua-1145/Arkstar-Host

**框架**
- AstrBot：https://github.com/AstrBotDevs/AstrBot ；desktop：https://github.com/AstrBotDevs/AstrBot-desktop
- LangBot：https://github.com/langbot-app/LangBot
- NoneBot2：https://github.com/nonebot/nonebot2
- MaiBot：https://github.com/Mai-with-u/MaiBot
- Koishi：https://github.com/koishijs/koishi ；Android 安装：https://koishi.chat/zh-CN/manual/starter/android.html
- LLBot：https://github.com/LuckyLilliaDev/LuckyLilliaBot ；文档：https://luckylillia.com
- Trss-Yunzai：https://github.com/TimeRainStarSky/Yunzai
- ZeroBot：https://github.com/wdvxdr1123/ZeroBot ；ZeroBot-Plugin：https://github.com/FloatTech/ZeroBot-Plugin

**协议端**
- NapCat：https://github.com/NapNeko/NapCatQQ （2026-11-12 清库）
- 社区存档：https://github.com/kongdaokeji/NapCatQQ ；https://github.com/dubeshik/NapCat-docker-new-method
- SnowCat：https://github.com/DandanLLab/SnowCatQQ （已归档）
- Lagrange.Core：https://github.com/LagrangeDev/Lagrange.Core ；文档：https://lagrangedev.github.io/Lagrange.Doc/v2/
- Milky 标准：https://milky.ntqqrev.org
- go-cqhttp：https://github.com/Mrs4s/go-cqhttp
- QSICK：https://github.com/ZY-Zone/QSICK--QQ_NT-Bridge
- New-QQbot：https://github.com/WuZihang-bit/New-QQbot-After-NapCat-Revived
- icqq-onebot：https://github.com/icqqjs/icqq-onebot
- napcat-guardian：https://github.com/wjy2468/napcat-guardian
- QQ 官方 Bot：https://bot.q.qq.com/wiki/ ；消息收发：https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html

**端侧 AI**
- Mika：https://github.com/wangzan101/Mika
- Mobile-Agent：https://github.com/X-PLUG/MobileAgent
- Open-AutoGLM：https://github.com/zai-org/Open-AutoGLM
- llama.cpp：https://github.com/ggml-org/llama.cpp
- MNN：https://github.com/alibaba/MNN
- PocketPal：https://github.com/a-ghorbani/pocketpal-ai
- PocketClaw：https://pocketclaw.dev/app （本文引用自本地调研 `docs/research-pocketclaw.md`）

**技能/插件标准**
- MCP：https://modelcontextprotocol.io/ ；servers：https://github.com/modelcontextprotocol/servers ；spec：https://github.com/modelcontextprotocol/modelcontextprotocol
- Agent Skills：https://github.com/anthropics/skills ；治理报道：https://www.techrepublic.com/article/news-anthropic-agent-skills-foundation-handover/
- Dify：https://github.com/langgenius/dify ；Coze Studio：https://github.com/coze-dev/coze-studio
- Extism：https://github.com/extism/extism
- 小明：https://github.com/codethink-cn/xiaoming

**云托管/面板**
- 宝塔面板：https://www.bt.cn ；AstrBot 宝塔部署：https://docs.astrbot.app/deploy/astrbot/btpanel.html
- 1Panel：https://github.com/1Panel-dev/1Panel
- Sealos 挂机方案横评：https://sealos.cn/use-cases/deepseek-harness

**其它**
- Android phantom process 限制说明：https://raw.githubusercontent.com/agnostic-apollo/Android-Docs/master/en/docs/apps/processes/phantom-cached-and-empty-processes.md
- 本仓库既有调研：`docs/research-plugin-standard.md`、`docs/research-pocketclaw.md`、`docs/proto-backends.md`、`docs/upstream-risk.md`

---

## 附：未确认 / 存疑项

1. **Podroid 星数**：shields 徽章取整为约 4k，GitHub API 当时被限流，未拿到精确值；ApkClaw 的官方仓库与精确星数也未确认（存在多个同名 fork）。
2. **Yunzai 主仓库现状**：`Le-niao/Yunzai-Bot` 的 shields 返回 invalid（推测已删除或转私有），具体原因未确认；本调研只确认维护分支 Trss-Yunzai（634★）可用。
3. **插件规模数字**：AstrBot "1000+ 插件"来自其官方 README/媒体报道；NoneBot "500+ 插件"来自第三方 DeepWiki 统计；Koishi 插件市场未取精确数。三者都未逐个核对官方 registry。
4. **NapCat 停止的直接原因**：官方仓库只留下 `Ending` 一词；"腾讯律师函"目前能确认的是对 SnowLuma（2026-11-09），NapCat 是否同样收到律师函未确认。
5. **成本对比数字**：云服务器 30~60 元/月、手机电费 15~30 元/月来自二手文章（Sealos/社区），未独立核算。
