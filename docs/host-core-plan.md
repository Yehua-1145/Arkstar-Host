# 跨端宿主（Host Core）规划

> 状态：**后续计划（未排期）** —— 2026-12-05 定稿为规划稿；第 7 节 5 项决策待定，未决定前不动实现。
> 基线代码在 `D:\buildtest\desktop_host\`，手机端 `assets/frameworks` 与 APK 源码未动。
> 依据：本机 Docker 实测数据（见第 2 节）与 `源码/docs/host-core.md` 架构说明。

## 1. 目标与边界

**为什么做**：手机端已验证「宿主 + .fwpkg 框架包」可行，但旧手机长期常开受电量/发热/后台杀进程限制；PC/NAS 24h 在线更稳，且模型、磁盘、网络更充裕。目标是把「同一套宿主思路」迁到 PC/NAS，最终 Android/Windows/Linux 三端共用框架包语义。

**这一期要**：
- 一台 Linux/NAS 上跑宿主：控制台可用、可装/启/停框架、框架配置可视化；
- 内置机器人（不装框架也能回 QQ 消息）可选启用；
- 协议端（NapCat）接法明确、可配置，文档能让人按图部署；
- Windows 复用同一份核心（预研到能开工的程度）。

**这一期不要**（明确不做）：
- 不做 QQ 登录协议自研、不内置协议端二进制；
- 不搬 Android 专属能力：无障碍/root/proot 管理、手机图库、截图、adb 控制、扫码登录 UI；
- 不做框架 extras（语音/记忆按需装）、任务调度、备份恢复、热更新；
- 不做多用户/多租户/公网 SaaS 安全加固（仅内网 + token）；
- 不承诺全量框架兼容：本期以 NoneBot2（已验证）+ AstrBot（待验）为样本。

## 2. 现状盘点（已完成 / 已验证）

| 项 | 状态 | 实测证据 |
|---|---|---|
| Linux/Docker 宿主镜像 | ✅ | `arkstar-host:linux-v1` 234MB（镜像层 58.1MB），ubuntu:24.04 + py3.12 + pip/curl/tini |
| 容器启动 / 控制台 | ✅ | compose up → `/healthz` 200 约 0.8s；restart 0.33s；console 200（140,461B，注入桌面桥） |
| 鉴权 | ✅ | 非回环无 token `/api/host`→403；`X-Token`/Cookie 正确→200；登录页可输入 token |
| 框架安装/启动/健康/停止 | ✅ | nonebot2 安装 18.5s（clean 容器）/26.4s（重建容器后），2 步 rc=0；start 2.1s 返回 healthy；框架 6187 `GET /` 200；stop 后端口/进程即清 |
| 框架配置 | ✅ | console.json 嵌套路径、password `__set__`、空密码不改、inherit_model 注入 2 项 |
| 状态自愈 / 优雅退出 | ✅ | 进程死后自愈为 error+日志尾；`docker stop` 0.5s 内先停框架再退出 |
| 内置机器人（mock） | ✅ 本机验证 | `ARKSTAR_BUILTIN_BOT=1 + ARKSTAR_BOT_MOCK=1` + 3001 假 NapCat 桩：私聊与群@各回 1 条（“（内置机器人 mock）收到：…”），`messages=2/replies=2`，`self_id=10000`，断线自动重连 |
| OneBot 主备配置 / 测试连接 | ⚠️ 后端已验证 | `/api/onebot` GET/POST、`/api/onebot/test`（TCP+WS 握手+get_login_info）；`/api/bot` 开关/mock/重启；控制台 UI（注入 `host_extra.js`）未做浏览器实测 |
| AstrBot / Koishi / Yunzai | ❌ 未验证 | 本期未装；AstrBot 依赖重、耗内存，本轮因本机可用内存<2GB 主动推迟 |
| Windows 宿主 | ❌ 未实现 | host_core 已有 shell/进程分支，缺路径映射、启动器、服务化 |
| 部署文档 / 一键脚本 | ❌ 未完成 | README 仍以单容器 compose 为主，无 start.sh/start.ps1、无 Win/NAS 分节 |

**与手机端共享的资产**：`.fwpkg`（astrbot/nonebot2/koishi/yunzai）、`manifest.json`（v1 + shell 字段向后兼容）、`console.json`/`inherit_model`、`console.html`（桌面端注入桥、不改源文件）、`/api/*` 形状；未来：`tools` 白名单技能包。

**已知缺口清单**（严重度：S1 阻塞自用 / S2 影响体验 / S3 可后补）
- S1 协议端未托管：NapCat 需另起，宿主不扫码/不重启/不监控登录态；S1 无开机自启与框架自拉起（NAS 重启后要手点）；S1 无备份/恢复（token、模型 Key、框架数据全靠手工卷）；S1 Windows 未实现。
- S2 AstrBot 等重依赖未验；S2 内置机器人只有文本单链路（无抓图/发图/记忆/工具调用/群管理）；S2 控制台扩展 UI 未浏览器验收（同步 XHR 桥属废弃 API）；S2 无模型兜底/重试与审计日志；S2 Node 框架（koishi/yunzai）未验证。
- S3 `/api/qq` 语义与手机端不同（proot/online 映射）；S3 邮件已实现未实测；S3 无日志轮转 UI；S3 图库/任务/备份等接口为占位。

## 3. 架构方案

```
前端 console.html（与 APK 同一份，不改）
  ├─ 手机：WebView + Java 桥（同步）
  └─ 桌面：浏览器 + host_bridge.js（同步 XHR→/api/bridge）+ host_extra.js（额外 UI）
            │ HTTP + token
平台壳（各端一个入口）
  ├─ Linux/Docker：run_host.py（现有）→ host_core.py
  ├─ Windows：run_win.py / 服务封装 → host_core.py（复用）
  └─ Android：Frameworks.java（现有，行为对齐 host_core）
            │
host_core.py（平台无关）：安装/启动/健康/停止/状态/配置/inherit_model
            │ 平台适配 3 点
shell 解析（sh|pwsh|cmd，默认 sh）/ 进程组与信号 / workdir+data 目录
```

**框架包跨平台约定**（manifest v1 补充，只增不改）：
- `install.steps[].shell`：`sh|pwsh|cmd`，默认 `sh`（旧端忽略→等价 sh）；命令优先写成 shell 无关形式（`python3 -m pip`）。
- 路径：`run.workdir` 为逻辑绝对路径（`/opt/<id>`）。Linux 直接落地；Windows 二期用 WSL2/Docker 或 `path_map`（`/opt/<id>` ↔ `%PROGRAMDATA%\Arkstar\frameworks\<id>\root`），install/run 前做路径替换；禁止包内写手机路径（`/sdcard`、`/data/data/...`）。
- 数据：包内 `data/` 只作为初始数据合并进持久 `data/`；运行时 `workdir/data` 指向持久目录（POSIX symlink / Windows junction）。
- 安全：id 白名单、config.file 禁绝对路径/`..`、workdir 前缀白名单、tar 路径穿越过滤。

**数据与配置目录**：
```
data/                 host.json(token/模型/协议源/内置机器人配置)、host.log
frameworks/<id>/      manifest.json、root/（包内容）、data/（持久）、logs/、.state.json
/opt/<id>             run.workdir（由 root 铺出；pip 依赖装系统侧）
volumes               arkstar_frameworks、arkstar_opt（重建容器不丢）+ ./data 绑定
```

## 4. 协议端方案对比（关键决策）

| 方案 | 部署难度 | 稳定性 | 主要风险 | 对「自己用」适配 |
|---|---|---|---|---|
| A 本机 NapCat（Win/Linux，宿主侧 sidecar 或同机） | 中：一条 compose/镜像 + 扫码 | 高：24h 在线 | NapCat 停更/协议变更；AGPL/MIT 分发注意；内存 +200~400MB | ★★★★ 推荐给 NAS/Linux 常开 |
| B 复用手机 NapCat（adb/Tailscale 转发 3001） | 中高：adb 不稳定，Tailscale 需常开 | 中低：手机睡/杀后台即断 | 手机耗电/发热/掉线；账号需已登录 | ★★ 过渡/临时方案 |
| C 暂不接 QQ（只宿主+框架+控制台） | 低 | 高 | 没有真实消息，价值有限 | ★ 仅开发/演示 |

**建议（不作为最终拍板）**：目标场景「旧手机→PC/NAS 常开」选 **A**；B 作为「先跑起来」的临时接法保留文档；C 只用于开发验证。
**决策项**：① 协议端由宿主托管（compose sidecar）还是用户自备？② 用主号还是小号（封号容忍度）？③ 协议端选 NapCat 还是留 adapter 口子（Lagrange 等）？④ 是否接受扫码登录需人工介入？

## 5. 功能分期（P0→P3）

**P0 基线（已完成，本机实测）**：Linux/Docker 宿主 + 框架生命周期 + 控制台 + NoneBot2 真装启停。
验收：镜像构建、console 200、nonebot2 安装/启动/健康 200、3001 连接、stop/restart 自愈。工时：已投入约 1.5 天。

**P1 内置机器人产品化（1~2 天）**
目标：不装框架也能稳定回 QQ。范围：真实 NapCat 联调；主人 QQ/群白名单/人设/短期上下文；失败降级与限速；mock/真实模型切换；`/api/bot` 状态进控制台。
验收：真实 QQ 私聊、群@ 各回 ≥1 条且 ≤10s；断线重连后可恢复；`docker stop` 先停机器人。
依赖：协议端可达（A 或 B）。

**P2 协议端产品化 + 部署体验（1~2 天）**
目标：改配置/测试/切换能自助。范围：OneBot 主备源配置与测试连接（后端已有，补浏览器实测）；可选 compose profile 托管 NapCat；start.sh/start.ps1（起容器+打印 URL/token）；README 三端部署 + 三种协议接法。
验收：浏览器里改主/备→保存→测试成功；一键脚本新机器 5 分钟内出控制台；文档按图可复现。

**P3 框架扩展 + 跨端预研（2~4 天）**
目标：验证「同一套包多端跑」。范围：AstrBot 实装（重点）、Koishi/Yunzai 能跑则跑/记录卡点；Windows 路径映射 + 启动器最小可用；manifest 平台字段设计评审。
验收：AstrBot 安装/启动/健康 200（清单+耗时记档）；Windows 能跑通控制台+NoneBot2；卡点有明确结论。
依赖：本机内存 ≥2GB 可用、磁盘 ≥5GB；P1/P2 稳定。

## 6. 风险与对策

- **NapCat 停更/协议变更**：协议源做成可替换配置（已支持主/备 URL）；锁定版本镜像并留 tar 备份；不把 NapCat 编进宿主镜像。
- **许可证（AstrBot AGPL-3.0 等）**：框架只作为用户可选 `.fwpkg` 下载/挂载，不修改、不捆绑分发；README 标注许可证与合规提示。
- **Docker 卷/数据丢失**：`data/`（token/Key）、`frameworks`、`opt` 三卷分离；重建容器会丢 `opt` 里的 pip 依赖（实测重装 nonebot2 需 18.5~26.4s），提供 backup/restore 脚本与镜像 tag 回滚。
- **Windows 路径/服务化**：`/opt` 不能直接铺 `C:\opt`；走 WSL2/Docker 或 `path_map`；服务化用计划任务/Windows Service，先预研不承诺。
- **升级迁移**：host.json 加 `schema_version`；manifest 只做增量字段（shell/cwd/env/platform，旧端忽略）；框架 data/ 永不覆盖；升级前自动快照 state/manifest。
- **资源与常开**：低配机一次只跑一个框架；`ARKSTAR_HEALTH_WAIT` 可调；本轮实测本机可用内存 <2GB 时主动推迟 AstrBot 安装。

## 7. 需要用户决定的开放问题（≤5）

1. **协议端谁托管**：宿主 compose 提供可选 NapCat sidecar，还是各机器自备？默认建议：默认自备，compose 里给 `--profile napcat` 可选。
2. **运行主机**：优先 NAS/Linux 常开（推荐，已验证）还是 Windows 台式机？默认建议：Linux/NAS 为 P0-P2 目标，Windows 放 P3。
3. **QQ 账号策略**：主号还是小号、能否接受扫码/掉线人工介入？默认建议：小号 + 扫码登录 + 掉线不做自动抢登。
4. **框架组合**：只用内置机器人 + NoneBot2，还是把 AstrBot 当主框架？默认建议：内置机器人日常用，AstrBot 只做兼容验证。
5. **模型与成本**：DeepSeek 单链路是否够用，要不要兜底链/本地模型？默认建议：先 DeepSeek 单链路 + 失败提示，兜底链 P3 再议。

## 8. 验收清单（本期完成判定）

- [ ] `docker compose up -d` 冷启动 ≤2s 出 `/healthz` 200，控制台 200，登录 token 流程可用
- [ ] NoneBot2：安装成功、start 后 6187 健康 200、OneBot 3001 连接日志可见
- [ ] 内置机器人：真实协议端下私聊 + 群@ 各回 1 条（≤10s），mock 模式可复现；`docker stop` 先停机器人
- [ ] `/api/onebot` 主/备配置 + 测试连接在浏览器控制台可用（UI 实测通过）
- [ ] `docker restart` 后状态自愈；stop/start 不残留进程/端口
- [ ] 一键脚本（start.sh/start.ps1）在干净机器可复现；README 覆盖 Win/NAS/Linux 与三种协议接法
- [ ] AstrBot（或明确记录的替代框架）安装/启动/健康结论落档；Windows 预研结论落档
