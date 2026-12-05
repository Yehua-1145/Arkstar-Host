# v1.1 Beta 发布检查清单（2026-12-06）

> APK 2.2.170（versionCode 338）· 正式签名 · 单机版 / 全内置版 / 框架包

## 一、功能验收（真机 小米 6 / Android）

| 项目 | 结果 | 证据 |
|---|---|---|
| 全内置版内置包导入 | ✅ | 2.2.170 修复 assets 子目录不可见，扩展页直接列 4 个框架并导入成功 |
| 安装/升级 | ✅ | 2.2.152→2.2.167 连续覆盖安装 |
| 扫码登录 → QQ 在线 | ✅ | /api/qq online=true, nap_state=online |
| 内置机器人聊天 | ✅ | 私聊回复正常 |
| 技能（消息类） | ✅ | dice/reminder/file_save |
| 事件技能 | ✅ | 进群欢迎/退群/被戳 dry-run + 真机列表 |
| 共享文件夹 | ✅ | 上传/预览/删除/清理/配额 |
| 框架 AstrBot | ✅ | 6199 反向 ws 连接 + 宿主模型自动注入 + 聊天回复 |
| 框架 NoneBot2 | ✅ | 3001 连接 + 普通聊天回复 |
| 框架 Koishi | ✅ | 3001 连接 + arkstar-ai 聊天回复 + 能力桥注册 |
| 框架 Yunzai | ✅ | 3001 连接 + arkstar-ai 插件随包（待用户复测聊天） |
| 框架接管模式 | ✅ | 内置/框架接管切换；顶栏 10s 轮询；停止后显示"无框架运行" |
| 插件市场 AstrBot | ✅ | 搜索/安装/卸载/已装列表 |
| 插件市场 Koishi | ⚠️ | 安装管线（npm 自举）已验证；索引在境外需代理，界面已注明 |
| 能力共享 | ✅ | 宿主→AstrBot 插件（/help）、宿主→Koishi 插件（help）、broker 链路 |
| 跨框架接力 | ⏳ | 已加 multi 调试动作，最后一轮待验 |

## 二、发布件检查

| 项目 | 结果 |
|---|---|
| 签名 | ✅ CN=Arkstar Host（RSA 4096）SHA-256 `71be6e45…87285fe` |
| 签名密钥备份 | ⚠️ **keystore 在构建机**：`D:\buildtest\arkstar-release.keystore` + `release-keystore.properties`，需永久备份 |
| 脱敏 | ✅ APK 内无真实 QQ/序列号/token；截图已打码；仓库无密钥 |
| 第三方声明 | ✅ THIRD_PARTY_NOTICES.md（框架/协议端/市场/运行时） |
| 合规文档 | ✅ docs/legal-compliance.md、市场抓取限速 60s |
| README | ✅ 下载/版本说明/已知限制/端口修正/非商业措辞 |
| SHA256SUMS | ✅ 与发布件一致 |
| 版本一致性 | ✅ AndroidManifest 335/2.2.167、version.json、页面版本 |
| 体积 | 单机版 359.1MB / 全内置版 383.6MB / 框架包 24.5MB |

## 三、已知问题（发布说明已列）

```
1. NapCat 停更，账号风险；协议端可插拔在 v1.2
2. Koishi 官方市场境外，需代理
3. AstrBot 较重，4GB 设备不建议与其它框架同跑
4. 4GB 真机未做 72 小时长稳（当前验收机 6GB）
5. 依赖框架内部 API，升级可能失效
6. 非消息事件/异步推送/管理员操作暂不支持跨框架共享
```

## 四、分发

```
GitHub Release：api.github.com 在当前网络被阻断 → 待换网络补传
本期发布件：D:\buildtest\release\（桌面已同步）
文件：README-先看这个.md / RELEASE-v1.1beta.md / 部署指南.md /
      THIRD_PARTY_NOTICES.md / screenshots/ / SHA256SUMS.txt
```

## 五、发布后待办

```
1. GitHub Release 上传（lite/full/frameworks zip + 截图 + 校验）
2. README 追加截图与 Release 链接
3. 4GB 真机长稳验收
4. v1.2：协议端可插拔（transport）+ 深度重启 + 多框架接力回归
```
