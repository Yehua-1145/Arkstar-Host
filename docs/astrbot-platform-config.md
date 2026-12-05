# AstrBot 平台配置排查：OneBot v11（aiocqhttp）为什么 6199 没监听

> 2026-12-05 · AstrBot 4.26.7（fwpkg 源码 + 本机 Python 3.13 实证，23 项断言 PASS）
> **根因：`data/cmd_config.json` 的 `platform` 数组里没有启用的 `type="aiocqhttp"` 条目。** 默认就是空数组 `[]`。

## 1. 根因（源码实证）

- `DEFAULT_CONFIG["platform"] = []`（`astrbot/core/config/default.py:279`）。WebUI 的 "OneBot v11" 只是模板（`CONFIG_METADATA_2` L356），首次启动**不会**写入配置。
- `PlatformManager.initialize()` 只遍历 `config["platform"]`（`platform/manager.py:31,91`）；空列表 ⇒ 不加载 aiocqhttp ⇒ 6199 不监听，只启动内置 webchat。
- 实测：全新 `data/cmd_config.json` 中 `"platform": []`，启动后 `platform_insts == ['webchat']`。
- 真机自检一条命令：`python3 -c "import json;print(json.load(open('/opt/astrbot/data/cmd_config.json'))['platform'])"`，空数组即命中本根因。

## 2. 加载条件（每条都要满足）

1. `platform` 必须是**数组**；条目必须含 `enable`(bool)、`id`(非空字符串，不含 `:`/`!`)、`type="aiocqhttp"`。
2. aiocqhttp 必填：`ws_reverse_host`、`ws_reverse_port`（int 或数字字符串都行）；可选 `ws_reverse_token`（非空时 OneBot 必须带 `Authorization: Bearer <token>`，否则 401）。
3. 依赖 `aiocqhttp` 已安装（本 fwpkg manifest 已装 1.4.4 wheel）。
4. 改完**重启 AstrBot**（平台只在启动时加载；`enable=false` 静默跳过，无报错）。

## 3. 最小可用配置段（写入 `data/cmd_config.json` 顶层）

```json
"platform": [
  {
    "id": "onebot11",
    "type": "aiocqhttp",
    "enable": true,
    "ws_reverse_host": "0.0.0.0",
    "ws_reverse_port": 6199,
    "ws_reverse_token": ""
  }
]
```

- 启动日志出现 `Loading IM platform adapter aiocqhttp(onebot11) ...` 即加载；6199 应有监听。
- 真 AstrBot `CoreLifecycle` 完整启动同路径已实测：6199 监听 + `/ws` 握手 101（与真机启动方式一致）。
- aiocqhttp 反向 ws 端点为 `/ws`、`/ws/event`、`/ws/api`（`aiocqhttp/__init__.py:140`）。NapCat 配 `ws://127.0.0.1:6199/ws` 正确（实测 101；`/wsx` 为 404）。
- 实测经 `/ws` 发群消息，AstrBot 队列收到事件 `onebot11:GroupMessage:88888`（`id` 会进统一消息来源前缀，勿随意改）。

## 4. 常见失败日志

| 日志 | 原因 |
|---|---|
| 无 `Loading IM platform adapter` 行，`platform_insts=['webchat']` | `platform` 空 / 条目 `enable=false`（静默跳过） |
| `Platform ID '' cannot be empty; skipping...` | 缺 `id` 或为空 |
| `Platform adapter not found: onebot(onebot11).` | `type` 写错（如 `onebot`） |
| `Failed to initialize platform adapter {...}: 'ws_reverse_host'`（或 `'ws_reverse_port'`） | 缺必填字段 |
| `Failed to load platform adapter aiocqhttp: 'enable'.` | 缺 `enable`；4.26.7 报错后仍会加载，别依赖 |
| `Failed to load platform adapter aiocqhttp: No module named 'aiocqhttp'` | 依赖未装 |
| NapCat 401/403 | `ws_reverse_token` 与 NapCat token 不一致 |
| `Task platform_aiocqhttp_... failed: ... address already in use` | 6199 被占用 |

## 5. Java 侧写入建议（只补不覆盖）

1. 目标：`/opt/astrbot/data/cmd_config.json`（`<ASTRBOT_ROOT>/data/cmd_config.json`，**不是** `data/config/`）。
2. 读现有 JSON → 确认 `platform` 为数组 → 已有同 id 的 `type=="aiocqhttp"` 条目则原地改字段，否则 append 第 3 节条目；其余键原样保留。
3. 原子写（临时文件 + rename），避免半截 JSON。
4. 时机：AstrBot **停止时**或**首次启动前**写；运行中写会被 AstrBot 内存配置在下次 save 覆盖。首次启动前只写 `{"platform":[...]}` 也可以——实测会自动补齐其余默认键并保留 platform。
5. 启动后先查日志 `Loading IM platform adapter aiocqhttp(onebot11)` 与 6199 监听，再启动 NapCat 连接。

## 6. 复现

```powershell
%TEMP%\astrbot-bridge-venv\Scripts\python D:\buildtest\fw_pkgs\astrbot\test\platform_test.py --src D:\buildtest\fw_pkgs\_work\astrbot-src
# 证据：D:\buildtest\fw_pkgs\astrbot\test\logs\platform-test.txt（23 PASS / 0 FAIL）
```
