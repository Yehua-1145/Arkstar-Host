# 搜图类工具前缀门控（实验 🧪）

> 状态：实验版 `2.2.277-exp.3` 已实现、待真机验收（🧪）。
> 目标：修「普通聊天（如「晚上好」）被模型误判成图片请求，自动发图 / 打包图片」。
> 结论先说：**只有用户消息以配置的前缀开头，搜图/发图/打包类工具才会下发给模型；否则连工具都看不到，硬调也会被拒绝。**

## 1. 规则

1. 每个对话 turn 开始时，取本轮「用户消息」做清洗：
   - 去掉 `[CQ:at,qq=...]` 等 CQ 码（即 @机器人）；
   - 去掉开头的 `@昵称`（可连续多个，如 `@本鱼 @小助手`）；
   - 去掉开头的 `/`（含全角 `／`，可带空格，可连续）；
   - 去掉首尾空白。
2. 清洗后的文本 `startswith(前缀)` 命中任意一条前缀 → **放行**；否则 → **拒绝**。
3. 前缀来自 `config.json` 的 `image_tool_prefixes`（热读取，每次 turn 重新读，改配置不用重启）：

```json
"image_tool_prefixes": ["搜发", "来张图", "搜车牌号"]
```

   - 缺省（没有这个键 / 值非法）→ 用默认三前缀 `["搜发", "来张图", "搜车牌号"]`；
   - 空列表 `[]` → **禁用所有搜图类工具**（等价于永远不放行）；
   - 只认「开头」：`我想搜发…` 不算命中。

## 2. 受门控的工具（agent 工具层）

定稿清单 8 个：

| 工具 | 用途 |
|---|---|
| `gallery_preview` | 一条龙搜图 + 发预览图 |
| `eh_search` | E 站搜索（成人图源，需额外授权） |
| `jm_search` | 禁漫搜索（成人图源，需额外授权） |
| `web_search` | 图片搜索（Bing 图片 URL） |
| `send_image` | 按 URL 发图 |
| `send_image_file` | 发本地图片文件 |
| `zip_files` | 打包图片/目录 |
| `send_file` | 发本地文件（含 zip） |

同一图片链路上的同类工具也一并纳入（只拦上面 8 个的话，普通聊天仍可能被 `safe_preview` / `random_local_image` 自动发图）：
`safe_preview`、`random_local_image`、`eh_safe_search`、`eh_download`、`jm_download`、`find_images`。

拒绝时是**双层**的：

1. **能力层**：这些工具根本不出现在本轮发给模型的 `tools` 列表里（`agent._tools_for_session()` 过滤），从源头不给机会；
2. **分发层**：模型若仍尝试硬调，`agent.execute_tool()` 硬校验直接返回，不执行任何实际动作：

```json
{"ok": false, "error": "当前消息不是图片请求（需以 搜发/来张图/搜车牌号 开头）"}
```

放行时行为与之前完全一致：NORMAL / E / J / AUTO 模式的提示词、访客（restricted）权限裁剪、成人图源授权逻辑都不变。

## 3. 不受门控

- 表情包：走 QQ 通道 / 插件层（不是 agent tool），门控只按工具名单过滤，不会误伤；
- 聊天/记忆类：`remember`、通道工具等；
- 设备类：`run_shell`、文件读写、`screenshot`、`send_sms`、`set_volume`、`open_app`、无障碍/OCR/UI 操作等；
- 访客权限裁剪继续独立生效（门控与权限是两层过滤，取交集）。

## 4. 日志

每轮对话开始时打印一行（stdout，随 qq_bot / 控制台日志落盘）：

```
IMGTOOL gate allow prefix=搜发
IMGTOOL gate deny prefix=搜发|来张图|搜车牌号 text=晚上好，今天天气不错…
```

- `allow` 记实际命中的前缀；
- `deny` 记当前前缀集合（`[]` 时显示 `prefix=(none)`），`text=` 后是清洗后的用户消息，**截断 30 字**；
- 不记录图片 URL / 文件路径等敏感内容。

## 5. 顺带调整：能力分发超时 8s → 3s

闲聊不该等框架：同一实验版把能力桥 / 插件中间人的单节点超时默认值从 **8 秒下调到 3 秒**，仍可配置：

- `aibot/capability.py`：`DEFAULT_TIMEOUT = 3.0`（`config.json` 的 `caps.timeout` 可覆盖，范围 0.2~60）；
- `aibot/plugin_broker.py`：`DEFAULT_TIMEOUT = 3.0`（`config.json` 的 `broker.timeout` 可覆盖，范围 0.1~60）；
- `config.default.json` / `config.example.json` 同步补了默认值与注释。

## 6. 边界与已知风险

- **前缀是硬规则**：用户不打前缀就调不到搜图工具，包括「来点图 / 随便来张 / 帮我找张图」这类自然说法；需要时改 `image_tool_prefixes` 加前缀。
- 前缀越短误触发概率越高（如 `搜` 会命中「搜…」的一切消息）；默认配置已定为三前缀，改配置请自行权衡。
- 门控只看**本轮用户消息**（`run_agent(task=...)` 的文本）；群聊里多轮上下文、机器人自己上一轮说的话都不会触发门控放行。
- 门控只作用于内置 agent 工具层。其它框架 / 插件（能力桥、AstrBot 等）自己的搜图能力不经过这里，由各自配置管理。
- 配置热读取：每轮读一次 `config.json`，改完下一轮生效；控制台保存配置即可，不用重启。

## 7. 验证

```bash
D:\py\python.exe -X utf8 tools\test_image_gate.py     # 61/61 通过
D:\py\python.exe -X utf8 tools\preflight.py --fix      # 全过
```

单测覆盖：前缀列表匹配（默认/自定义/空/非法）、去 @/斜杠/空白、拒绝时工具列表不下发 + 硬校验 JSON、放行时工具列表与未门控一致、非图片工具不受影响、配置热读取、日志格式。
