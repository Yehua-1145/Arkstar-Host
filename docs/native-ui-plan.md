# 原生 UI 重写方案（v1.2）

目标：在 `javac + d8 + aapt2`、无 Gradle/AAR/第三方库前提下，用 Android 原生 View
重写控制台；WebView 经典界面保留，通过设置页开关并行切换。

## 页面清单与优先级
- P1：对话（消息流+输入）、控制（状态+框架卡片）、设置（模型/Token/界面模式）。
- P2：市场、插件管理、框架配置表单；先内嵌现有 WebView 页面，原生只做壳。
- 首版只做骨架与入口，不改现有 WebView 主界面。

## 导航结构
底部 4 tab：对话 / 控制 / 市场 / 设置（`NativeMainActivity`）。
- 对话：M2 接 `/api/agent/chat` 与运行状态；列表用 RecyclerView。
- 控制：M3 框架卡片，直接调用 MainActivity 的 `frameworkStart/stop/status/list`。
- 市场：M5 先 `WebView` 内嵌现有市场页，后续再原生化。
- 设置：M4 模型/Token/界面模式；按钮「返回经典界面」finish。

## 数据层
- `NativeApi.java`：`HttpURLConnection`，GET/POST JSON；base `http://127.0.0.1:8080`；
  token 从环境变量 / `files/aibot/webui_token.txt` 读取，追加 `?token=`；超时 8s/20s。
- 所有网络/框架操作在后台线程；回调切主线程更新 View，禁止主线程 IO。
- 统一错误对象：`{ok,error,data}`，页面只显示可读尾段。

## 状态刷新
- 控制页 5s 轮询 `frameworkStatus`/`/api/status`；页面不可见时暂停。
- 对话页事件驱动（发送后刷新），另 10s 轻量状态；不做复杂动画。
- 设置页保存后立即回读一次，失败保留旧值并提示。

## 与 WebView 的分工 / 切换
- 经典模式：现有 `MainActivity` + WebView 控制台，保持默认。
- 原生(测试)：设置页「试用原生界面（测试）」→ `Android.openNativeUi()` 启动
  `NativeMainActivity`，作为独立 Activity，不影响原 WebView 状态。
- 后续在设置里持久化 `ui.mode=classic|native`，启动时选择入口；本阶段仅手动入口。

## 里程碑
- M1：骨架可切换（本次）：4 tab 占位、深色配色、NativeApi 最小客户端。
- M2：对话 + 状态（RecyclerView 消息列表、发送、错误重试）。
- M3：控制页卡片（框架列表/启停/详情，复用现有 Bridge）。
- M4：设置页（模型、Token、界面模式持久化、返回经典）。
- M5：市场/插件/配置表单先内嵌 WebView，再逐个原生替换。

## 风险
- token 获取：首启 webui 未生成 token 时 API 401；需空态提示并重试。
- 框架操作线程：Bridge 方法可能阻塞（安装/启动），必须后台线程，防 ANR。
- 列表性能：RecyclerView 固定 ViewHolder、避免每帧刷新；4GB 设备不加载大图。
- 字体/深色主题：原生 View 与 WebView 色差；统一 #0f1419 背景、#2ad4a6 主色。
- 双入口状态：经典/原生同时打开时，以服务端状态为准，不各自缓存 running。
