# 模式切换自动重启框架（2.2.277-exp.2 实验验证 → 2.2.278 正式版）

> 状态：**已在 `2.2.277-exp.2` 实验版真机验证通过，随 `2.2.278`（versionCode 446）正式版发布**。
> 关联：[实验特性 backlog](experimental-backlog.md)、[proto-retry.md](proto-retry.md)、[deploy-guide.md](deploy-guide.md)

## 1. 修的问题（2026-12-12 发现）

从「框架接管」（`bot_mode=framework`）切回「内置机器人」（`bot_mode=builtin`）后，
之前按 takeover 启动的 AstrBot 仍然连着 NapCat 的 OneBot（3001 / 6199 反向 WS），
和重新拉起的内置机器人**双收消息**（同一条消息两个机器人回）。

根因：

- `files/aibot/bot_mode.txt` 只决定「内置机器人跑不跑」，**不会改变已运行框架的启动参数**；
- 框架的启动参数（`ARKSTAR_FW_MODE`、AstrBot aiocqhttp 平台开关、是否依赖 3001）
  只在启动那一刻读取，切换模式后不重启框架就一直是旧模式。

## 2. 修复后的行为

### 2.1 生效模式（Java `Frameworks.effectiveMode`）

| 全局 bot_mode | 单框架模式（framework_modes.json） | 实际启动模式 |
|---|---|---|
| `builtin`（内置机器人） | takeover / capability | **capability（强制）**：不接 OneBot（不连 3001）、AstrBot 关 aiocqhttp 平台 |
| `framework`（框架接管） | takeover（默认） | takeover：接 OneBot、AstrBot 开平台 |
| `framework` | capability | capability：仅能力共享 |

也就是说：**内置机器人接管时，框架一律按「仅能力」跑**，不再和内置机器人抢消息；
切到框架接管时，按每个框架自己的「接管 / 仅能力」设置跑。

### 2.2 什么时候自动重启

- `builtin ↔ framework` 真正变化时：**重启当前所有运行中的框架**（先全部 stop，再全部 start）；
- `framework` 模式下某个框架的「接管 / 仅能力」真正变化、且该框架在运行时：**只重启该框架**
  （方便在两个框架之间互换接管方：A 改仅能力 + B 改接管）；
- 重复设置相同值：**不重启**（`bot_mode` 归一化后比较，旧值 `astrbot` = `framework`）；
- 框架本来全都没运行：只写日志、不启动（`MODE switch ... restart frameworks: []`）；
- `builtin` 模式下改单框架模式：只保存配置，**不重启**（生效模式仍是 capability，
  等切到框架接管时再应用）。

### 2.3 重启怎么做（控制通道优先级）

Java 侧 `ModeSwitchManager` 执行，**只用 App 内 Java 接口**：

1. `Frameworks.stop(ctx, id, container)` 停每个运行中的框架（按 `.state.json` 的 pid 杀进程组，
   pid 缺失时按 `fw_<id>.sh` 兜底），等进程真正退出（最多 10s/个）；
2. `Frameworks.start(...)` 按新模式重新启动（内部按 `effectiveMode` 决定
   `ARKSTAR_FW_MODE=capability/takeover`、AstrBot 平台 enable/disable）；
3. `Frameworks.waitFrameworkReady(...)` 等就绪：capability 用框架的 capTimeout（默认 180s，
   Yunzai 600s），takeover 120s；**总预算 180s**，超时/失败只记日志，不阻塞模式切换；
4. 协议端未就绪时 takeover 框架会进入 `waiting-protocol` 排队，这类不算失败，
   状态里标 `queued`，不占用等待预算。

明确不用/不做：

- **不用** `fw_sleep` / `fw_wake` 文件信号（那两个只服务空闲休眠/唤醒，语义不同）；
- **不用** `am force-stop`，**不重启 App、不重启协议端（NapCat/QQ）**；
  只有 AstrBot takeover 启动的既有 `ensureAstrBotBridge` 路径在 NapCat 配置变化时可能
  重启协议端；模式切换触发的重启使用无界面上下文，该路径改为「写配置但跳过重启协议端」；
- 框架重启失败不会回滚 `bot_mode`：模式已生效，只记日志，用户可到框架页手动处理。

### 2.4 UI

- 控制台「接管」卡片：切换期间显示「正在重启框架…（…）」；
- 框架卡片「接管 / 仅能力」切换：运行中生效时 toast「正在重启框架…」，完成后刷新状态；
- 完成后 toast 摘要：`已切换；框架已重启：[astrbot]` / `框架已重启…；等待协议端就绪：[…]` /
  `框架重启完成，未就绪：[…]`；没有运行中的框架时提示「没有运行中的框架，未重启」；
- 页面重进/10s 轮询如果发现 Java 侧正在重启，会接着显示进度。

## 3. 链路 / 改动文件

```
console.html（cModeSet / fwModeSet / cModeSwitch*）
  → POST /api/settings {bot_mode}            webui.py
      · 读旧值 → 归一化 → 真正变化才写 bot_mode.txt（原子写）
      · 写 files/aibot/mode_switch_req.json  {from,to,ts}
      · 日志 [mode] MODE switch <new><-<old> restart frameworks: [...]（日志用旧值）
      · framework 时停内置机器人（既有行为，改为仅变化时）
  → Java ModeSwitchManager（BotService 启动后 2s 轮询）
      · 读请求文件（或兜底检测 bot_mode.txt 变化）→ 停/起运行中的框架
      · 状态写 files/aibot/mode_switch_state.json 并供 JS 桥 modeSwitchState() 轮询
      · 日志 logcat/botagent：MODE switch <to><-<from> restart frameworks: [ids]
```

| 文件 | 改动 |
|---|---|
| `aibot/mode_switch.py` | 新增：归一化 / 变化判断 / 请求体 / running id 纯逻辑 |
| `aibot/webui.py` | `/api/settings` bot_mode：真正变化才写请求+日志；原子写 bot_mode.txt；响应带 `bot_mode_changed` / `bot_mode_switch_ts` |
| `apk_src_v2/src/com/botagent/ModeSwitchManager.java` | 新增：轮询、停止→启动→等待就绪、状态/日志、单框架重启 |
| `apk_src_v2/src/com/botagent/Frameworks.java` | `effectiveMode()`；启动/等待就绪/状态/平台守护改用生效模式；`frameworkModeSet` 返回 previous/running；桥接无界面时跳过协议端重启 |
| `apk_src_v2/src/com/botagent/MainActivity.java` | 新增 JS 桥 `modeSwitchState()`；`frameworkModeSet` 在运行中单框架模式变化时触发自动重启 |
| `apk_src_v2/src/com/botagent/BotService.java` | 启动 `ModeSwitchManager` 轮询线程 |
| `apk_src_v2/src/com/botagent/RuntimeManager.java` | `AIBOT_FILES` 增加 `mode_switch.py` |
| `apk_src_v2/src/com/botagent/NativeMainActivity.java` | 原生控制页切换提示「正在重启框架…」 |
| `apk_src_v2/assets/console.html` | 「正在重启框架…」状态、进度轮询、完成 toast；框架模式切换解析 JSON |
| `tools/test_mode_switch.py` | 新增：模式变化判断单测（10 条） |

## 4. 日志与排查

```bash
# logcat（Java 侧，权威）
adb logcat -s botagent | grep "MODE switch"
# 例：
# MODE switch builtin<-framework restart frameworks: [astrbot,nonebot2]
# MODE switch builtin<-framework -> done ready=[astrbot] queued=[] failed=[] elapsed=42s
# MODE switch astrbot:capability<-takeover restart frameworks: [astrbot]

# webui 日志（Python 侧，只到请求为止）
#   [mode] MODE switch builtin<-framework restart frameworks: ['astrbot']
```

状态文件：`files/aibot/mode_switch_state.json`
（`{busy,phase,from,to,frameworks,ready,queued,failed,message,ts}`，
phase: `stopping/starting/waiting/done`；给控制台轮询，崩溃残留不影响下次切换）。

请求文件：`files/aibot/mode_switch_req.json`（Java 消费后删除；残留会在下次轮询处理）。

## 5. 边界 / 已知限制

- 模式切换只应用「启动参数」；AstrBot 自身在 takeover 时写入的 NapCat 6199 客户端配置
  切回 builtin 后**不会删除**（NapCat 连不上 6199 只会空转，不影响 3001 / 内置机器人）；
- 切换瞬间正在启动/安装/休眠的框架：启动中会按新参数继续，休眠的保持休眠（下次唤醒按新参数）；
- 停止失败（例如正在安装）的框架不会重启，计入 `failed` 并记日志，旧进程可能仍是旧模式；
- 框架重启期间能力共享短暂不可用（预计：仅能力框架 10~30s、AstrBot takeover 60~120s）；
- 协议端离线时切到框架接管：框架排队 `waiting-protocol`，扫码恢复后由既有自愈拉起；
- 连续快速切换：重启任务串行执行、以 `bot_mode.txt` 最终值为准；控制台进度可能短暂停在
  上一次任务的结果，刷新/下一次轮询会自动纠正。

## 6. 回滚

1. **代码回滚**：删 `ModeSwitchManager.java`、还原 `Frameworks.effectiveMode` 等改动、
   `webui.py` 删除 `mode_switch` 请求逻辑、`console.html` 还原模式卡片；
2. **APK 回滚**：装回 `2.2.277` 正式版（versionCode 444，本功能之前的最后一版）
   或 `2.2.277-exp.1-full.apk`（versionCode 9001）；实验版与正式版是独立产物，未进更新通道；
3. **临时规避（不刷机）**：切回内置机器人前，先把 AstrBot 手动停止（框架卡片「停止」），
   或把 AstrBot 模式设为「仅能力」再切模式；
4. 数据回滚：本功能只新增 `files/aibot/mode_switch_req.json|mode_switch_state.json`，
   删掉不影响启动；`bot_mode.txt` / `framework_modes.json` 语义向后兼容。

## 7. 验证状态

### 7.1 构建机（2.2.277-exp.2，未 adb install、未动设备）

- `tools/test_mode_switch.py` 10/10 通过（归一化 / 同值不切换 / 请求体 / running id）；
- Python `py_compile`、pyflakes（无新增未定义名）、console.html JS 语法 `node --check` 通过；
- `javac -source 8 -target 8` + android-34 全部 Java 编译通过；
- preflight 全过；APK versionName/versionCode、debug 签名、assets 与源码 SHA256 一致；
- 实验 APK：`D:\buildtest\exp\Arkstar-Host-2.2.277-exp.2-full.apk`，
  572,218,188 B，SHA256
  `86e25e2f5bc6bd9b4c6f6395714d5b24f03198591453f9c30067d51afcbae97a`
  （versionCode=9002，debug 签名）；dex 含 `ModeSwitchManager` / `MODE switch ` /
  `restart frameworks` / `modeSwitchState` 符号；上一版 exp.1 APK 备份在
  `D:\buildtest\exp\_prev\`。

### 7.2 真机验证（2026-12-12，exp.2 已装机版本，小米 6 / Android 11 / 6GB）

- 设备已安装 2.2.277-exp.2（versionCode 9002）debug 签名包（证书 CN=Botagent）；
- `builtin → framework`：**67.1 秒**完成（运行中框架全部停 → 按 takeover 重新启动 → 就绪）；
- `framework → builtin`：**63.2 秒**完成（运行中框架全部按 capability 重启，AstrBot 关 aiocqhttp 平台）；
- **双收消息消失**：切回 builtin 后同一条群消息只由内置机器人回复一次
  （修复前 AstrBot takeover 仍连 3001，与内置机器人同时回复）；
- **能力桥 6198 正常**：四框架 capability 链路可用；
- 日志符合预期：Java `MODE switch builtin<-framework restart frameworks: [...]` +
  `... -> done ready=[...] queued=[] failed=[] elapsed=Ns`；Python `[mode] MODE switch ...`；
- 记录：verification-log `V-2026-12-12-022`。

### 7.3 未验证 / 观察项

- 四框架同时运行时的重启耗时边界（本次即四框架在线，60~70s 量级；低内存是否 OOM 仍待更多样本）；
- 协议端离线时的排队/恢复（waiting-protocol 路径）；
- 单框架「接管 / 仅能力」互换自动重启（构建机逻辑自测覆盖，真机未单独记录）。
