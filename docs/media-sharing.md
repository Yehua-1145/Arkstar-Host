# 媒体共享（Media Sharing）设计

> 状态：设计稿（待评审）· 2026-12-05
> 目标：让**任一框架生成/收到的图片、语音**成为可被其它框架和宿主复用的「媒体资产」，且成本尽量低。
> 关联：[capability-bridge.md](capability-bridge.md)（能力桥）、[skill-library-plan.md](skill-library-plan.md)（L2.5）

---

## 1. 结论先行

```
同机多框架 → 共享目录（文件路径）+ 索引登记 + 定时清理
跨设备     → 未来升级为 HTTP 媒体库（换实现，不改调用方）
语音       → 额外需要 silk 转码（ffmpeg），这是唯一绕不开的硬成本
```

不做的事：

- 不把媒体上传到任何云端（隐私优先，全本地）
- 不在 v0 做跨设备 媒体同步
- 不强制各框架改造自己的存储（只要求"生成/使用时调宿主工具"）

---

## 2. 架构

```
┌────────────── 宿主（Arkstar Host）──────────────┐
│ 媒体工具（唯一入口）                              │
│   media_put(kind, bytes|src_path, meta) -> id    │
│   media_path(id) -> 逻辑路径                     │
│   media_get(id) -> 元数据/物理路径               │
│   media_index() / media_clean()                  │
├──────────────────────────────────────────────────┤
│ 共享目录（容器内，所有框架可见）：                │
│   /opt/_shared/media/<yyyyMM>/<id>.<ext>          │
│ 索引（宿主侧）：files/aibot/media/index.json      │
├──────────────────────────────────────────────────┤
│ 内置机器人（容器外）：宿主把逻辑路径映射为物理路径 │
└──────────────────────────────────────────────────┘
        ▲                    ▲                   ▲
   AstrBot 桥            Koishi 桥          NoneBot2/内置
   （写/读）             （写/读）           （写/读）
```

关键：**逻辑路径与物理路径分离**

```
逻辑路径（框架之间约定、存索引）：/opt/_shared/media/202612/6f2c....jpg
物理路径（宿主/桥内部换算）：
  · 容器内进程：就是上面的路径
  · 内置机器人（Android 宿主侧）：files/ubuntu/opt/_shared/media/...
  · 未来 Windows 宿主：C:\...\shared\media\...
工具函数负责换算，框架不自己拼路径。
```

---

## 3. 目录与命名约定

```
/opt/_shared/media/
  202612/                       # 按月分目录，便于清理
    6f2c9a1e.jpg                # 文件名 = 媒体 id（uuid hex），不保留原始文件名
  202612/by_framework/
    astrbot/  koishi/  builtin/ # 可选：按来源建快捷视图（软链接/清单，便于排查）
```

规则：

- id 由宿主生成（uuid4 hex），**文件名即 id**，扩展名按内容类型；
- 不允许框架自己命名；重复写同 id 视为覆盖（幂等）；
- 保留 `meta`：来源框架、原文件名、大小、创建时间、mime、关联会话（可选）。

---

## 4. 索引与元数据

宿主侧 `files/aibot/media/index.json`：

```json
{
  "version": 1,
  "items": {
    "6f2c9a1e": {
      "kind": "image",
      "path": "/opt/_shared/media/202612/6f2c9a1e.jpg",
      "framework": "astrbot",
      "bytes": 182734,
      "mime": "image/jpeg",
      "created": 1796462000,
      "last_used": 1796462123,
      "refs": 2
    }
  }
}
```

- `refs`：被引用次数（发送/给模型看过就 +1），用于清理优先级；
- `last_used`：最后一次被取用时间；
- 索引原子写（临时文件 + rename），损坏时从目录重建。

---

## 5. 生命周期与配额

```
TTL：默认 7 天（未被引用过）/ 30 天（有引用）
配额：默认 1 GB（可配）；单文件 ≤ 20 MB
清理：宿主定时（每小时）：
  1) 超过 TTL 且 refs=0 → 删除
  2) 总量超配额 → 按 last_used 从旧到新删，直到低于 80%
  3) 索引与目录不一致 → 以目录为准修正索引
控制台「媒体」页：总量 / 数量 / 最近文件 / 一键清理
```

---

## 6. 各框架接入方式

### 6.1 写（生成媒体）

```
AstrBot 桥：发送钩子里发现 image 段 → 取本地文件/字节 → media_put(kind=image) → 记下 id
Koishi 桥：session.send 拦截到 audio/image 元素 → media_put
内置机器人：直接调宿主函数（同进程）
```

### 6.2 读（使用媒体）

```
在能力分发回复中携带 media 引用（协议 v1 预留字段）：
  {"ok":true,"reply":"图好了","media":[{"kind":"image","id":"6f2c9a1e"}]}
接收方框架：media_get(id) → 得到自己可用的路径 → 用它发图
宿主代发（可选）：宿主用自带 OneBot 连接直接发送，框架只给 id
```

---

## 7. 语音的硬成本：silk 转码

```
QQ 语音必须是 silk（或 amr）
输入可能是 mp3/wav/ogg（Koishi 插件、TTS 输出）
→ 需要 ffmpeg 转码（容器内 +30MB；手机端一次转码约 1~3 秒 CPU）

约定：
  · TTS/插件输出优先直接给 silk（省转码）
  · 否则宿主转码：ffmpeg -i in.mp3 -ar 24000 -ac 1 -f amr out.amr（或 silk 编码器）
  · 转码结果作为新 id 入库（kind=audio, mime=audio/amr|audio/silk）
```

若不愿意加 ffmpeg：语音共享先只做「存储」，发送仍在生成方框架内完成。

---

## 8. 升级路径（不改调用方）

```
v0（本设计）：共享目录 + 索引
v1（跨设备需要时）：HTTP 媒体库
  · media_put 增加 "transport" 抽象：local | http
  · 调用方仍只调 media_put/media_get，路径换算由工具内部完成
```

---

## 9. 验收

```
1. AstrBot 生成一张图 → 索引出现记录 → 内置机器人能按 id 取到并发出
2. Koishi 生成语音（或宿主 TTS 产出）→ 转码入库 → 任一框架能取用
3. 控制台「媒体」页能看到：总量/数量/最近文件/清理按钮
4. 清理任务：把 TTL 调成 1 分钟，超时文件被删且索引同步
5. 配额：塞入超配额文件后，旧文件被按 last_used 清理
```

---

## 10. 风险

```
· 越权：容器内同用户，插件可读他人媒体 → 用每框架子目录 + 只读挂载缓解（v1）
· 路径漂移：约定变更导致旧文件失效 → 索引存逻辑路径 + 版本字段
· 清理误删：被引用文件删掉 → refs + 宽限期（先标记后删）
· 磁盘：手机存储紧张 → 配额默认 1GB + 控制台可见
· 语音转码失败：格式异常/ffmpeg 缺失 → 拒绝入库并回退"仅存储"
```
