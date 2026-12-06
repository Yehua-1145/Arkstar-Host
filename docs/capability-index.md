# 宿主端能力索引（静态解析原型）

> 状态：P1 原型 · 2026-12-06 · 工具 `tools/cap_index.py`
> 关联：[capability-bridge.md](capability-bridge.md)（运行时能力桥，要求框架进程在跑）
> 目标：不启动框架，从 fwpkg 静态解析插件命令清单，供宿主做发现/帮助/预填/惰性启动决策。

## 1. 目标与边界

能：① 生成 `files/caps/index/<framework>.json`（插件/命令/别名/描述/源码行号）；② 控制台搜索、按框架过滤、跨框架同名提示；③ 不启框架就回答"有哪些命令"、拼写建议、帮助预填；④ 为 P2 判断哪些命令只读/可缓存、值不值得启动。

不能（依赖运行时的逻辑只能近似）：① 真正执行命令（参数校验、权限、数据库/网络/上下文、随机、LLM）；② 动态注册（条件分支、运行时拼接的命令名/别名、插件初始化后才确定的能力）；③ 事件型能力（NoneBot `on_message`、Yunzai 正则规则）只能给"触发器"，给不出用户输入的命令名；④ 保证索引=运行时（热装/热重载会让索引过时）。

## 2. 解析策略与准确率实测

策略：fwpkg 只解插件子树到临时目录（跳过 node_modules/wheels），不 import、不 exec。AstrBot/NoneBot2 用 Python `ast`（`@filter.command/command_group`、`on_command`）；Koishi 用正则且要求命令名是字符串字面量（`ctx.command('name','desc')`），默认只扫包内 `plugins/`；Yunzai 是 best-effort（class 插件 `super({name,dsc,rule:[{reg,fnc}]})` + `#miao App.init/app.reg`），只产出 rule 触发器。单包重建 68~632ms，可在安装后/启动后后台跑。

用法：`python tools/cap_index.py <pkg.fwpkg> -o files/caps/index/<framework>.json`

| 框架（包版本） | 插件 | 命令 | 其他 | 失败 | 与宽松候选点对比 |
|---|---|---|---|---|---|
| AstrBot 4.26.7 | 3（2 内置 + 1 已装桥） | 11 | 5 触发器 | 0 | 11/11=100%，人工复核 0 误报 |
| NoneBot2 2.5.0 | 1 | 2 | 1 on_message | 0 | 2/2=100%；`ai` 在 `if SETTINGS["ready"]` 内，运行时可能少 1 |
| Koishi 4.18.11 | 2（包内） | 0 | 0 | 0 | 包内插件走 middleware，0 个 ctx.command；放开 node_modules 对照=11 包/9 命令（9/9）；朴素 `.command(` 会多算 2 处 @koishijs/core API 定义（精度 81.8%） |
| Yunzai 3.1.3 | 20（19 class + 1 #miao，来自 17 文件） | 0 | 20 rule 触发器 | 0 | 20/21=95.2%；1 条模板插值正则动态跳过；20 条里 8 条可给字面提示 |

代表性命令：`astrbot:help` @ `astrbot/builtin_stars/builtin_commands/main.py:28`；`astrbot:reset` @ 同文件 :44；`nonebot2:ping` @ `plugins/ai_chat.py:355`（Koishi 对照：`help` @ `node_modules/@koishijs/plugin-help/lib/index.js:129`）。

结论：AstrBot/NoneBot2 可精确索引；Koishi 插件侧可索引，但命令实际多在内置 `@koishijs/plugin-*`，需按 `index.js` 的 plugins 白名单放开而不是全量扫 node_modules；Yunzai 给不出命令名，只能给正则触发器（≈95%）。

## 3. 宿主端 API 建议

沿用 capability-bridge.md 的 token/限流/错误结构，新增：

```text
GET  /api/cap/index?framework=astrbot[&refresh=1]
  → {"ok":true,"indexes":[{cap_index.py 输出, "stale":bool,
     "runtime":{"running":bool,"endpoint":"","registered_at":0}}]}
  读 files/caps/index/*.json；refresh=1 触发重扫（每分钟≤1 次）
  stale：索引 source.sha256 ≠ 当前 fwpkg，或 data/plugins、ext 目录 mtime 更新

POST /api/cap/invoke
  {"capability":"astrbot:help","text":"help","user_id":10001,"group_id":0,
   "is_group":false,"at_me":true,"allow_start":true,"cache":true}
  → {"ok":true,"handled_by":"astrbot:help","reply":"...","via":"static|lazy|cache","elapsed_ms":12}
  → {"ok":false,"error":"unknown_capability|framework_unavailable|cooling_down","retry_after":30}
```

invoke 决策：token/限流 → capability id 命中索引 → ① 只读命令（help/版本/列表）直接由索引近似回复（P1，零启动）；② 框架在线：走现有 `/api/cap/dispatch`（prefer 框架），可缓存则写缓存；③ 框架离线且 `allow_start=true`：入惰性启动队列（P2）；④ 超时/失败：结构化错误并回退模型/内置。

## 4. 惰性启动策略

- 冷启动预算：首次启动约 80 秒（内置环境解压 20~40 秒，见 deploy-guide.md:27,114）→ 只对"用户明确使用某命令"触发，不因普通聊天拉起；上限 120s，超时回"框架未就绪"。
- 单飞/熔断：同一时刻只启动一个框架（全局锁），并发请求合并等待；启动失败 5 分钟内不再自动拉起。
- 只读缓存：`cacheable` 白名单（help/status/version/list），key=(framework,capability,args)，TTL 60~300s；写操作/随机/LLM 类不缓存。
- 限流：复用 capability.py 的 60 次/分/来源；惰性启动单独配额（如 10 分钟 ≤1 次），防止刷消息反复拉起吃内存（AstrBot manifest 标 memory_mb 768）。
- 就绪判定：以桥 `ctx.on('ready')` 的 `/api/cap/register` 为准，索引只作候选，不作为"框架已就绪"。

## 5. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 误解析 | 条件注册/动态别名导致索引多/少 | 只收字面量、标 kind/confidence、与运行时 registry diff 纠偏 |
| 过时索引 | 用户装/卸插件后不准 | source.sha256 + 目录 mtime；安装完成事件重建；UI 标 stale |
| 命令冲突 | 多框架同名 help/status | capability id 唯一（framework:name）+ 沿用 bridge 优先级 + UI 标来源 |
| 安全 | 恶意插件超大/深层文件、帮助文本注入 | 不执行代码、单文件 ≤4MB、只读临时解压、帮助文本转义；invoke 需 token 并限流 |

## 6. 分阶段路线

- P1（纯索引）：cap_index.py + 安装/启动后生成 `files/caps/index/*.json` + `GET /api/cap/index` + 控制台"能力"页（搜索/来源行号）；帮助类问题直接读索引，不启动框架。
- P2（惰性执行）：`POST /api/cap/invoke`；在线走 bridge，离线按配额惰性启动；单飞/熔断/超时；先只对精确命令名启用，正则/触发器仍要求框架在线。
- P3（缓存/近似）：cacheable 白名单 + TTL 缓存；常用只读命令由索引直接近似回复并回写缓存；统计命中率/准确率，运行时 registry 与索引自动对齐。
