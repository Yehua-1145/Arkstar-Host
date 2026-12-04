# 更新日志

> 只记录对使用者有感知的变化。更早的历史见 `git log`。
> 当前主线：**Arkstar Host 2.2.x**（内置 QQ 机器人的完整版）

## v2.2.126（2026-12-04）

### 新增「机器人接管」模式：内置机器人 / AstrBot 二选一

同一个 QQ 只能由一个机器人回消息，否则会双回复。现在控制台里可以一键切换：

```
控制 → 机器人接管
  当前模式：内置机器人接管 / AstrBot 接管
  按钮：内置机器人 ｜ AstrBot
```

实现方式：

- 模式写 `files/aibot/bot_mode.txt`（`builtin` 默认 / `astrbot`）
- 切到 AstrBot：立刻停掉内置 `qq_bot` 进程，前台服务监督循环**不再把它拉起**
- 切回内置：监督循环检测到进程缺失，自动重新启动 `qq_bot`（约 5~15 秒恢复）
- 状态接口 `/api/settings` 增加 `bot_mode` 字段，控制页进入时自动读取

### 实测

```
初始        bot_mode=builtin  qq_bot 进程=1  /api/qq bot=1
切 astrbot  bot_mode=astrbot  qq_bot 进程=0  bot=0（等 20 秒仍为 0，确认不会被拉起）
切 builtin  bot_mode=builtin  qq_bot 进程=1  bot=1（约 25 秒内恢复）
```

> 注意：切到 AstrBot 后，需要先在 AstrBot 面板里配好 QQ 接入（aiocqhttp 指向 127.0.0.1:3001）
> 并启动 AstrBot，QQ 消息才会有人回。

## v2.2.125（2026-12-04）

### 框架可以「跟随宿主模型」，不用重复填 Key

- 框架的 `console.json` 新增 `inherit_model` 映射（声明把宿主模型写进自己的哪个配置路径）
- 宿主在**安装完成**和**启动框架前**各同步一次：
  把 Arkstar 的 `model` / `base_url` / `api_key` 写入框架自己的配置文件
- `base_url` 自动去掉 `/chat/completions` 尾巴（各框架写法不同）
- 框架配置里 `arkstar.follow_host_model = false` 时跳过注入（用户可手动接管）
- AstrBot 已接入：控制台里「模型接口」组第一项就是「跟随宿主模型」开关，默认开

### 实测（AstrBot）

```
安装/启动后读它的 data/cmd_config.json：
  arkstar.follow_host_model = True
  provider_sources.0.base_url = https://api.deepseek.com   ← 宿主值（已去掉 /chat/completions）
  provider_sources.0.api_key  = 已设置                      ← 宿主 Key，无需在 AstrBot 里再填
  provider.0.model           = deepseek-chat                ← 宿主模型
启动：6185 监听，GET / → 200
```

## v2.2.123（2026-12-04）

### 新增「控制」页：状态 + 操作 + 框架集中在一页

原来的「状态」页升级成「控制」页，一页看全、一页操作完：

```
运行状态   服务 / QQ 在线 / 协议端 / 账号 / 端口 / 模式 / 系统通道 / 掉线次数
快捷操作   扫码·换码 ｜ 重启协议端 ｜ 测当前模型
框架       框架列表（AstrBot 等）：启动 / 停止 / 详情 / 设置（分组配置表单）
保活       唤醒锁 / 电池白名单 / 后台子进程数
模型       当前模型与可用状态
图库       图库统计与轮换
```

- 框架卡片从「设置」页移到控制页（设置页只保留配置类入口）
- 进入控制页会自动刷新框架列表与运行状态（2 秒轮询不变）

## v2.2.120（2026-12-04）

### 控制台可以直接改框架配置（替代框架自己的面板）

- 框架配置引擎升级：
  - 支持**分组表单**（`groups[]`：标题 + 说明 + 字段）
  - 支持**嵌套路径**：`provider_sources.0.api_key`、`platform_settings.rate_limit.count`
  - 新增 `textarea` 类型；`select` 支持 `{value,label}` 选项
  - schema 可来自框架包内的 **`console.json`**（跟着框架升级，不用改 manifest）
- AstrBot 框架包内置 `console.json`：模型接口 / 回复行为 / 限流与分段 / 白名单 四组，
  共 19 个字段，直接写 AstrBot 的 `data/cmd_config.json`
- 写入为"局部合并"：只改填了的项，其它配置保持不变；文件不存在会自动创建

### 实测

```
提交：{"platform_settings.rate_limit.count":45, ..., "provider.0.model":"deepseek-chat"}
结果：{"ok":true,"file":"data/cmd_config.json"}
回读：rate_limit.count=45 / wake_prefix=/ / model=deepseek-chat / 文件已创建
界面：设置 → 框架 → AstrBot → 设置，显示「写入 data/cmd_config.json」+ 分组表单
```

## v2.2.117（2026-12-04）

### AstrBot 框架在真机跑通（安装 → 启动 → 健康）

真机上把 AstrBot v4.26.7 完整装起来并启动，`6185` 返回 200，控制台显示「运行中 · 健康」。

过程中修掉 4 个真问题：

1. **proot 下 `cd` 后相对路径解析失败（ENOTDIR）**
   - 现象：`cd /opt/astrbot && uv pip install -r requirements-min.txt` 报
     `File not found` / `Not a directory`，但绝对路径 `ls /opt/astrbot/xxx` 正常
   - 原因：proot 的 cwd 是 guest 路径，内核 cwd 仍指向 host 路径，相对路径走错
   - 修：`Container` 支持 `proot -w <workdir>`；安装步骤改用绝对路径 + `-w`

2. **安装步骤日志不可见**
   - 以前 `c.run(..., null, binds)`，出错只能看 400 字错误尾巴
   - 现在把 ui 传进去，每一步的容器输出都进日志（排障成本大幅下降）

3. **安装不再依赖 proot bind**
   - 解包后先把 `root/` 复制到容器真实路径 `files/ubuntu/<workdir>`，步骤直接用真实路径跑
   - 绕开安装期 bind 的路径问题；运行期仍然保留 `root/` + `data/` 的挂载语义

4. **依赖安装从 uv 改为 pip**
   - uv 对 `--find-links` 目录报 ENOTDIR（相对路径解析问题）
   - 改为 `python3 -m pip install --break-system-packages -r /opt/astrbot/requirements-min.txt`
     + 单独装 `aiocqhttp` wheel，全绝对路径，稳定可复现

### 真机数据

```
安装：约 7~8 分钟（约 300 MB 依赖，走清华源），日志可见每一步
启动：约 80 秒后 6185 开始监听
健康：GET http://127.0.0.1:6185/ → 200（4122 字节页面）
控制台：AstrBot v4.26.7 · 运行中 · :6185 · 健康
内置 QQ 机器人同时在线，互不影响
```

## v2.2.98（2026-12-04）

### 模型上限可改，并且改完自动生效

- 设置 →「接入」卡片会显示**已保存**的步数上限 / Token 上限（以前这里永远显示 —）
- 设置 →「模型接入」里两个输入框改完自动保存
- 保存后 WebUI 主动重启 qq_bot 进程，由前台服务自动拉起 → 新参数立即生效
  （以前提示"重启机器人后生效"，但没有任何地方会去重启它）
- `qq_state.json` 新增 `applied_max_steps` / `applied_max_tokens`，
  用来准确判断"配置已改但还没生效"（界面显示「重启中生效」）

### 验证

```
POST /api/model {"max_steps":14,"max_tokens":2200}
→ {"ok":true,"changed":["max_tokens","max_steps"],
   "note":"已保存，机器人正在重启（1 个进程）以生效"}
约 1 分钟后 GET /api/model：
→ max_steps=14, max_tokens=2200,
  running_max_steps=14, running_max_tokens=2200, restart_required=false
设置页实测显示：步数上限 14 步 / Token 上限 2200 tokens
```

## v2.2.95（2026-12-04）

### 修复：私聊/群聊"发了消息没回"（三个静默失败）

- 私聊：`_claim_owner` 用了 `_json` 却没 import → NameError → 消息被静默丢弃
  - 补 `import json`；接管失败时也放行消息，不再丢
- 群聊白名单：`gid` 不在 `allowed_groups` 时静默 return（现在会写日志）
- 群 @ 检测：原来用配置里的 `bot_uin`（默认 0）拼 `[CQ:at,qq=0]` 去匹配
  - 改用事件自带的 `self_id`，且同时兼容 CQ 码与 array 消息格式

### 修复：协议端状态显示不准

- `webui.py` 里 `_nap_cache` / `_nap_cred` / `NAP_WEBUI_CFG` 三个名字从未定义
  - NapCat 状态探测每次抛异常被吞 → 界面长期显示 `unknown`
  - 现在 `/api/qq` 实测 `nap_state=online, nap_phase=ready`

### 修复：5 处未定义名字（由新的自检工具抓出）

- `qq_bot.py`：`_os_path`（拼错）、`_log`（应为 `log`）
- `agent.py`：`_endpoint`（应为 `_normalize_base`）
- `agent.py` / `console.py` / `qq_system.py`：同类路径拼写与 `_HOME_ROOT`

### 新增：协议端看门狗

- Java 侧每 60 秒探测 `127.0.0.1:3001`
- 连续 4 次不通（约 4 分钟）→ 自动执行与「启动协议端」相同的脚本自愈
- 冷启动前 4 分钟只观察不计数；单次故障最多自愈 3 轮；两次自愈间隔 ≥5 分钟
- 起因：12-04 凌晨 NapCat 崩了 4 小时 40 分，旧版本只会重连、不会重启

### 调整：重连退避

- 上限 300 秒 → 120 秒，且不再固定档位：实际等待 = 档位 × random(0.75~1.0)

### 新增：打包前自检 `tools/preflight.py`

- 7 项检查：python 未定义名字 / JS 语法 / javac / 密钥扫描 / assets 卫生 /
  源码与构建副本同步 / 版本号一致
- `build.ps1` 默认先跑自检，不通过拒绝打包

### 新增：`docs/engineering-rules.md`

- 把这一轮的翻车事故固化成工程规则（改完必跑自检、禁止静默 except 等）

## v2.2.53（2026-12-03）

### 改名与定位

- 项目与应用统一改名 **Arkstar Host**
- README 重写为"宿主"定位：不实现机器人逻辑，只负责让框架在低端手机上跑得动
- 新增 `docs/positioning-and-roadmap.md`（定位与路线）
- 新增 `docs/framework-spec.md`（框架接入规范 v1）

### 新增：框架宿主骨架

- `Frameworks.java`：框架包安装（`.fwpkg`/`.tar.gz`）、端口分配、后台启动、健康探测、停止
- 桥方法：`frameworksList / frameworkInstall / frameworkStart / frameworkStop / frameworkStatus`
- 内置 `demo` 框架包（验证宿主链路）与 `astrbot` 骨架 manifest
- 调试入口：`am start ... --es fw "install:demo"`（install/start/stop/status/list）

### 修复：二维码过期后不出新码

- 扫码弹层改为状态机：`expired` / `down` 时自动重启协议端并重新出码
- 一次会话最多自动换码 3 次（间隔 ≥25 秒），用尽后提示手动重试
- 换码过程中保留上一张图，不再出现空白区

### 新增：邮件通知配置入口

- 设置页新增「邮件通知」卡片：SMTP 服务器、端口、账号、密码、收件人、SSL
- 支持「保存」与「发送测试邮件」；密码只回显「已设置」，接口不回传明文
- 配置写入 `config.json` 的 `alert_email`，与既有掉线通知兼容

### 新增：保活自检

- 前台服务持有 `PARTIAL_WAKE_LOCK`，服务销毁时释放
- 状态页新增「保活」卡片：唤醒锁、电池白名单、后台子进程数 / 上限
- 子进程接近 phantom process 上限时标黄提示

### 安全：抓图模块不再明文入库

- `aibot/prefetch.py` 改为加载器，实现放在加密的 `prefetch.bin`
- 明文源码存 `private/`（不在仓库），打包前用 `tools/inject_prefetch.py` 注入
- 仓库全文不再出现相关站点域名（文档/依赖清单同步清理）

### 修复

- 重启协议端的重入保护会卡死（busy 永不复位），导致"协议端起不来"
- `RuntimeManager` 的程序文件白名单缺 `prefetch.bin`、`a11y_backend.py`，设备上启动即报错
- `AndroidManifest.xml` 被非 UTF-8 写入破坏（中文注释乱码 → aapt2 失败）

## v2.2.3x（2026-12-03）

### 新增：外部运行器（root / Shizuku 检测）

- 有 root 时容器可脱离 App 子进程启动，App 被冻结也不掉线
- 无 root 时自动回退 App 内启动，并在日志里说明

### 新增：无障碍兜底通道

- `aibot/a11y_backend.py` + `/api/a11y`、`/api/a11y_send`
- 容器不可用时仍能通过无障碍主动发送消息（仅发送，不含接收）

### 重构：一键准备搬到原生侧

- 准备流程（容器 → QQ → NapCat → 启动协议端）原来写在页面 JS 里，切页即中断
- 改为 `PrepareAllRunner` 在后台线程执行，页面只显示阶段与进度

## v2.2.2x（2026-12-02）

### 新增：三步引导 + 双进度条

- 第一步：填 QQ 号 + 选 `.deb` + 一键准备（卡片内独立准备进度）
- 第二步：权限自动申请（无障碍 / 电池白名单）
- 第三步：启动控制台
- 顶部进度条按步骤推进，卡片内进度条跟随准备阶段；均为非线性缓动

### 修复：容器状态与实际不符

- 之前每次刷新都真跑一次 proot 探测，容器一忙就超时 → UI 显示"未创建"
- 改为创建成功写标记文件，UI 只读标记 + 关键文件存在；老容器自动补标记

## v2.2.1x（2026-12-02）

### 修复：服务起不来

- 旧逻辑要求 `config.json` 里已有 `api_key` 才启动服务，全新安装永远不启动
- 改为启动时无条件拉起运行时与服务

### 新增：内置运行时 + 离线 rootfs

- 首次安装不联网：Python 运行时与 Ubuntu rootfs 都在 APK 内
- 纯 Java 解 tar（自己处理符号链接），不依赖系统 tar 的行为差异

## v1.1.x（历史）

早期 Termux 方案（v1.1）保留在 `deploy/` 下，可回滚使用。
