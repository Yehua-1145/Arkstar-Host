# 子代理常驻名单（Agent Roster）

> 状态：生效中 · 2026-12-05
> 规则：**常驻上限 10 个**；同时活跃 ≤ 2 个；同一文件同一时间只允许一个代理修改。
> 一次性任务塞进对应常驻代理，不再新建；临时命名的代理（如 `*-v1`、`*-recon`）交活后归并到常驻名，不再唤起。

## 一、10 个常驻代理

| # | 常驻名 | 合并来源（历史代理） | 负责范围 | 典型文件/产物 |
|---|---|---|---|---|
| 1 | `framework-host` | — | Java 宿主：容器、框架生命周期、桥方法、打包清单、Xvfb/QQ 参数 | `apk_src_v2/src/com/botagent/*.java` |
| 2 | `fw-config-ui` | market-ui、skill-console、framework-ui | 控制台全部前端：卡片、市场页、技能/能力/文件/分组导航 | `apk_src_v2/assets/console.html` |
| 3 | `skill-runtime` | cap-router、plugin-broker、cap-protocol-v1 | 宿主 Python：技能运行时、事件技能、能力路由、插件中间人 | `aibot/skills.py`、`capability.py`、`plugin_broker.py`、`aibot/skills/` |
| 4 | `pkg-integrator` | astrbot-pkg | 框架包构建（.fwpkg）、集成到 assets、装机验证 | `assets/frameworks/*`、`fw_pkgs/*` |
| 5 | `bridges` | astrbot-bridge、koishi-bridge、bridges-v1 | 各框架能力桥插件（Koishi/AstrBot/后续 NoneBot2、Yunzai） | `fw_pkgs/*/plugins/*` |
| 6 | `device-runner` | — | 真机执行层：安装/启动/健康/负载/取数取证 | adb 操作、测试脚本 |
| 7 | `market` | astrbot-market、astrbot-market-host、koishi-market-recon/-java/-python | 插件市场：数据源、索引缓存、安装代理、市场页后端 | `aibot/market_*.py`、`FrameworkMarket.java` |
| 8 | `research` | ecosystem-scout、*-recon | 调研与文档（生态、协议、合规、市场机制） | `docs/*.md` |
| 9 | `remote` | remote-apk | 远控 APK、桌面控制端 | `remote_src/`、`Arkstar-Remote-*.apk` |
| 10 | `crossplatform` | host-core、rootfs-trim | Linux/NAS/Windows 宿主、宿主核心抽离 | `desktop_host/`、`docs/host-core*.md` |

## 二、文件归属（避免并发写冲突）

| 文件/目录 | 归属代理 | 其他代理只读 |
|---|---|---|
| `apk_src_v2/src/com/botagent/*.java` | framework-host | ✅ |
| `apk_src_v2/assets/console.html` | fw-config-ui | ✅ |
| `aibot/*.py`（skills/capability/plugin_broker/webui/qq_bot） | skill-runtime | ✅ |
| `aibot/market_*.py`、`FrameworkMarket.java` | market | ✅ |
| `fw_pkgs/*/plugins/**`、`*.fwpkg` | bridges / pkg-integrator | ✅ |
| `docs/*.md` | research（其它代理可写自己领域的文档，但需回报） | — |
| `apk_src_v2/src/com/botagent/RuntimeManager.java` 的 `AIBOT_FILES` | framework-host | 新增 Python 模块时由集成者提请 |

## 三、调度规则

1. 一次最多 2 个活跃代理；第 3 个排队。
2. 派活时写清：目标文件、验收标准、是否允许构建/碰设备。
3. 代理交活后由主代理（lead）统一：`preflight` → 构建 → 真机验证 → 提交推送。
4. 新需求先判断能否塞进 10 个常驻代理；确实不能才新建，并且用完即并入常驻名。
5. 历史 inactive 代理不再唤起；列表里保留仅为记录。

## 四、当前状态（2026-12-05）

```
活跃：skill-runtime（事件技能）、bridges-v1（桥协议 v1 适配，交活后并入 bridges）
排队：市场页前端 Koishi 来源（并入 fw-config-ui，等 bridges 结束）
```

## 五、变更记录

| 日期 | 变更 |
|---|---|
| 2026-12-05 | 建立名单，上限 10；合并 31 个历史代理到 10 个常驻域 |
