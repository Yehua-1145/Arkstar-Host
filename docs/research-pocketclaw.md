# 调研：PocketClaw（把 AI 网关跑在 20 美元旧手机上）

> 调研时间：2026-12-03
> 来源：<https://pocketclaw.dev/app>、<https://pocketclaw.dev/guides>
> 结论先说：**他们证明了我们的方向可行，也证明了最大的坑在哪。**

## 一、他们做了什么

```
硬件：Moto E2 (XT1524)，$20，1 GB RAM，Android 6.0，Snapdragon 410
成果：2026 年 3 月起，这台手机 24/7 跑未经修改的 OpenClaw 网关
      （Telegram + Discord 机器人），全部改动记录成 60+ 篇指南
```

关键手段（对我们有参考价值的）：

| 类别 | 做法 | 数值/效果 |
|---|---|---|
| 进程存活 | `setsid` 把网关从 Termux 进程树里摘出去 | 躲过 Dalvik VM 回收与 cgroup 级联杀 |
| 保活 | `termux-wake-lock` + `deviceidle whitelist` | 不被 Doze 掐断 |
| 健康检查 | 两阶段：进程存在 + HTTP 响应，带重试 | 避免"以为在跑" |
| 开机 | Termux:Boot + **WiFi 重试循环**（而非固定 sleep） | 开机后网络没起来也能拉起 |
| 网络 | busybox cron 跑 WiFi watchdog，掉线自动 `svc wifi enable` | 静默掉线自愈 |
| rootfs 瘦身 | 741 → 550 → 498 MB | 删 dev headers / perl / systemd / PAM / gconv / locale |
| 内存 | WebView 启动器换原生 Activity | **216 MB → 55 MB RSS** |
| 内存 | V8 heap 二分查找最小可用值、semi-space 1 MB、UV_THREADPOOL_SIZE=1 | 1 GB 机器上能启动 |
| 依赖 | `npm --ignore-scripts`、`--legacy-peer-deps` | 避免在 ARM32 上编译原生模块 |
| 安全 | API key 从命令行挪到 `chmod 600` 的 env 文件 | 不出现在 `ps` 里 |

## 二、他们踩的坑（我们正好避开的）

```
1. 内核漏洞路线：为了 root 用了 Dirty COW(CVE-2016-5195) + SELinux 绕过
   → 8 次恢复失败、一次永久 boot loop
   → 我们**不做内核漏洞提权**：有 root 就用系统 su，没 root 也照样跑（root 只是增强）

2. OpenClaw 1 键 RCE（CVE-2026-25253），约 1000 台公开实例被拿下，
   全网 135,000 台暴露在公网
   → 我们所有服务只绑 127.0.0.1 + token 校验，这是可宣传的差异点

3. 关掉 GMS 导致 WiFi 默认路由消失，全断网
   → 我们不动系统组件

4. 全屏 WebView 卡住时连 adb 授权都进不去（"escape hatch" 教训）
   → 我们的控制台要留"强制恢复"入口
```

## 三、他们为什么停了

```
2026 年 4 月转型做内容站，硬件项目搁置。原因三条：
  · 上游出安全事件，口碑受影响
  · 一季度内 5 家托管式 OpenClaw 服务上线，营销打不过
  · 真正有价值的是"怎么在烂硬件上跑起来"的经验，不是手机本身
```

对我们的启示：**卖硬件不成立，卖"能在烂硬件上稳定跑"的宿主成立**。这正好是我们的定位。

## 四、直接可以抄进 RoadMap 的

```
P1（稳定性）
  [ ] 开机脚本改成 WiFi 重试循环（现在固定等待）
  [ ] WiFi 掉线 watchdog（掉线自动重连，记录次数）
  [ ] 两阶段健康检查（进程 + HTTP）用于协议端与框架
  [ ] 控制台留"强制恢复"入口（清进程 / 重解压运行时）

P2（低端机体验）
  [ ] WebView 是最大内存项 → 状态页显示 WebView RSS；
      终极方案：控制台改原生 Activity（对方数据：216MB → 55MB）
  [ ] rootfs 继续瘦身（已 247→234 MB，目标 200 MB 以内）
  [ ] 首装时间优化（解压 234 MB 是主要耗时）

安全（写进 README 卖点）
  [ ] 所有端口只绑 127.0.0.1，不在局域网暴露
  [ ] token 校验 + 不写入日志
  [ ] API Key 不落 ps（我们走 config.json，已经是文件）
```

## 五、我们的差异（对外一句话）

```
PocketClaw：把 OpenClaw 硬塞进 1 GB 老手机，靠内核漏洞拿 root，60 篇 hack 指南
Arkstar Host：免 root 可跑、有 root 自动增强（su 接口），一个 APK，离线自带 rootfs 与运行时，
              帧定"装框架"这件事，把老手机当宿主而不是开发板
```
