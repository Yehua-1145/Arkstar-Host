# 框架接入规范（Framework Manifest v1）

> 目标：让 Arkstar 成为"宿主"，AstrBot 等框架以**包**的形式装进来，不改框架代码。
> 一个框架 = 一个 tar.gz + 一个 `manifest.json`。

## 目录约定

```
files/frameworks/<id>/            安装后的框架目录
  manifest.json                   框架描述（只读，安装时写入）
  root/                           框架自己的文件（解包内容）
  data/                           框架的运行数据（持久化，升级不动）
  logs/                           框架日志（stdout/stderr 落到 logs/run.log）
  .state.json                     宿主维护的运行状态（pid、端口、启动时间）
```

## manifest.json

```json
{
  "id": "astrbot",
  "name": "AstrBot",
  "version": "3.5.x",
  "kind": "python",

  "install": {
    "steps": [
      { "run": "dpkg -i /tmp/pkg.deb || true", "timeout": 600 },
      { "run": "python3 -m pip install -r /opt/astrbot/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple", "timeout": 1800 }
    ]
  },

  "run": {
    "workdir": "/opt/astrbot",
    "cmd": "python3 main.py",
    "env": { "ASTRBOT_PORT": "${PORT}" }
  },

  "ports": [
    { "name": "webui", "default": 6185, "probe": "/" }
  ],

  "health": {
    "type": "http",
    "port": "webui",
    "path": "/",
    "expect": 200,
    "interval": 10,
    "timeout": 3
  },

  "requires": {
    "rootfs": "ubuntu-22.04",
    "memory_mb": 512,
    "disk_mb": 900
  },

  "tools": ["grab_image", "send_qq", "device_status"]
}
```

### 字段说明

| 字段 | 说明 |
|---|---|
| `id` | 唯一标识，目录名，`[a-z0-9_-]` |
| `kind` | `python` / `binary` / `node`，只用于展示和依赖提示 |
| `install.steps[].run` | 在容器里执行的 shell 命令（宿主负责 `cd workdir` 与 `set -e` 之外的容错） |
| `run.cmd` | 常驻启动命令；`${PORT}` 会被替换成分配到的端口 |
| `ports[]` | 需要占用的端口；`default` 冲突时宿主改分配 |
| `health` | 存活判定；`http` 探测失败 N 次认为不健康 |
| `tools` | 该框架允许调用宿主的哪些内置能力（白名单，见下） |
| `requires` | 资源提示，用于低端机给出"可能装不下"的警告 |

## 宿主内置能力（给框架共享）

框架通过 **本机 HTTP** 调用，无需 import 我们的代码。所有接口需 `token`（与 WebUI 同一个 token），并受 manifest 的 `tools` 白名单限制。

| 能力 | 接口 | 说明 |
|---|---|---|
| 抓图 | `GET /api/tools/grab?kind=safe\|r18&n=5` | 返回图片路径数组（手机相册里可见） |
| 发消息 | `POST /api/tools/send_qq?to=<uin>&text=` | 走当前登录的协议端或无障碍兜底 |
| 设备状态 | `GET /api/tools/device` | 电量、温度、内存、网络、充电状态 |
| 截图 | `GET /api/tools/screenshot` | 当前屏幕 PNG |
| 图片轮换 | `POST /api/tools/rotate` | 触发一次图库轮换 |

约定：
- 返回统一 `{"ok":bool,"data":...,"err":""}`
- 大文件（图/截图）走 `Content-Type: image/png` 直接返回字节
- 框架侧只用 `requests` + token 即可接入，不依赖宿主内部实现

## 端口分配策略（低端机重要）

```
8080  宿主 WebUI（固定）
6099  NapCat WebUI（固定）
3001  OneBot ws（固定）
6185+ 框架端口，按 manifest 声明顺序分配，冲突则 +1 递推
```

分配结果写进 `.state.json`，重启后复用，避免框架配置漂移。

## 生命周期

```
安装：解包 → 写 manifest → 执行 install.steps → 标记 installed
启动：检查端口 → 分配 → 生成 .state.json → 后台启动 run.cmd → 健康探测
停止：按 .state.json 里的 pid 组 kill → 清理 state
升级：保留 data/，替换 root/
卸载：保留 data/（除非用户勾选删除）
```

## 扩展包（extras）：先能跑，功能按需装

低端机装不动"全量依赖"，所以框架的 manifest 支持把**非刚需功能拆成扩展包**。
基础安装只保证「能启动 + WebUI 能开 + 主通道能连」，其它功能用户按需点装。

```json
"extras": [
  {
    "id": "voice",
    "name": "语音与 TTS",
    "desc": "把文字回复转语音，需要 ffmpeg 与语音合成依赖",
    "size_mb": 180,
    "requires_net": true,
    "steps": [
      { "run": "apt-get install -y -qq ffmpeg", "timeout": 900 },
      { "run": "/usr/local/bin/uv pip install --python /usr/bin/python3 --break-system-packages -e '.[voice]'", "timeout": 1200 }
    ],
    "verify": { "run": "python3 -c \"import edge_tts\"", "timeout": 60 }
  },
  {
    "id": "memory",
    "name": "长期记忆（向量检索）",
    "size_mb": 90,
    "steps": [ { "run": "...faiss...", "timeout": 1200 } ]
  }
]
```

字段约定：

| 字段 | 说明 |
|---|---|
| `id` | 扩展标识，`[a-z0-9_-]` |
| `name` / `desc` | 控制台显示用 |
| `size_mb` | 预估体积，装前提示用户（低端机存储紧张） |
| `requires_net` | 是否需要联网，`false` 表示只用包内资源 |
| `steps[]` | 与 `install.steps` 同格式，逐步执行，任一步失败即中止 |
| `verify.run` | 装完自检，返回码 0 视为成功 |

行为约定：

```
· 扩展包状态记在 .state.json 的 extras: {"voice": {"installed": true, "at": 时间戳}}
· 默认基础安装不跑任何 extras
· 扩展装失败：只回滚该扩展的标记，不影响框架本身运行
· 卸载框架时，extras 一并清理；data/ 按原规则保留
· 控制台里以"可选功能"列表呈现：名称 + 体积 + 是否需要联网 + 安装/卸载
```

对外表述（给用户看的）：

```
这不叫"阉割版"，叫"按需装"：
  基础版 15 分钟能跑起来，语音/生图/记忆这些想要再点一下装
  装机小的好处是老机型真能跑起来，而不是卡在装依赖那一步
```

## 控制台配置（用 Arkstar 控制台替代框架自己的面板）

目标：用户只需要在 Arkstar 控制台里改配置，不需要跳到框架自己的 WebUI。

### 配置结构从哪里来（二选一，后者优先）

```
1. manifest.json 里的 config 节（框架可自带的骨架）
2. 框架包根目录的 console.json（推荐：跟着框架包升级，不用改 manifest）
```

`console.json` 示例：

```json
{
  "file": "data/cmd_config.json",
  "groups": [
    {
      "title": "模型接口",
      "help": "改完保存，重启框架生效。",
      "fields": [
        {"key": "provider_sources.0.base_url", "label": "接口地址", "type": "text",
         "default": "https://api.deepseek.com"},
        {"key": "provider_sources.0.api_key", "label": "API Key",
         "type": "password", "help": "留空表示不修改"},
        {"key": "provider.0.model", "label": "模型名",
         "type": "select", "options": ["deepseek-chat", "qwen-plus"]},
        {"key": "platform_settings.rate_limit.count", "label": "限流条数",
         "type": "number", "default": 30}
      ]
    }
  ]
}
```

### 字段说明

| 字段 | 说明 |
|------|------|
| `file` | 配置文件路径，相对框架目录（如 `data/cmd_config.json`）；运行期 `data/` 会挂到 `run.workdir/data` |
| `groups[]` | 分组（页面上分节显示）。也兼容不分组的 `fields[]` |
| `groups[].title` / `help` | 分组标题 / 说明 |
| `fields[].key` | 配置路径，支持嵌套与数组下标：`a.b.c`、`provider_sources.0.api_key` |
| `fields[].type` | `text` / `number` / `switch` / `select` / `password` / `textarea` |
| `fields[].default` | 配置文件里没有该项时的默认值 |
| `fields[].help` | 字段下方的说明 |
| `fields[].options` | `select` 的选项：字符串数组，或 `{"value","label"}` 数组 |

### 行为约定

```
· 读：按路径从 file 里取；没有就用 default；password 只返回"是否已设置"
· 写：只接受 schema 里声明过的字段，按路径写回 file（缺的中间层自动创建）
· 写完提示"重启框架生效"，控制台提供「停止 / 启动」按钮
· file 不存在时保存会自动创建（首次使用常见）
```

### 怎么做到"替代所有框架的控制台"

```
1. 框架包根目录放一份 console.json，把常用配置按分组列出来（key 用框架真实配置路径）
2. 控制台渲染统一表单，读/写由宿主完成，框架自身不需要改代码
3. 未被 schema 覆盖的高级项，仍然保留「打开」按钮跳框架自己的 WebUI 兜底
```

## 最低验收标准（接一个新框架时）

1. 一台 3 GB 内存的老机，装完能启动，WebUI 能打开
2. 断电/杀进程后，宿主能自动拉起（最多 3 次退避）
3. 日志在宿主的"日志"页可看，不必进容器
4. 卸载后磁盘干净（不留 rootfs 之外的垃圾）

## 能力桥接入（第三方框架）
> 协议全文见 [capability-bridge.md](capability-bridge.md)。语言不限：Koishi（JS）已验证，AstrBot / NoneBot2 按同一协议接。
三步接入：
```
1. 打 .fwpkg：框架 + 桥插件按本规范打包，不改框架代码
2. 写能力桥：启动时 POST 宿主 /api/cap/register 上报能力（带 endpoint）；框架内起本地 HTTP
   收 POST /cap/dispatch -> 注入消息管线（模拟一条消息）-> 拦截回复 -> 返回 {"reply":"..."}；
   退出时 POST /api/cap/unregister
3. 可选 console.json：把框架常用配置列给 Arkstar 控制台，用户不用跳框架 WebUI
```
最小骨架（Python）：

```python
HOST = "http://127.0.0.1:8080"; TOKEN = "<webui token>"
CAP = {"id": "astrbot:dispatch", "name": "dispatch", "kind": "tool",
       "accepts": ["text"], "returns": ["text"], "needs": []}
def register(endpoint):
    post(HOST + "/api/cap/register?token=" + TOKEN,
         {"framework": "astrbot", "caps": [CAP], "endpoint": endpoint})
def on_dispatch(req):                     # POST /cap/dispatch
    return {"reply": run_in_framework(req["text"], req["user_id"]) or ""}
```
最小骨架（JS / Koishi）：

```js
const HOST = 'http://127.0.0.1:8080'
ctx.on('ready', () => http.post(HOST + '/api/cap/register?token=' + TOKEN, {
  framework: 'koishi', endpoint: 'http://127.0.0.1:6197/cap/dispatch',
  caps: [{ id: 'koishi:dispatch', name: 'dispatch', kind: 'tool' }] }))
ctx.router.post('/cap/dispatch', async (c) => {
  c.body = { reply: await dispatchToCommands(c.request.body) || '' } })
```
注意事项：

```
· v0 只做文本进出；图片/语音/群管理类能力在 needs 标注，宿主会直接跳过
· 宿主导入 8s 超时；启动注册、退出注销；注册失败不影响框架自身启动
· 桥失败必须返回结构化 JSON（{"reply":""} 或 {"ok":false,"error":"..."}），不能抛异常
· 桥只走能力协议，不执行宿主命令、不读写宿主文件；endpoint 可给 host 或 host/cap/dispatch
```
