# 低速快速登录重试（proto_retry，2.2.277-exp.1 实验验证 → 2.2.278 正式版）

> 状态：**已在 `2.2.277-exp.1` 实验版构建验证，随 `2.2.278`（versionCode 446）正式版发布，
> 默认 `enabled=true`**（可配置关闭，关闭后与 2.2.277 行为完全一致）。
> 代码：`apk_src_v2/src/com/botagent/ProtocolHeal.java`、`ProtoRetryPolicy.java`、
> `AlertNotifier.java`、`ProcessJanitor.napPhase()`；单测：`tools/ProtoRetryPolicyTest.java`
> + `tools/test_proto_retry.py`。

## 1. 背景：2.2.277 的策略为什么需要替代

2.2.277 在「QQ 掉线 / 需要扫码」时会做两件事：

1. 发一条掉线通知（`AlertNotifier`，一次掉线只发一次）；
2. `need_qr` 持续 ≥15 分钟（或 10 分钟内登录失败 ≥5 次）→ `TERM→3s→KILL` 停掉协议端
   进程组，写 `files/aibot/proto_guard.flag`，**之后不再自动重启**，一直等用户手动扫码
   /重启协议端。

问题：很多「掉线」并不是登录态真坏了，而是 NapCat/QQ 或网络抖动导致的临时失败。
NapCat 启动时本来就会用 `.bot_uin` / `onebot11_<uin>.json` 里的账号做
`NAPCAT_QUICK_ACCOUNT` **快速登录**（免扫码）。2.2.277 一旦停了协议端就再也不试，
等于把「等 30 分钟可能自己好」的情况也变成「必须人工扫码」。

## 2. 新策略（2.2.277-exp.1）

在 `proto_guard.flag` 置位、协议端被停掉之后：

- **每 `interval_min`（默认 30 分钟）尝试一次「快速登录」**：
  只走 `ProtocolHeal.StartTask` 重启协议端（`killProtocolResidue → napcat-run.sh`），
  脚本里 `NAPCAT_QUICK_ACCOUNT` 让 NapCat 用历史账号快速登录；
  **不生成/不刷新二维码**：不移动/删除 `/data/local/tmp/.napcat_secret`，
  不删 `qrcode.png`，不调用任何出码/扫码重启入口（与 WebUI 的 `qr_restart` 明确区分）。
- **每次尝试串行**：`IN_RETRY` + `IN_HEAL` 双保护；发起前先清残留、等上一个自愈启动
  线程退出，失败后把协议端再停回去，保持「停止态」等下一个间隔。**不会并发重启**。
- **观察窗口 3 分钟**：重启后每 10 秒看一次 `nap_state` / 3001 端口；
  - `online` → **成功**：清 `need_qr.flag` / `proto_guard.flag` / 通知 / 重试状态，恢复正常；
  - 用户正在扫码/验证（`qrcode_scanned` / `initializing` / `captcha` /
    `verification` / `verify` / `new_device`）→ **立即让路，不打断**，本次不算失败；
  - 窗口内没 online → 记录失败（`proto_retry.log` + 状态文件 + logcat），停掉协议端，
    等下一个间隔。
- **预算**：最多 `max_hours`（默认 6）小时，且最多 12 次（6h ÷ 30min）。
  次数或时长任一用完 → **彻底停止**自动重试，保留 `need_qr` 状态，
  并补一条「Arkstar：QQ 多次重试仍掉线 / 请扫码」高优先级通知（只补一次）。
- **在线/扫码优先**：巡检时若发现协议端已 online（含 3001 已监听），直接按成功清理，
  不会再去重启；用户正在扫码时整轮跳过，不消耗次数。
- **用户介入优先**：`clearNeedQrForRestart`（App 内「扫码」/重启协议端）和
  `webui._clear_need_qr`（`restart_napcat` / `qr_restart` / `relogin`）都会删掉重试状态，
  正在跑的尝试检测到状态被清就放弃、不杀协议端，避免和手动操作打架。

时间轴（默认配置，从进入停止态开始）：

```
need_qr 15min → guard 停止协议端，通知「已停止自动重试」
  +30min → 尝试 1（3 分钟窗口）→ 失败再停
  +60min → 尝试 2 …
  …      最多 12 次 / 6 小时
  +6h    → 彻底停止，通知「多次重试失败，请扫码」，保留 need_qr
```

> 注意：受 `ProtoWatchdog` 每 60 秒巡检的粒度影响，单次尝试会晚 ≤60 秒；
> 因此「第 12 次」可能正好被 6 小时边界截掉，实际可能只跑 11 次。
> 6 小时/12 次都是上限，不是保证值。

## 3. 配置（`files/aibot/config.json`）

```json
{
  "proto_retry": {
    "_说明": "实验版：need_qr 15min 停协议端后，每 interval_min 只重启协议端试一次快速登录（不生成/刷新二维码），max_hours/12 次后彻底停止；enabled=false 与 2.2.277 行为完全一致",
    "enabled": true,
    "interval_min": 30,
    "max_hours": 6
  }
}
```

| 键 | 默认 | 范围 | 说明 |
|---|---|---|---|
| `enabled` | `true`（实验版） | bool | `false` = 完全回退 2.2.277：不建重试状态、不重启，只等人工扫码 |
| `interval_min` | `30` | 10 ~ 1440（非法回退 30） | 两次尝试间隔（分钟） |
| `max_hours` | `6` | 1 ~ 72（非法回退 6） | 停止态最长重试时长；次数上限 = `max_hours*60 / interval_min`（上限 100） |

实现细节：

- 配置段**缺省**（老用户的 config.json 没有 `proto_retry`）时按实验版默认 `enabled=true`
  处理；要关闭必须显式写 `"enabled": false`。
- 配置损坏/半写入（JSON 解析失败）→ 回退默认（`enabled=true`），不影响 NapCat 在线时的任何逻辑。
- 调整后最迟 1 分钟内生效；**正在跑的那一次尝试会跑完**（窗口 3 分钟）。
- 关闭时：`tickRetry` 直接删除 `proto_retry.state` 并返回，与 2.2.277 完全一致。

## 4. 状态文件与日志（方便现场取证）

| 文件 | 内容 | 说明 |
|---|---|---|
| `files/aibot/need_qr.flag` | `秒级时间戳\|waiting_qrcode` | 仍需人工扫码（重试期间保留） |
| `files/aibot/proto_guard.flag` | `秒级时间戳\|reason\|age=..\|fails=..` | 停止态标记（重试期间保留） |
| `files/aibot/proto_retry.state` | `开始秒\|次数\|上次尝试秒\|结果` | 调度状态；`result` = scheduled/running/`nap_state`/timeout/user_scan/busy/exhausted |
| `files/aibot/proto_retry.log` | `yyyy-MM-dd HH:mm:ss\|attempt=N/M\|result=..` | 每次排程/开始/成功/失败/耗尽都记一行；>128KB 自动清空 |
| `files/aibot/retry_exhausted.flag` | `秒级时间戳\|retry_exhausted\|detail` | 「多次重试失败」通知去重（只补一次） |

logcat 关键字：`PROTO 低速重试`、`PROTO 低速重试成功`、`PROTO 低速重试结束`、
`PROTO 低速重试已排程`。当前一轮的调度结果也直接看 `proto_retry.log` 最后几行，例如：

```
2026-12-12 13:10:00|guard_stopped|reason=need_qr_timeout|age=900s|fails=0|每 30 分钟一次，最多 6 小时/12 次
2026-12-12 13:40:00|attempt=1/12|start
2026-12-12 13:43:00|attempt=1|result=waiting_qrcode|nap_state=waiting_qrcode|killed=6
2026-12-12 14:10:00|attempt=2/12|start
...
2026-12-12 13:45:00|success|attempts=1|elapsed=300s|how=online
```

## 5. 风险与注意事项

1. **风控 / 登录请求变多**：每次尝试都是一次真实的 NapCat 启动 + 快速登录请求。
   默认 6 小时内最多 12 次，比 2.2.277 的「0 次」多，但远低于此前的「10 分钟 5 次」。
   不建议把 `interval_min` 调到 10 分钟以下（代码硬下限 10，防止把账号蹬进风控）。
2. **不生成/刷新二维码 ≠ 完全不出码**：我们不主动调用出码/刷新入口；
   但如果 NapCat 快速登录失败，它自己可能生成一次二维码（这是 NapCat 行为）。
   失败窗口结束后协议端会被停掉，旧二维码不再更新；用户仍应走 App/WebUI 的
   「扫码」入口（该入口会清 `need_qr`/`guard`，重新出码）。
3. **打断风险**：用户开始扫码（`qrcode_scanned`/`initializing`/验证）时重试会让路；
   但「用户刚开始打开扫码页、还没扫」与「重试窗口到期」几乎同时发生时，仍有极小概率
   把协议端停掉。此时用户点一次「扫码」即可恢复（会清 guard 并重新拉起）。
4. **只在停止态生效**：NapCat 正常在线时 `tick()` 的第一条 `online` 分支原样返回，
   与 2.2.277 零差异；不新增线程/定时器，全复用 `ProtoWatchdog` 的 60 秒巡检。
5. **服务存活前提**：重试依赖 `BotService/ProtoWatchdog` 在跑；App 被系统杀掉后
   不会凭空重试（与 2.2.277 的通知巡检一致）。App 重启后会按状态文件继续剩余预算。
6. **不新增依赖**：只用 Android 自带 `org.json` / 文件 IO / 单线程轮询，无第三方库。
7. **已进正式版**：`2.2.278` 起默认启用（`enabled=true`）；考虑到腾讯风控与「多几次登录请求」
   的代价，保留配置开关，出问题可一键回到 2.2.277 行为（`enabled=false`）。

## 6. 回滚方式

- **只关功能（推荐）**：`files/aibot/config.json` 里写
  `"proto_retry": {"enabled": false}` → 最迟 1 分钟生效，行为回到 2.2.277
  （不重启、不建状态、只等人工扫码）。无需卸载/清数据。
- **回滚 APK**：装回 `2.2.277` 正式包（versionCode 444，本功能之前的最后一版）；实验版是独立的
  实验产物，未进更新通道。注意实验版 versionCode（9001/9002）> 446，
  从实验版覆盖安装正式包需要先卸载（会丢 `files/aibot` 配置，先备份）。
- **代码回滚**：删除 `ProtoRetryPolicy.java`，`ProtocolHeal.java` 回到 2.2.277 版本
  （本文件顶部保留了 2.2.277 的说明），`AlertNotifier`/`ProcessJanitor` 的增量可一并撤掉。

## 7. 已验证 / 未验证

已验证（构建机，**不涉及真机/不 adb install**）：

- `tools/test_proto_retry.py`：`javac + java` 跑 `ProtoRetryPolicyTest`，
  27/27 断言通过（默认值/夹取/12 次预算/6h 边界/时钟回拨/自定义配置）。
- `tools/preflight.py --fix`：Python/JS/Java 编译、密钥扫描、assets 卫生、
  源码→buildtest 同步、版本一致性全过。
- 实验 APK 构建成功、debug 签名、产物 SHA256 已记录（见 CHANGELOG）。
- 并版：`2.2.278`（446）正式包包含本功能（`assets/aibot/config.default.json` 的
  `proto_retry` 段、`ProtoRetryPolicy` 符号、`ProtocolHeal` 重试调度），preflight 全过。

未验证（需要真机/人工，本轮未触发）：

- 真实「掉线→15 分钟 guard→30 分钟一次快速登录」全流程：exp.2 真机验证期间协议端保持在线，
  guard→重试路径未被触发，需等待下一次真实掉线观察；
- 快速登录在真实风控下的成功率、6 小时内的请求次数对账号的影响；
- 用户扫码与重试收尾的竞态在真机上的表现（代码按「扫码阶段让路」处理，需实测确认）；
- 与 WebUI `qr_restart` / App「重启协议端」并发操作时的日志内容（逻辑上以用户介入优先）。

## 8. 单测怎么跑

```powershell
$env:JAVA_HOME = "C:\Program Files\Java\latest\jdk-21"
$env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
& D:\py\python.exe "E:\Arkstar-Host个人端项目\源码\tools\test_proto_retry.py"
```

输出 `ProtoRetryPolicyTest: passed=27 failed=0` + `[ OK ]` 即通过；不需要设备、不需要 Android SDK。
