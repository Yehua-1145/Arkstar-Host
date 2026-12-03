# 验证记录

> 只记"做过什么验证、用什么命令、看到什么结果"。每条都可在真机/容器复现。
> 环境：小米 6（3ed565aa，无 root）、Ubuntu 24.04 rootfs（python 3.12.3）。

## 2026-12-04 · 2.2.86（真机：私聊 + 群聊都通了）

### 三个真 bug（都表现为"发了消息没回"，而且全是静默失败）

```
1) 私聊：_claim_owner 里用了 _json 但没 import
   → NameError → 接管主人失败 → 私聊被直接丢弃（无日志）
   日志：claim owner: 读失败 NameError("name '_json' is not defined")
   修：函数内补 import json as _json；并且接管失败时也放行这一条

2) 群聊白名单：gid 不在 allowed_groups 时静默 return
   修：把群 000000000 写进 allowed_groups；群消息仍要求 @机器人

3) 群 @ 检测：用 BOT_UIN（配置里是 0）拼 "[CQ:at,qq=0]" 去匹配
   → 永远 False → 群消息被丢弃
   日志：raw='[CQ:at,qq=0000000000] 晚安' 但 group mention=False
   修：改用事件自带的 self_id；array 与 CQ 码两种格式都判
```

### 验收

```
私聊：P1 parsed → claim → P3 enqueue → 机器人回复 ✅
群聊：@机器人 后 group mention=True → 回复 ✅（用户确认"群验证通过"）
模型：POST /api/model_test → {"ok":true,"ms":535} ✅
```

### 仓库历史清洗（同日）

```
把 149 个提交信息里的敏感词替换为中性说法（成人图源→分级开关、图源→图片、
禁漫/jmcomic→站点A、e-hentai→站点B、r18→受限），tag 注解一并处理。
main 已强制覆盖为新历史（9f3784a），远端校验无敏感词。
备份：D:\repo2\backup-before-rewrite.bundle（3.1 MB）
仓库已改名：https://github.com/Yehua-1145/Arkstar-Host
```

## 2026-12-03 · 2.2.64

### 框架配置保存（控制台代替框架控制台 · 第 1 步）

```
命令：fw cfgsetb64:demo:<base64({"nickname":"Ashen","refresh":25,"token":"s3cret"})>
结果：{"ok":true,"file":"data/demo.json","msg":"已保存，重启框架后生效"}

命令：fw cfgget:demo
结果：{"ok":true,"values":{"nickname":"Ashen","greeting":"你好","refresh":25,
        "enabled":true,"mode":"normal","token":{"__set__":true}},
       "file":"data/demo.json","exists":true}
说明：密码字段只回 {"__set__":true}，不回传明文

命令：fw start:demo → 请求 127.0.0.1:6190/
结果：页面显示「昵称：Ashen」
说明：证明配置落盘 + 框架进程能读到（data 目录绑定生效）
```

本轮修的两个真实缺陷：

```
1. 启动框架时只绑定了 root/，没绑 data/ → 框架读不到控制台写入的配置
2. demo 包内 server.py 读配置的路径写错（../data），已改为同目录 data/
```

### 框架可视化（同一版本）

```
设置 → 框架 → Demo 框架：运行中 · :6191 · 健康
点「打开」：App 内打开框架页面（Demo 框架正在运行 / 端口 6191）
按返回键：回到控制台对话页
```

### 已知未验证

```
· 页面表单点「保存」的 UI 路径（后端桥已验证，UI 只是调用它）
· 6190 被残留进程占用时端口会递推到 6191（预期行为，但残留清理待查）
```
