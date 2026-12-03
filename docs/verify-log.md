# 验证记录

> 只记"做过什么验证、用什么命令、看到什么结果"。每条都可在真机/容器复现。
> 环境：小米 6（3ed565aa，无 root）、Ubuntu 24.04 rootfs（python 3.12.3）。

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
