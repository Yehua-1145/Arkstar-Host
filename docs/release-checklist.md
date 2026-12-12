# v1.1.2 发布检查清单（2026-12-12，APK 2.2.279 · 替换 v1.1.2 资产）

> APK 2.2.279（versionCode 447）· 发布包使用 debug 签名（CN=Botagent）保证覆盖升级 · 单机版 / 全内置版 / 框架包
> 功能基线继承 v1.1.2（2.2.276）与 2.2.277 验收结果；2.2.279 为 v1.1.2 最终发布版，
> **用于替换 GitHub Release v1.1.2 的资产**（Release 本体不新开、版本号不变）。
> （图片工具前缀门控并入 + 能力分发超时 8s→3s；模式切换自动重启框架 / 协议端快速登录重试 /
> 官方 QQ Bot 通道默认关闭）。

## 一、功能验收（真机 小米 6 / Android）

| 项目 | 结果 | 证据 |
|---|---|---|
| 全内置版内置包导入 | ✅ | 扩展页直接列 4 个框架并导入成功 |
| 安装/升级 | ✅ | 同 debug 证书覆盖安装（versionCode 447 > 446 > 444，不卸载、不清数据） |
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
| 图片工具前缀门控（2.2.279，本版核心） | ✅ | exp.3 真机：你好/晚上好 deny、来张图/搜车牌号/搜发 allow、无图片上传（V-2026-12-12-023）；单测 61/61 |
| IPv4 优先（2.2.279，修 IPv6 卡顿） | ✅ | IPv6 不可达网络实测 /api/agent/chat「你好」63.8s → 1.9s（V-2026-12-12-024）；agent.py `_prefer_ipv4()` 已进包 |
| 能力分发超时 3s（2.2.279） | ✅ 单测 | test_broker 108/108、test_caps 114/114（默认值断言 8→3） |
| 模式切换自动重启框架（2.2.278） | ✅ | exp.2 真机：builtin→framework 67.1s、framework→builtin 63.2s、无双收、能力桥 6198 正常（V-2026-12-12-022） |
| 掉线通知/远程二维码/限流（2.2.277） | ✅ | 真实掉线端到端（V-2026-12-09-020）：通知可见、/api/qq/qr 新鲜 200/过期 404、15 分钟停协议端 |
| 协议端快速登录重试（2.2.278） | ✅ 构建/单测 | ProtoRetryPolicyTest 27/27；真实掉线→重试全流程待观察（exp.2 验证期间未触发） |
| 官方 QQ Bot 通道（2.2.278，默认关闭） | ⚠️ 代码/单测 | test_official_channel.py 15/15；真实 AppID 联调待用户配置，默认关闭不影响 NapCat 链路 |
| 插件市场 AstrBot | ✅ | 搜索/安装/卸载/已装列表 |
| 插件市场 Koishi | ⚠️ | 安装管线（npm 自举）已验证；索引在境外需代理，界面已注明 |
| 能力共享 | ✅ | 宿主→AstrBot 插件（/help）、宿主→Koishi 插件（help）、broker 链路 |
| 主人身份共享（2.2.272~273） | ✅ | 能力桥/插件中间人 dispatch 携带 sender.role=owner\|member；按 owner_uid 判定 |
| 插件市场「可共享」标签 | ✅ | /api/plugin_share 实扫 4 个已装插件；已装/市场条目含 shareable/commands |
| 设备修复（2.2.274~275） | ✅ | AstrBot 平台端口冲突；协议端重启彻底化（单组 QQ + 清孤儿 dbus）；6 个自愈脚本内置自动补装；.state 相位回写；runner 路径校验；更新检查分支 → main |
| 协议端长稳（2.2.276） | ✅ | 1000s+ 连续观察：19 次采样 3001 均在线（19/19）、0 掉线、900s 超时点无 kill、协议端进程未变、四框架 running、无需再次扫码 |
| 长稳（2.2.277） | ✅ | 68.4h：4049 采样 0 缺口、四框架非全 running 1 次、内存均值 3.23GB（V-2026-12-11-021） |

## 二、发布件检查

| 项目 | 结果 |
|---|---|
| 签名 | ✅ 发布包使用 debug 签名（CN=Botagent，SHA-256 `A8:86:67…D1:62:16`）保证覆盖升级；正式签名（CN=Arkstar Host）变体不上传 |
| 签名密钥备份 | ⚠️ 正式签名 keystore 在构建机：`D:\buildtest\arkstar-release.keystore` + `release-keystore.properties`，仅留存备份，本期发布包不使用（构建时临时移走强制 debug 签名，构建后已恢复） |
| 脱敏 | ✅ APK 内无真实 QQ/序列号/token；截图已打码；仓库无密钥 |
| 第三方声明 | ✅ THIRD_PARTY_NOTICES.md（框架/协议端/市场/运行时） |
| 合规文档 | ✅ docs/legal-compliance.md、市场抓取限速 60s |
| README | ✅ 下载/版本说明/已知限制/签名口径已更新到 v1.1.2（2.2.279） |
| SHA256SUMS | ✅ SHA256SUMS-v1.1.2.txt 与发布件一致（full ad69501ddaea… / single 009ec6e4bfdb… / frameworks 684962341cb4…） |
| 版本一致性 | ✅ AndroidManifest 447/2.2.279、version.json（code=versionCode=447）、页面版本一致 |
| APK 内容一致性 | ✅ assets/aibot/{agent,capability,plugin_broker,mode_switch,official_channel}.py、config.default.json（含 image_tool_prefixes / timeout 3）、assets/console.html 与源码 SHA256 一致 |
| 体积 | 单机版 359.9 MB（377,374,873 B）/ 全内置版 545.7 MB（572,226,525 B）/ 框架包 185.8 MB（194,847,317 B） |
| 发布资料 | ✅ docs/releases/RELEASE-v1.1.2.md（2.2.279）与 upload279 内副本一致 |
| 未执行动作 | ✅ 未上传 GitHub、未 push git、未 adb install（设备保持 exp.3 验证版本不动） |

## 三、已知问题（发布说明已列）

```
1. NapCat 停更，账号风险；QQ 非官方协议端约 2~3 小时被服务端回收需扫码
2. Koishi 官方市场境外，需代理
3. AstrBot 较重，4GB 设备不建议与其它框架同跑
4. 4GB 真机未做 72 小时长稳（当前验收机 6GB）
5. 依赖框架内部 API，升级可能失效
6. 非消息事件/异步推送/管理员操作暂不支持跨框架共享
7. 资源广场（表情包插件远程资源目录）首次 20~30s，缓存后秒开（插件自身远程源，非宿主问题）
8. 协议端已取消 900s 超时兜底：若进程「卡死但未退出」看门狗不会自动处理，需在界面手动重启协议端
9. 重装 App 后需在 App 内唤醒框架（全内置版不会自动拉起）
10. 官方 QQ Bot 通道：默认关闭，需 AppID/Secret；群消息需 @、被动回复有配额、仅纯文本
```

## 四、分发

```
GitHub Release：v1.1.2（2.2.279）资产替换待上传（本代理按要求不上传、不 push）
本期发布件：D:\buildtest\release\upload279\
文件：full.apk / single.apk / frameworks.zip / RELEASE-v1.1.2.md / SHA256SUMS-v1.1.2.txt
仓库副本：docs/releases/RELEASE-v1.1.2.md
```

## 五、发布后待办

```
1. GitHub Release 上传（full.apk / single.apk / frameworks.zip + 发布说明 + 校验）
2. README 追加截图与 Release 链接
3. 4GB 真机长稳验收；协议端快速登录重试真实掉线全流程观察
4. 官方 QQ Bot 通道真实 AppID 联调（WS READY / 群 @ / 单聊 / 配额日志）
5. v1.2：协议端可插拔（transport）+ 深度重启 + 多框架接力回归
```
