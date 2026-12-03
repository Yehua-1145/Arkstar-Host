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

## 最低验收标准（接一个新框架时）

1. 一台 3 GB 内存的老机，装完能启动，WebUI 能打开
2. 断电/杀进程后，宿主能自动拉起（最多 3 次退避）
3. 日志在宿主的"日志"页可看，不必进容器
4. 卸载后磁盘干净（不留 rootfs 之外的垃圾）
