# 4GB 真机测试清单（v1.1beta / 2.2.213）

## 目标
验证 4GB 内存设备上：开箱即用预装、单框架/双框架/仅能力模式、服务稳定性。

## 安装
1. 安装 `Arkstar-Host-2.2.213-全内置版-debug签名.apk`（可直接覆盖同签名版本）
2. 首次启动：等待状态栏「框架已就绪（4/4）」，记录总耗时（目标 ≤3 分钟）
3. 记录 `设置 → 关于` 里的版本号

## 必测项
| # | 项目 | 通过标准 |
|---|------|---------|
| 1 | 首启自动预装 | 4 个框架 unpack ok=true，deps ok=true |
| 2 | 单框架（AstrBot 接管） | 启动 ≤60s，QQ 能收发消息 |
| 3 | 双框架（AstrBot 接管 + Koishi 仅能力） | 两个都 running，broker 调用 koishi echo 成功 |
| 4 | 四框架混合 | multi ok=true（Yunzai 可能 2~6 分钟） |
| 5 | 内存占用 | 四框架 + QQ 时 MemAvailable ≥ 400MB |
| 6 | 30 分钟空闲 | 无崩溃、无 OOM kill（`dumpsys meminfo com.botagent`） |
| 7 | 后台保活 | 息屏 10 分钟后 QQ 仍在线 |

## 采集命令（电脑 adb）
```
adb shell dumpsys meminfo com.botagent | head -25
adb shell cat /proc/meminfo | grep -E 'MemTotal|MemAvailable'
adb shell ps -A -o RSS,ARGS | grep -E 'libproot|node |python3 |redis|TRSS|qq'
adb logcat -d | grep -E 'FW\[|StackOverflow|FATAL'
```

## 4GB 建议配置（保守）
- 只跑 1 个接管框架；需要能力共享再加 1 个「仅能力」
- 不要在 4GB 设备同时跑 4 个（6GB 实测可用，4GB 会非常吃紧）
- 若出现 OOM：设置 → 运行与诊断 → 检查内存，停掉多余框架

## 记录位置
- `docs/verification-log.md` 追加 V-2026-12-06-019
- 失败时贴：设备型号/内存、logcat FW 行、meminfo 输出
