# 插件通用化调研（2026-12）

目的：回答两个问题——

1. 能不能把 AstrBot 下载的插件，通过某种方式给 NoneBot2 / Koishi / Trss-Yunzai 共享？
2. 能不能做「通用编译」（一次编写、编译成中性产物、各框架都能跑）？

结论先行：

```
1. 插件"代码"直接互通：不能。语言、框架 API、生命周期、附带资源四处绑死。
2. 插件"能力"可以互通：协议层、插件接口层、执行层，各自有成熟参考。
3. "通用编译"里唯一真正做成的是 WASM 插件 ABI（Extism）；
   但机器人插件生态不会为它写插件，所以它只适合"我们自己的技能"，不适合当互通的银弹。
4. 我们的建议：先做「技能（Skill）规范 + 宿主持有技能运行时 + 每框架瘦适配器」，
   而不是做插件编译器。
```

---

## 一、问题拆解：为什么插件代码不能直接搬

一个"插件"实际上绑定了四样东西：

| 绑定项 | AstrBot | NoneBot2 | Koishi | Trss-Yunzai |
|---|---|---|---|---|
| 语言 | Python | Python | TypeScript | JavaScript |
| 编程模型 | Star 基类 + 事件装饰器 | matcher / adapter | Cordis 依赖注入 | 事件总线 + 生态约定 |
| 生命周期 | 注册/加载/禁用 | 插件元数据 + 加载器 | 插件上下文 + 热重载 | 模块加载 + 重启 |
| 附带资源 | WebUI 页面、配置 schema | 配置、资源 | 前端页面、数据库表 | 配置、资源 |

所以「AstrBot 装了插件，Koishi 直接跑」不是接口适配问题，而是**运行模型不同**。
社区里也没有任何项目做到「跨框架直接复用插件代码」。

可复用的边界在三层：

```
L1 协议层：消息/事件格式（OneBot 11/12、Satori、Kritor）
L2 接口层：插件如何声明命令、权限、限流、插件间通讯（小明想解决的就是这层）
L3 执行层：插件代码以什么形式被加载执行（原生语言 / 沙箱 / WASM）
```

---

## 二、参考项目

> 星数与活跃度是 2026-12 检索时的快照，仅用于判断"能不能依赖"，以仓库页面为准。

### 1. 小明（xiaoming）—— 概念最贴合，但项目已停

- 仓库：[codethink-cn/xiaoming](https://github.com/codethink-cn/xiaoming)
- 定位：**插件化框架接口标准**——让开发者只写一次核心业务逻辑，在多个插件化平台使用
- 它明确指出：OneBot / Satori / Kritor 只统一了"机器人核心接口"，
  **不含权限检查、命令执行、插件间通讯**，而这才是迁移时重写最多的部分
- 前身：[Chuanwise/xiaoming-bot](https://github.com/Chuanwise/xiaoming-bot)（Mirai 生态）
  - 注解式命令（`@RequirePermission("receiptionist")` + 参数注入器）
  - 能自动生成命令格式说明，并按权限对用户只显示可见的部分
- 成熟度：★3、最后一次提交约 8 个月前、只有一个 Kotlin SDK → **已停更**
- 许可证：Apache-2.0

**值得抄**：三层划分（平台能力 / 插件接口 / 权限与命令）、注解式命令 + 权限注入的交互设计。
**不要抄**：它的 Kotlin 实现，也不要把它当依赖。

### 2. Extism —— WASM 通用插件 ABI，唯一成熟的"通用编译"

- 仓库：[extism/extism](https://github.com/extism/extism)（★约 5.8k，持续活跃）
- 定位：通用 WASM 插件框架 = 极简 bytes ABI + 插件 manifest（能力清单）+ 宿主函数 +
  多语言 PDK/SDK
- 它已经解决的问题，正是"通用插件"最难的部分：
  - 插件如何声明自己需要哪些能力
  - 插件如何调用宿主提供的 HTTP / 配置 / 日志 / KV
  - 宿主如何限制插件权限、如何跨语言
- 许可证：BSD-3-Clause

**值得抄**：插件 manifest 与 host-function 的设计（这是可以直接借鉴的规范）。
**不要抄**：整套运行时。原因——
1. 容器里要额外带 wasmtime（约 40 MB），低端手机成本高；
2. **机器人插件生态不会为它写插件**，做了也只有我们自己用；
3. AstrBot / Koishi 插件是源码级依赖框架 API，无法"编译"成 WASM。

结论：Extism 适合作为**我们自研复杂技能**的执行层，不适合当跨框架互通的银弹。

### 3. OneBot 12 —— 协议层标准（我们已在用 11）

- 站点：[12.onebot.dev](https://12.onebot.dev/)
- 定位：OneBot 11 的现代化版本，消除历史包袱，真正做成通用的聊天机器人接口标准
- 对我们：已用 OneBot 11 + NapCat，升级到 12 属"锦上添花"，
  收益主要在事件/字段规范化，不在插件复用

### 4. Satori —— 跨平台消息协议（Koishi 生态）

- 仓库：[satorijs/satori](https://github.com/satorijs/satori)
- 定位：通用消息协议，用插件化 adapter 对接 Discord / Telegram / Slack / 飞书 / LINE / Matrix 等
- 对我们：事件抽象与多平台思路可参考；但它是 Koishi 生态的中心，
  我们若接入等于把事件层押在 Koishi 生态上，**不建议作为主协议**

### 5. Kritor —— KarinJS 生态的协议标准

- 仓库：[KarinJS/kritor](https://github.com/KarinJS/kritor)
- 定位：同类思路（协议标准化），生态规模小于 OneBot/Satori
- 对我们：看接口设计即可，不引入

### 6. Matterbridge —— 多平台消息互桥

- 仓库：[42wim/matterbridge](https://github.com/42wim/matterbridge)
- 定位：把不同聊天平台的消息互相转发（Discord ↔ IRC ↔ Matrix ↔ Telegram …）
- 对我们：**场景不同**——它是"平台↔平台互桥"，我们是"框架↔宿主"。
  可借鉴的是它的路由/去重/回环抑制设计，而不是整体架构

### 7. Lightning —— Go 跨平台 bot 框架（平台插件化）

- 仓库：[williamhorning/lightning](https://github.com/williamhorning/lightning)
- 定位：核心平台无关，各聊天平台做成插件
- 对我们：验证了"核心 + 平台插件"分层可行；规模小，仅作参考

### 8. MCP（Model Context Protocol）—— AI 工具标准

- 站点：[modelcontextprotocol.io](https://modelcontextprotocol.io/)
- 定位：AI 代理调用外部工具/数据的标准（tool 描述 + 调用协议）
- 对我们：**技能（Skill）的描述格式可以直接对齐 MCP 的 tool schema**，
  这样未来既能给各框架用，也能直接暴露给任意支持 MCP 的 AI 客户端

---

## 三、可行性矩阵

| 方案 | 覆盖范围 | 工作量 | 风险 | 结论 |
|---|---|---|---|---|
| 直接共享插件代码 | 0 | — | — | ❌ 不可行 |
| 框架 API 兼容层（如 AstrBot shim 跑在共享运行时） | AstrBot 系插件 | 2~3 周 | API 变更即失效 | ⚠️ 第二阶段可试 |
| 统一 Python 插件运行时 | Python 生态（AstrBot/NoneBot） | 2~3 周 | 只覆盖 Python | ✅ 中期 |
| **技能 DSL（声明式）** | 关键词/命令/HTTP/定时/工具调用类，约 80% 常见需求 | 1~2 周 | 复杂插件表达不了 | ✅ **首选** |
| WASM 通用 ABI（Extism） | 自研技能，跨语言 | 3~4 周 | 生态不配合、体积 +40MB | ⚠️ 可选，只服务自研 |
| 协议层标准化（OneBot 12 / Satori） | 消息与事件 | 1 周 | 生态绑定风险 | ✅ 低优先级 |

---

## 四、我们的设计建议：Arkstar Skill

### 4.1 形态

```yaml
# skills/daily-weather.skill.yaml
name: 每日天气
version: 1.0.0
description: 查询城市天气
author: arkstar
requires:                      # 声明需要宿主提供的能力（对齐 Extism 的能力清单思想）
  - http
  - llm

trigger:
  - type: regex               # regex | keyword | command | timer | llm_tool
    pattern: "^天气\\s*(?P<city>.+)$"
    scopes: [private, group]  # 私聊 / 群（群内默认需 @）
  - type: timer
    cron: "0 7 * * *"
    scopes: [group]

permissions:                  # 对齐小明的权限分层
  roles: [owner, admin, member]
  default_role: member
rate_limit: { per_user: 10, window: 60, strategy: queue }

action:
  type: http
  method: GET
  url: "https://api.example.com/weather"
  query: { city: "{{city}}" }
  timeout: 8

reply: "{{city}} 今天 {{weather}}，{{temp}}℃，{{hint}}"

on_error: "天气服务暂时不可用，稍后再试"
```

### 4.2 运行时位置

```
技能运行时放在宿主（Python），因为：
· 宿主已有 LLM / 发消息 / 图库 / 定时 / 权限 的基础设施
· 各框架只需要一个瘦适配器：消息进来 → 交给运行时 → 把回复发出去
· 运行时升级不影响框架，框架升级不影响技能
```

### 4.3 适配器约定（每框架 100~200 行）

```
输入：一条消息（平台无关结构）
输出：0..n 条回复或动作（平台无关结构）
要求：
· 只做协议转换，不实现业务
· 声明自己支持的能力（发图/引用/@/撤回/群管理）
· 不缓存消息、不做权限判断（全部交给运行时）
```

### 4.4 与 MCP 对齐

```
Skill 的 action 描述尽量贴合 MCP tool schema：
  name / description / inputSchema(JSON Schema) / handler
这样：
· 技能可以被 LLM 直接当工具调用
· 未来可导出成 MCP server，供外部 AI 客户端使用
```

---

## 五、分阶段计划

```
P0  docs/skills-spec.md          技能规范（本文档的 4.1~4.3）           1~2 天
P1  宿主持有技能运行时 + 控制台安装/编辑/启停                         1~2 周
P2  AstrBot 适配器（Python，验证技能在框架里可用）                    3~5 天
P3  NoneBot2 适配器（与 P2 共用大半代码）                            2~3 天
P4  Koishi / Trss-Yunzai 适配器（只吃 DSL，JS 侧 100 行内）           各 2~3 天
P5  （可选）统一 Python 插件运行时 + AstrBot API 兼容层               2~3 周
P6  （可选）Extism 作为自研复杂技能的执行层                          按需
```

---

## 六、风险与边界

### 6.1 许可证

```
· Extism：BSD-3-Clause        → 可借鉴、可嵌入，保留版权声明
· 小明：Apache-2.0             → 可借鉴、引用需保留声明
· Satori：以仓库为准           → 若接入需核对
· 原则：优先"抄规范/思路"，整体代码引入要先核对许可证
```

### 6.2 生态不配合

```
不要对外承诺"框架插件互通"。能承诺的只有：
  "用 Arkstar Skill 写的功能，在各框架里都能用"
```

### 6.3 安全

```
第三方技能 = 任意代码执行能力。必须：
· 声明能力清单（requires），未声明就拒绝
· 默认禁用网络/文件，按需放行
· 技能安装要有来源标识与签名（后续）
```

### 6.4 性能

```
多一层 RPC 有开销。手机端要求：
· 技能运行时与宿主同进程（不上独立服务）
· 单条消息处理目标 <50ms（不含 LLM/HTTP 自身耗时）
```

---

## 七、引用

- 小明（插件微服务化标准）：https://github.com/codethink-cn/xiaoming
- 小明前身（Mirai 生态实现）：https://github.com/Chuanwise/xiaoming-bot
- Extism（WASM 插件框架）：https://github.com/extism/extism
- OneBot 12 标准：https://12.onebot.dev/
- Satori（通用消息协议）：https://github.com/satorijs/satori
- Kritor（KarinJS 生态协议）：https://github.com/KarinJS/kritor
- Matterbridge（多平台互桥）：https://github.com/42wim/matterbridge
- Lightning（Go 跨平台 bot 框架）：https://github.com/williamhorning/lightning
- MCP（AI 工具标准）：https://modelcontextprotocol.io/
