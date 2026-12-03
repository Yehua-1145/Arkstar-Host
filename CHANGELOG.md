# 更新日志

> 只记录对使用者有感知的变化。更早的历史见 `git log`。
> 当前主线：**Arkstar Host 2.2.x**（内置 QQ 机器人的完整版）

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
