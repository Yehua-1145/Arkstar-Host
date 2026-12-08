# v1.1.2 发布检查清单（2026-12-08）

> APK 2.2.275（versionCode 442）· 发布包使用 debug 签名（CN=Botagent）保证覆盖升级 · 单机版 / 全内置版 / 框架包
> 功能基线继承 v1.1.1（2.2.256）验收结果；2.2.275 为本轮设备修复 + v1.1.2 发布构建（端口冲突 / 协议端重启彻底化 / 自愈脚本 / .state 回写等）。

## 一、功能验收（真机 小米 6 / Android）

| 项目 | 结果 | 证据 |
|---|---|---|
| 全内置版内置包导入 | ✅ | 扩展页直接列 4 个框架并导入成功 |
| 安装/升级 | ✅ | v1.1.1 → v1.1.2 同 debug 证书覆盖安装（versionCode 442 > 441，不卸载、不清数据） |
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

## 二、发布件检查

| 项目 | 结果 |
|---|---|
| 签名 | ✅ 发布包使用 debug 签名（CN=Botagent，SHA-256 `A8:86:67…D1:62:16`）保证覆盖升级；正式签名（CN=Arkstar Host）变体不上传 |
| 签名密钥备份 | ⚠️ 正式签名 keystore 在构建机：`D:\buildtest\arkstar-release.keystore` + `release-keystore.properties`，仅留存备份，本期发布包不使用 |
| 脱敏 | ✅ APK 内无真实 QQ/序列号/token；截图已打码；仓库无密钥 |
| 第三方声明 | ✅ THIRD_PARTY_NOTICES.md（框架/协议端/市场/运行时） |
| 合规文档 | ✅ docs/legal-compliance.md、市场抓取限速 60s |
| README | ✅ 下载/版本说明/已知限制/签名口径已更新到 v1.1.2（2.2.275） |
| SHA256SUMS | ✅ SHA256SUMS-v1.1.2.txt 与发布件一致（full f51511bf0f80… / single aeaadc6fd805… / frameworks a5413af2b9fd…） |
| 版本一致性 | ✅ AndroidManifest 442/2.2.275、version.json（code=versionCode=442）、页面版本一致 |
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
```

## 四、分发

```
GitHub Release：v1.1.2（2.2.275）待上传
本期发布件：D:\buildtest\release\upload275\
文件：full.apk / single.apk / frameworks.zip / RELEASE-v1.1.2.md / SHA256SUMS-v1.1.2.txt
仓库副本：docs/releases/RELEASE-v1.1.2.md
```

## 五、发布后待办

```
1. GitHub Release 上传（full.apk / single.apk / frameworks.zip + 发布说明 + 校验）
2. README 追加截图与 Release 链接
3. 4GB 真机长稳验收
4. v1.2：协议端可插拔（transport）+ 深度重启 + 多框架接力回归
5. ✅ 2.2.275 已完成：更新检测 / 热更新分支改为实际存在的 main（已构建进发布包）
```
