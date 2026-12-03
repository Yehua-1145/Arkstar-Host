# v2 控制台 / 运行时的踩坑与约定（2026-12）

> 面向审查：这里记录近期改动的原因、修法和必须遵守的约定。
> 改动都在 `源码/aibot/`（Python）与 `源码/apk_src_v2/src/`（Java），APK 版本 2.0.21。

---

## 一、装 APK 会覆盖热修的 Python

**现象**：装完 APK，之前热修好的 `webui.py` 又变成旧行为（端口显示空、二维码接口 501 等）。

**原因**：

```
App 启动（或版本变化）时，RuntimeManager.copyAibot() 会把
APK 内置的 assets/aibot/*.py 解压覆盖到 files/aibot/
→ 直接覆盖掉手工推送的修复
```

**约定**：

1. 改完 `源码/aibot/*.py` 后，**必须**同步到 `D:\buildtest\aibot_assets\`
   （打 APK 时从这里注入 `assets/aibot`）。
2. 只推文件不重打 APK，只能撑到下次安装为止。
3. 判断"当前跑的代码是哪一版"：直接看 `files/aibot/*.py` 的 mtime 与内容特征。

---

## 二、`console.html` 只能隐藏元素，不能删 DOM

**事故**：为了去掉左上角返回按钮，删了 `<div class="back" id="back">` 和
`$("back").onclick = function () {` 这一行，但函数体还留着：

```js
// 删掉首行后残留：
  try{
    if (B && B.openSetup){ B.openSetup(); return; }
    ...
};
```

→ 整个 `<script>` 语法错误 → 按钮全部失效、页面永远停在"连接中…"。

**约定**：

```
要隐藏某个按钮：加 CSS
  #back{display:none !important}
不要删元素，也不要删绑定它的 JS 行
```

**部署方式**（不用重装 APK）：

```
/data/user/0/com.botagent/files/web/console.html
```

`MainActivity.pageUrl()` 优先读这个文件，APK 内置的只是兜底。

---

## 三、`/proc/net/tcp` 在 App 沙箱里读不到

**现象**：状态页"协议端 未连接"、"端口 —"，但 3001/6099/8080 实际都在监听。

**原因**：

```
webui 跑在 App 沙箱（uid 10183）
SELinux 禁止读 /proc/<pid>/net/tcp
→ _fast_status() 的端口集合为空
```

**修法**（`webui.py::_fast_status`）：

```python
# /proc 读不到时，直接对 127.0.0.1 的 8080/3001/6099 做 TCP 连接探测（0.25s 超时）
# proot 判定放宽：命令行含 proot / opt/QQ / xvfb-run 都算容器在跑
```

---

## 四、二维码相关的三个坑

### 4.1 POST 全 501

```
现象：控制台所有 POST 返回 501 Unsupported method
原因：webui.py 里 def do_POST(self): 被写成了模块级函数（顶格）
      Handler 类没有 do_POST
修法：恢复为类方法（4 空格缩进）
```

### 4.2 扫码页卡顿

```
原因 1：/api/qr.png 每次请求都做 4 倍放大 + PNG 编码（MI 6 上 ~130ms）
修法：  按源文件 (path, mtime, size) 缓存生成结果（3~7ms）

原因 2：console.html 的 openQr() 每次都调用 /api/control?action=qr
        → 该动作会重启协议端容器（40~70 秒）
修法：  打开扫码页只显示现有码；只有"立即刷新"才触发重启
        取图改用 blob URL，不再每次转 dataURL
        二维码 URL 没变就不重新取图
```

---

## 五、引导只走一次（setup_done 标记）

**需求**：v2 首次引导成功后（QQ + 协议端装好），以后打开 App 直接进控制台，
不是"每次判断配置后跳过"，而是**关闭引导**。

**实现**（`MainActivity.java`）：

```java
File setupDoneFile()   // files/setup_done
boolean isSetupDone()  // 存在且非空

onCreate:
  isSetupDone() ? console.html : setup.html

openConsole():
  若未标记且 setupPrerequisitesOk() → markSetupDone()
  setupPrerequisitesOk():
    a) 6099 / 3001 / 控制台端口任一可连
    b) 容器就绪 且（QQ 已安装 或 QQ 安装包还在）
       —— 安装包安装后会被消费，不能只靠它判断

backToSetup():
  已标记 → 直接回控制台（不给回引导页）
```

**要重走引导**：删 `files/setup_done`。

---

## 六、图库被轮换清空（事故 + 修复）

**事故**：

```
rotate_gallery() 删除数量 = 本轮抓取数量，且按 mtime 删最旧
当图库只剩刚抓的 N 张时，"最旧"就是刚抓的 N 张
→ 每轮净减少 → 最终清空（rotate_state.json 里 total 累计 1626）
```

**修复**（`prefetch.py::rotate_gallery`）：

```
1) 门槛：库里少于 (n + 50) 张 → 不删
2) 比例：单轮最多删现有张数 30%
3) 时效：只删 mtime 早于"本轮开始时间"的文件（本轮新抓的不动）
```

另外：`rotate_enabled` 目前为 `false`（先关着，等图库补回安全水位）。

**恢复记录**：从 `/sdcard/Pictures/_r18_旧库备份` 恢复 284 张 r18 并重建媒体索引；
safe 图库重新抓取补齐。

---

## 七、E 站被封 IP 的识别

```
以前：把封禁说明页当正常 HTML 解析 → 0 个画廊 → 日志写"代理可能不通"（误导）
现在：检测 "temporarily banned" / "excessive request rate"
      → 日志写"E站封了当前出口 IP（约 N 小时）"
      → 30 分钟冷却，期间直接转 JM
```

---

## 八、当前部署状态（供审查对照）

| 项 | 值 |
|---|---|
| APK | 2.0.21（versionCode 126） |
| 控制台页面 | `files/web/console.html`（返回按钮用 CSS 隐藏） |
| 后端 | `files/aibot/webui.py`（含 do_POST 修复、二维码缓存、端口兜底、快照接口） |
| 机器人 | `files/aibot/qq_bot.py`（含 `import sys`、白名单字段兼容、全局白名单） |
| 抓图 | `files/aibot/prefetch.py`（rotate 三重保护、E站封禁识别） |
| 引导标记 | `files/setup_done` 已写入 |
| 模式 | `/data/local/tmp/.bot_mode` = v2；v1.1 已冻结（`.v11_frozen`） |

## 九、待审查 / 待决策

1. `rotate_enabled` 是否重新打开（建议图库到 300+ 张后，先观察一轮）
2. 是否给 v1.1 也同步这几处修复（`qq_bot.py` / `prefetch.py` 已推过一份）
3. 是否把 `console.html` 改动并入 APK 资源（现在只靠 `files/web/` 热更新）
4. E 站解封后是否需要降低抓取频率（避免再次触发封 IP）
