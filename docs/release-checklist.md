# v1.1.2 发布检查清单（2026-12-08）

> APK 2.2.276（versionCode 443）· 发布包使用 debug 签名（CN=Botagent）保证覆盖升级 · 单机版 / 全内置版 / 框架包
> 功能基线继承 v1.1.1（2.2.256）验收结果；2.2.276 为 v1.1.2 最终发布版（协议端 900s 自愈死循环修复 / 扫码静默 / TERM 优雅清理，继承 2.2.274~275 设备修复）。

## 一、功能验收（真机 小米 6 / Android）

| 项目 | 结果 | 证据 |
|---|---|---|
| 全内置版内置包导入 | ✅ | 扩展页直接列 4 个框架并导入成功 |
| 安装/升级 | ✅ | v1.1.1 → v1.1.2 同 debug 证书覆盖安装（versionCode 443 > 442，不卸载、不清数据） |
| 扫码登录 → QQ 在线 | ✅ | /api/qq online=true, nap_state=online |
| 内置机器人聊天 | ✅ | 私聊回复正常 |
| 技能（消息类） | ✅ | dice/reminder/file_save |
| 事件技能 | ✅ | 进群欢迎/退群/被戳 dry-run + 真机列表 |
| 共享文件夹 | ✅ | 上传/预览/删除/清理/配额 |
| 框架 AstrBot | ✅ | 6199 反向 ws 连接 + 宿主模型自动注入 + 聊天回复 |
| 框架 NoneBot2 | ✅ | 3001 连接 + 普通聊天回复 |
| 框架 Koishi | ✅ | 3001 连接 + arkstar-ai 聊天回复 + 能力桥注册 |
| 框架 Yunzai | ✅ | 3001 连接 + arkstar-ai 插件随包 |
| 框架接管模式 | ✅ | 内置/框架接管切换；顶栏 10s 轮询；停止后显示"无框架运行" |
| 插件市场 AstrBot | ✅ | 搜索/安装/卸载/已装列表 |
| 插件市场 Koishi | ⚠️ | 安装管线（npm 自举）已验证；索引在境外需代理，界面已注明 |
| 能力共享 | ✅ | 宿主→AstrBot 插件（/help）、宿主→Koishi 插件（help）、broker 链路 |
| 主人身份共享（2.2.272~273） | ✅ | 能力桥/插件中间人 dispatch 携带 sender.role=owner\|member；按 owner_uid 判定 |
| 插件市场「可共享」标签 | ✅ | /api/plugin_share 实扫 4 个已装插件；已装/市场条目含 shareable/commands |
| 设备修复（2.2.274~275） | ✅ | AstrBot 平台端口冲突；协议端重启彻底化（单组 QQ + 清孤儿 dbus）；6 个自愈脚本内置自动补装；.state 相位回写；runner 路径校验；更新检查分支 → main |
| 协议端长稳（2.2.276） | ✅ | 1000s+ 连续观察：19 次采样 3001 均在线（19/19）、0 掉线、900s 超时点无 kill、协议端进程未变、四框架 running、无需再次扫码 |

## 二、发布件检查

| 项目 | 结果 |
|---|---|
| 签名 | ✅ 发布包使用 debug 签名（CN=Botagent，SHA-256 `A8:86:67…D1:62:16`）保证覆盖升级；正式签名（CN=Arkstar Host）变体不上传 |
| 签名密钥备份 | ⚠️ 正式签名 keystore 在构建机：`D:\buildtest\arkstar-release.keystore` + `release-keystore.properties`，仅留存备份，本期发布包不使用 |
| 脱敏 | ✅ APK 内无真实 QQ/序列号/token；截图已打码；仓库无密钥 |
| 第三方声明 | ✅ THIRD_PARTY_NOTICES.md（框架/协议端/市场/运行时） |
| 合规文档 | ✅ docs/legal-compliance.md、市场抓取限速 60s |
| README | ✅ 下载/版本说明/已知限制/签名口径已更新到 v1.1.2（2.2.276） |
| SHA256SUMS | ✅ SHA256SUMS-v1.1.2.txt 与发布件一致（full 53fd42868fce… / single c369d8fb60a7… / frameworks 75e8828e6f8e…） |
| 版本一致性 | ✅ AndroidManifest 443/2.2.276、version.json（code=versionCode=443）、页面版本一致 |
| 体积 | 单机版 359.2 MB / 全内置版 545.1 MB / 框架包 185.8 MB |

## 三、已知问题（发布说明已列）

```
1. NapCat 停更，账号风险；协议端可插拔在 v1.2
2. Koishi 官方市场境外，需代理
3. AstrBot 较重，4GB 设备不建议与其它框架同跑
4. 4GB 真机未做 72 小时长稳（当前验收机 6GB）
5. 依赖框架内部 API，升级可能失效
6. 非消息事件/异步推送/管理员操作暂不支持跨框架共享
7. 资源广场（表情包插件远程资源目录）首次 20~30s，缓存后秒开（插件自身远程源，非宿主问题）
8. 协议端已取消 900s 超时兜底：若进程「卡死但未退出」看门狗不会自动处理，需在界面手动重启协议端
9. 重装 App 后需在 App 内唤醒框架（全内置版不会自动拉起）
```

## 四、分发

```
GitHub Release：v1.1.2（2.2.276）待上传
本期发布件：D:\buildtest\release\upload276\
文件：full.apk / single.apk / frameworks.zip / RELEASE-v1.1.2.md / SHA256SUMS-v1.1.2.txt
仓库副本：docs/releases/RELEASE-v1.1.2.md
```

## 五、发布后待办

```
1. GitHub Release 上传（full.apk / single.apk / frameworks.zip + 发布说明 + 校验）
2. README 追加截图与 Release 链接
3. 4GB 真机长稳验收
4. v1.2：协议端可插拔（transport）+ 深度重启 + 多框架接力回归
5. ✅ 2.2.276 已完成：协议端 900s 自愈死循环修复（1000s+ 长稳观察 0 掉线），自愈只保留 ProtocolHeal 一条路径
```
