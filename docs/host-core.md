# 跨端宿主核心（Host Core）架构说明

> 目标：把 Arkstar 在手机端已跑通的「宿主 + .fwpkg 框架包」思路，变成一套
> **同一份宿主核心、多端实现外壳** 的架构，第一个落地端是 Linux / Docker（PC / NAS），
> 之后复用到 Windows，再把通用语义回灌 Android。
>
> 本文对应本版代码：`D:\buildtest\desktop_host\`（`host_core.py` / `run_host.py` /
> `host_bridge.js` / `Dockerfile` / `docker-compose.yml`），Android 侧参考实现：
> `apk_src_v2/src/com/botagent/Frameworks.java`。

## 1. 分层

```
┌───────────────────────────── 前端（共享） ─────────────────────────────┐
│ console.html  —— APK 与桌面端同一份文件，一行不改                      │
│   手机端：Android WebView + Java 桥（同步）                            │
│   桌面端：浏览器       + host_bridge.js（同步 XHR → /api/bridge）      │
└────────────────────────────────┬───────────────────────────────────────┘
                                 │ HTTP（token）
┌────────────────────────────────▼───────────────────────────────────────┐
│ 端外壳 run_host.py（本版 Linux/Docker；Windows 换启动方式即可）        │
│   · 控制台静态页 + 登录/token                                          │
│   · 手机端同名 API 的兼容层（/api/qq /api/settings /api/model …）      │
│   · 框架 API + 桌面桥（/api/frameworks、/api/framework/*、/api/bridge）│
│   · 宿主配置 data/host.json、模型代理、SSE 对话                        │
└────────────────────────────────┬───────────────────────────────────────┘
                                 │ 纯 Python，无平台 UI/Android 依赖
┌────────────────────────────────▼───────────────────────────────────────┐
│ 核心 host_core.py（共享，跨平台）                                      │
│   安装 / 启动 / 健康 / 停止 / 状态 / 配置 / inherit_model / 日志        │
└────────────────────────────────┬───────────────────────────────────────┘
                                 │ 3 个平台适配点
┌────────────────────────────────▼───────────────────────────────────────┐
│ Platform：shell 解析 / 进程组与信号 / workdir 与 data 持久化           │
│   POSIX：/bin/sh、start_new_session + killpg、/opt/<id> + symlink      │
│   Windows（二期）：pwsh|cmd、CREATE_NEW_PROCESS_GROUP + taskkill /T    │
└────────────────────────────────────────────────────────────────────────┘
```

设计原则：

1. **框架包（.fwpkg + manifest.json）是唯一契约**，不 import 框架代码、不改框架源码；
2. **核心不出现 `if 平台 == ...` 的业务分支**，平台差异只收敛到 shell / 进程 / 路径三处；
3. **状态全部落盘**（`.state.json`），宿主重启后能自愈，不依赖内存；
4. 前端不感知平台：手机端走 Java 桥、桌面端走 HTTP 桥，接口方法名与返回值保持不变。

## 2. 共享的部分（Android 与桌面同一套语义）

| 领域 | 约定 | 本版实现 |
|---|---|---|
| 目录布局 | `frameworks/<id>/{manifest.json, root/, data/, logs/, .state.json}` | ✅ 与 Frameworks.java 一致 |
| 生命周期 | 安装 → 启动 → 健康 → 停止；`installed` 由 manifest 是否存在推导 | ✅ |
| 端口分配 | 按 manifest.ports 顺序；复用旧端口；冲突从 default 起 +1，最多 +50 | ✅ |
| 健康探测 | `http`（expect/超时）或 `port`；未声明 = 进程活着即健康 | ✅ |
| 状态字段 | `status/pid/port/ports/startedAt/lastError`；running 但 pid 死 → 自愈 | ✅ |
| 安装步骤 | `install.steps[]`，`run` + `timeout`；任一步失败带日志尾部 | ✅ |
| 配置 schema | `console.json`（优先）或 `manifest.config`；groups/fields | ✅ |
| 配置路径 | `a.b.0.c` 嵌套 + 数组下标；中间层自动创建；password 只回 `__set__` | ✅ |
| 空密码 | 保存时视为「不修改」 | ✅ |
| 模型继承 | `inherit_model{base_url,api_key,model}` → 框架配置路径；`arkstar.follow_host_model=false` 可关 | ✅ |
| 端口/配置安全 | id 白名单 `[a-z0-9_-]`、config.file 不得绝对路径/`..`、workdir 不得 `..` | ✅ |
| 日志 | `logs/install.log`、`logs/run.log`；错误 lastError 带日志尾部 | ✅ |
| 控制台 API 形状 | `/api/qq`、`/api/model`、`/api/settings`… 返回结构与手机端兼容 | ✅ 桌面兼容实现 |

## 3. 平台实现的部分（host_core 的三个适配点）

### 3.1 shell：`sh | pwsh | cmd`（默认 sh）

- 安装步骤（`install.steps[]`）与启动命令（`run`）都支持可选 `shell` 字段；
- **默认 `sh`**：Linux/Docker 用 `/bin/sh -c`；Windows 需要 PATH 里有 `sh`
  （Git Bash / MSYS / WSL），否则该步骤要显式声明 `shell: pwsh` 或 `cmd`；
- `pwsh` → `pwsh -NoProfile -NonInteractive -Command`（Windows 回退 `powershell.exe`）；
- `cmd` → `cmd.exe /d /s /c`（仅 Windows）；
- 字段是**向后兼容新增**：Android 端 Frameworks.java 读 manifest 时忽略 `shell`，
  仍走 `/bin/sh`，老包行为不变。

### 3.2 进程与信号：脱离父进程 + 收干净子进程

- POSIX：`subprocess.Popen(..., start_new_session=True)`，记录 pgid；停止时先
  `killpg(SIGTERM)`，超时再 `SIGKILL`；安装步骤超时也按进程组杀；
- Windows：`CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW`，停止用
  `taskkill /T /F /PID`；
- pid 落两份：`.state.json` 里的 `pid/pgid` + `run.pid` 文本文件；
  兜底再扫 `.state.json` 里的端口，Linux 用 `/proc/net/tcp` + `/proc/<pid>/fd`
  反查监听进程，Windows 用 `netstat -ano`。

### 3.3 workdir 与 data 持久化

- manifest 的 `run.workdir` 是**逻辑绝对路径**（如 `/opt/nonebot2`），这是框架包
  内部的约定；Linux 宿主直接把它铺到真实根文件系统（Docker 容器隔离，安全）：
  `root/` 内容复制到 workdir，`workdir/data` 符号链接到 `frameworks/<id>/data`；
- 包内自带的 `data/` 视为**初始数据**：第一次安装时合并进持久 `data/`，之后不再覆盖；
- 宿主限制 workdir 前缀（默认 `/opt,/app,/srv,/data`，`ARKSTAR_WORKDIR_PREFIXES`
  可放宽），避免框架包写坏宿主目录；
- Windows 第二期：不允许直接铺 `C:\opt\...`。计划两种运行方式：
  1) 框架仍跑在 WSL2 / Docker 里，`host_core` 通过 Linux 路径执行（推荐）；
  2) 原生 Windows 运行时给 manifest 增加 `path_map`（逻辑 `/opt/<id>` ↔
     本地 `%PROGRAMDATA%\Arkstar\frameworks\<id>\root`），run/install 命令在
     执行前做路径替换。

## 4. manifest 跨平台约定（Framework Manifest v1 补充）

现有 v1 字段（见 `framework-spec.md`）全部保留；本版新增：

```json
{
  "install": {
    "steps": [
      { "run": "python3 -m pip install -r requirements.txt", "timeout": 1800 },
      { "run": "pwsh -File setup.ps1", "shell": "pwsh", "timeout": 300 },
      { "run": "install.bat", "shell": "cmd", "timeout": 300 }
    ]
  },
  "run": {
    "workdir": "/opt/nonebot2",
    "cmd": "/usr/bin/python3 bot.py",
    "shell": "sh",
    "env": { "PORT": "${PORT}" }
  }
}
```

约定：

| 字段 | 跨平台约定 |
|---|---|
| `install.steps[].run` | 优先写**与 shell 无关**的命令（`python3 -m pip`、`sh script.sh`）；平台专属命令用 `shell` 指明 |
| `install.steps[].shell` | 新增，可选 `sh|pwsh|cmd`，默认 `sh`；旧端忽略此字段 |
| `install.steps[].cwd/env` | 可选扩展（本版支持）；不写默认在 `run.workdir` |
| `run.workdir` | 逻辑绝对路径；Linux 直接使用，Windows 需容器/WSL 或 `path_map` |
| `run.cmd` | 可含 `${PORT}`；建议用绝对解释器路径（`/usr/bin/python3`）避免 PATH 差异 |
| `run.shell` | 可选，默认 `sh`；同一框架要在多端启动时，建议命令本身不依赖 shell 语法 |
| `ports[]` / `health` | 纯声明，跨平台一致 |
| `config` / `console.json` | 纯声明，跨平台一致；`file` 相对框架目录，禁止绝对路径/`..` |
| `inherit_model` | 跨平台一致：`{base_url,api_key,model}` 三个映射路径 |
| `requires.rootfs` | 只用于提示；Linux 宿主用 `ubuntu:24.04` 对齐手机端 rootfs |
| 包内 `data/` | 只作为初始数据；运行时数据必须写 `workdir/data`（宿主保证持久） |
| 禁止 | 包内脚本写死手机路径（`/sdcard`、`/data/data/com.termux`）、依赖 adb/rootfs 外工具 |

平台差异处理顺序：**先靠声明式字段（shell/path_map）解决，不鼓励在包内写
`uname` 分支**；确实需要时，在 manifest 里给每端各写一条 `steps`，由宿主按
适用平台执行（第二期加 `platforms` 过滤字段，v1 暂不引入，避免破坏旧端）。

## 5. 生命周期与失败语义

```
install:
  status=installing
  → 解包 root/（tar/zip，路径穿越过滤）
  → 写 manifest（包内优先 > 侧车 > 旧）
  → 合并包内 data/ → 持久 data/
  → 铺 workdir（root → /opt/<id>，data 符号链接）
  → 逐步执行 install.steps[]（超时→杀进程组；失败→status=error + lastError 尾部）
  → 注入 inherit_model
  → status=stopped

start:
  → 校验 manifest/run.cmd/workdir
  → 分配端口（复用旧值）
  → 构造 env（run.env + ${PORT} 等占位符替换 + ARKSTAR_* 宿主信息）
  → Popen(workdir, env) 脱离父进程；写 .state.json + run.pid
  → 后台线程监控进程退出（异常→status=error + 日志尾部）
  → 轮询 health 直到超时（默认 60s，ARKSTAR_HEALTH_WAIT 可调）

stop:
  → kill 进程组 → 等 → SIGKILL → 兜底按端口找监听进程 → 清 state/pid → status=stopped
```

状态机：`installing → stopped/error`，`stopped/error → running`，`running → stopped/error`。
`status` 查询时会自愈「状态写着 running 但进程已死」并在 `lastError` 里带日志尾部。

## 6. 控制台契约（桌面端新增）

桌面端没有 Java 桥，`run_host.py` 在服务 `console.html` 时只做一件事：
在 `<head>` 注入 `host_bridge.js`。该文件实现同名 `window.Android` 方法
（`webToken/runPort/frameworksList/frameworkStatus/frameworkStart/frameworkStop/
frameworkInstall/frameworkConfigSchema/Get/Set/keepAliveStatus/perfSnapshot/
restartProtocol/openFramework`），内部用**同步 XHR** 调 `POST /api/bridge`，
与 Android Java 桥的「同步阻塞」语义一致，所以 `console.html` 零改动。

新增 HTTP API：

```
GET  /api/host
GET  /api/frameworks
GET  /api/framework/status?id=
POST /api/framework/install|start|stop   {"id": "..."}   （同步等待结果）
GET  /api/framework/config/schema?id=
GET  /api/framework/config/get?id=
POST /api/framework/config/set           {"id":"...","values":{...}}
GET  /api/framework/log?id=&kind=run|install&lines=
POST /api/bridge                         桌面桥（同步 XHR 专用）
```

桥里的 install/start 走后台线程并把状态写进 `.state.json`，避免同步 XHR 卡住
浏览器数分钟；控制台 8 秒轮询会自动看到 `installing → stopped`。

## 7. 里程碑

### M1 Linux / Docker（本版，已完成）

- `host_core.py` + `run_host.py` + Dockerfile/compose + README；
- 真实验证：镜像构建 → 容器启动 → 控制台 200 → 装 nonebot2（Python）→
  启动 → 健康 200 → 连接到 127.0.0.1:3001 的 OneBot ws 桩（详见 README 验证记录）；
- 已知边界：NapCat 外部提供、不内置机器人、图库/扫码/备份等手机能力未搬。

### M2 Windows（复用同一份 core）

需要补的（预判）：

1. **路径映射**：manifest 的 `/opt/<id>` 在 Windows 落到
   `%PROGRAMDATA%\Arkstar\frameworks\<id>\root`（`path_map`/WSL2 二选一），
   并把 install/run 命令里的绝对路径做替换；
2. **shell 适配**：默认 `sh` 在 Windows 需要 Git Bash/WSL；给 PowerShell/cmd
   写包的 manifest 用 `shell: pwsh|cmd`，并补 `path_map` 后处理 `\` 路径；
3. **进程/服务**：用 `CREATE_NEW_PROCESS_GROUP + taskkill /T`（已实现）；
   开机自启/服务化（Windows Service / 计划任务）、日志轮转、防火墙端口放行；
4. **前端桥验证**：桌面浏览器同步 XHR 已验证可用；若以后用 WebView2 壳，
   `host_bridge.js` 可原样复用。

### M3 回灌 Android

1. 把 `host_core` 里与平台无关的语义（manifest 校验、端口策略、config 路径
   `a.b.0.c`、password/`__set__`、inherit_model、状态机/lastError 策略）
   作为**行为基线**，在 Java `Frameworks.java` 上补测试对齐；
2. manifest 新增字段（`shell`、`cwd/env`）在 Java 端要么忽略（默认 sh），
   要么按 rootfs 内 `/bin/sh` 落实；
3. 桌面端新增的 `GET /api/frameworks`、`/api/framework/status` 等 HTTP 形状，
   以后可作为「Android 也能被浏览器/其他端管理」的统一入口；
4. 最终形成：`manifest.json + console.json` 一份包，Android(Java 核心)/Linux(Python 核心)
   /Windows(Python 核心) 三端同语义。

## 8. 验证记录（M1）

| 项 | 结果 |
|---|---|
| 镜像 | `arkstar-host:linux-v1`，234 MB（ubuntu:24.04 + python3.12 + pip + curl + tini），镜像层 58.1 MB |
| 容器启动 | `docker compose up -d` → `/healthz` 200 约 0.8s；`docker restart` 后 0.33s |
| 控制台 | 无 token → 登录页 200；带 token → console.html 200（140,461 字节，注入 `host_bridge.js`） |
| 鉴权 | 非回环无 token 调 `/api/host` → 403；`X-Token` 正确 → 200 |
| 安装 nonebot2 | `POST /api/framework/install` 成功，install.log 两步 rc=0，用时 18.5s（clean 容器首装），inherit_model 注入 2 项 |
| 启动/健康 | `POST /api/framework/start` 2.1s 返回 running+healthy，8 秒后状态稳定；框架 6187 端口 `GET /` 200 |
| OneBot 3001 | 框架进程日志 `OneBot V11 | Bot 10000 connected`，`tools/ws3001_stub.py` 记录 `client connected` |
| 配置 | 嵌套 key 写入、password 只回 `__set__`、空密码不修改 均验证通过 |
| 停止 | `POST /api/framework/stop` → stopped，端口/进程即清；`docker stop` 0.5s 优雅停止框架后退出 |

## 9. 已知限制（M1）

- 不内置 NapCat / 内置机器人；`/api/qq` 是宿主视角的聚合状态（探测 3001 + 框架运行数）；
- 不实现框架 `extras`（按需扩展包）、任务调度、备份恢复、热更新；
- 扫码登录、图库、无障碍发送、root、手机性能采样等接口返回「不支持」占位；
- 桌面宿主没有兜底模型链，模型对话是 OpenAI 兼容单链路 + 内存内短期上下文；
- nonebot2 包的 `requirements-min.txt` 缺 `websockets`，本版由宿主基础镜像预装
  （没有改 `assets/frameworks` 里的包，Android 资产保持原样）；
- 只验证了 nonebot2（Python/最轻）；astrbot/koishi/yunzai 依赖更重、需各自安装脚本
  联网，本期未逐一验证。
