# 验证记录

> 只记"做过什么验证、用什么命令、看到什么结果"。每条都可在真机/容器复现。
> 环境：小米 6（SERIAL_PLACEHOLDER，无 root）、Ubuntu 24.04 rootfs（python 3.12.3）。

## 2026-12-04 · 2.2.117（AstrBot 框架真机装 + 启 + 健康）

```
安装：fw install:astrbot → 约 7~8 分钟（pip 走清华源，约 300 MB）
      日志末尾：Successfully installed APScheduler-3.11.3 ... 
               FW[install:astrbot] 安装完成
启动：fw start:astrbot → 约 80 秒后 6185 开始监听
健康：adb forward 6185；GET http://127.0.0.1:6185/ → 200（4122 字节）
控制台：AstrBot v4.26.7 · 运行中 · :6185 · 健康
并行：内置 QQ 机器人同时在线（3001 / 6099 / 8080 均正常）
```

### 期间定位并修掉的 4 个问题

```
1. proot 下 cd 后相对路径解析失败（ENOTDIR）
   证据：cd /opt/astrbot && ls requirements-min.txt → "Not a directory"，
        但 ls /opt/astrbot/requirements-min.txt 正常
   修：Container 支持 proot -w <workdir>；安装步骤全程绝对路径

2. 安装步骤输出不可见（c.run 传 null 作 ui）
   修：Frameworks.install 增加带 MainActivity 的重载，步骤输出进日志

3. 安装期依赖 proot bind（失败无提示）
   修：解包后先 copyTree(root → 容器真实路径)，步骤不再传 binds

4. uv 对 --find-links 目录报 ENOTDIR
   修：改用 python3 -m pip install --break-system-packages + 绝对路径 -r
```

## 2026-12-04 · 2.2.95（过夜挂机 + 工程规范落地）

### 过夜数据（手机侧采样，10 小时 124 行）

```
电量：02:52 100% → 08:06 90%（拔电待机 5h，约 2.2%/h）→ 12:52 71%（亮屏 4.8h，约 3.9%/h）
      结论：息屏约 45 小时、亮屏约 25 小时
进程：webui 124/124 存活；QQ 进程 122/124 正常；可用内存 3.1~3.5 GB，无 OOM
```

### 过夜暴露的问题

```
03:22~08:06 NapCat 进程消失（3001 Connection refused），qq_bot 只会重连
           退避涨到 300s，期间完全不可用，界面仍显示在线
修复：① 退避上限 300s → 120s，且不再是固定档位（base × random(0.75~1.0)）
      ② 新增 Java 侧协议端看门狗 ProtoWatchdog：
         每 60s 探 3001，连续 4 次不通 → 执行与「启动协议端」相同的脚本自愈，
         冷启动前 4 分钟只观察不计数，单次故障最多自愈 3 轮，两次自愈间隔 ≥5 分钟
验证：logcat 出现 "WD 启动（每 60s 探测 3001）"，协议端由 AUTO/WD 拉起后 3001 正常
```

### pyflakes 抓出的 5 个潜在崩溃点（全部已修）

```
qq_bot.py:13    _os_path → _os_paths（拼错，_HOME_ROOT 永远走 Termux 兜底）
qq_bot.py:2593  _log → log（verbose 分支 NameError）
webui.py:1060   NAP_WEBUI_CFG 未定义（NapCat token 读取永远失败）
webui.py:1095   _nap_cache/_nap_cred 未定义（协议端状态探测永远 raise → nap_state 恒为 unknown）
agent.py:3115   _endpoint → _normalize_base（多模型链 NameError）
```

修复后 `/api/qq` 实测：`nap_state=online, nap_phase=ready`（此前长期 unknown）。

### 工程规范

```
新增 tools/preflight.py：python 未定义名字/JS 语法/javac/密钥扫描/assets 卫生/
源码-buildtest 同步/版本一致性，7 项全绿才允许打包
build.ps1 默认先跑 preflight，未通过直接 exit 1（-SkipPreflight 可跳过）
新增 docs/engineering-rules.md：把这一晚的 4 次自伤事故固化成规则
```

### 2.2.95 真机验收

```
版本 2.2.95 / 264    webui 8080 正常
/api/qq: online=true bot=1 nap_state=online nap_phase=ready port3001=true
qq_bot: connected to NapCat，QQ online state -> True
```

## 2026-12-04 · 2.2.86（真机：私聊 + 群聊都通了）

### 三个真 bug（都表现为"发了消息没回"，而且全是静默失败）

```
1) 私聊：_claim_owner 里用了 _json 但没 import
   → NameError → 接管主人失败 → 私聊被直接丢弃（无日志）
   日志：claim owner: 读失败 NameError("name '_json' is not defined")
   修：函数内补 import json as _json；并且接管失败时也放行这一条

2) 群聊白名单：gid 不在 allowed_groups 时静默 return
   修：把群 994114039 写进 allowed_groups；群消息仍要求 @机器人

3) 群 @ 检测：用 BOT_UIN（配置里是 0）拼 "[CQ:at,qq=0]" 去匹配
   → 永远 False → 群消息被丢弃
   日志：raw='[CQ:at,qq=10001] 晚安' 但 group mention=False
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
