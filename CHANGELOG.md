# 变更记录（CHANGELOG）

## 2.2.277（2026-12-09）

- P0 掉线通知（Java）：新增 `AlertNotifier`，独立 Channel `arkstar_alerts`（IMPORTANCE_HIGH）；
  `ProtocolHeal.tick` 在 `nap_state=logged_out/waiting_qrcode/generating_qrcode` 时发
  「Arkstar：QQ 掉线，需要扫码 / 点击打开 App 扫码恢复」，点击打开 MainActivity；
  `files/aibot/qq_alert.flag` 去重（同一次掉线只提醒一次），恢复 online 后清状态并撤通知
- 调试入口：`adb shell am start -n com.botagent/.MainActivity --es notify_test 1` 发测试通知；
  MainActivity 加 `launchMode=singleTop`（保证 am start 走 onNewIntent），onCreate/onNewIntent/onResume 三处消费 extra
- 远程二维码（Python+前端）：`GET /api/qq/qr` 返回当前二维码 PNG（`QR_CANDIDATES/_qr_path`，
  mtime>150s 或缺失 → 404 `{"ok":false,"error":"no_fresh_qr"}`，鉴权同其它 API）；
  `/api/qq` 新增 `need_qr`（读 `need_qr.flag`）/`need_qr_age`/`need_qr_ts`/`qr_fresh`/`qr_file_age`/`qr_url`
- 控制台概览：need_qr 时显示醒目横幅「QQ 已掉线 · 需要扫码」+ 大图二维码（img 指向 `/api/qq/qr`）
  +「刷新二维码」「打开扫码页」按钮；恢复在线后自动隐藏（真机截图验证）
- 登录失败重试限制（Java）：`ProtocolHeal.tick` 统计 napcat-run.log 本次掉线后 Login 失败行数；
  10 分钟内失败 ≥5 次 或 `need_qr` 持续 ≥15 分钟 → TERM→3s→KILL 协议端进程组
  （napcat-run/qq/dbus/Xvfb，复用 `ProcessJanitor.killProtocolResidue`），写 `files/aibot/proto_guard.flag`，
  保留 need_qr，之后不再自动重启；`requestStart` 见 guard 直接返回
- 用户在「扫码」/restart_napcat/qr_restart/relogin 时先清 need_qr/guard/日志偏移再重启：
  新增 `ProtocolHeal.clearNeedQrForRestart`（Java 扫码重启路径）+ `webui._clear_need_qr`（Python 动作/重登路径）
- 版本元数据：version.json（version=2.2.277 / code=444 / versionCode=444）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.277 / versionCode=444）
- 真机验证（6e91d153 / Android 11 / MIUI）：安装 2.2.277(444) 后 QQ 恢复在线、四框架 running、
  长稳监控未被中断；`notify_test` 实测 `arkstar_alerts` importance=4 通知已投递；
  `/api/qq` 字段与 `/api/qq/qr` 404/200 分支、控制台横幅+二维码显示/自动隐藏均截图验证

## 2.2.276（2026-12-08）

- 协议端 900s 看门狗误杀修复：`Container.run` 新增 `timeoutSec <= 0` = 不装 `RunWatchdog`
  分支；`ProtocolHeal` 及 `MainActivity` 的 AUTO/手动/root 回退等全部 `napcat-run` 启动入口
  统一传 0（不再每 900s/24h 被 `killTree` 掉 proot+QQ+dbus）
- `ProtoWatchdog` 判据改为 `ProtocolHeal.runtimeReady`（6099/进程在、扫码/登出等待都算
  运行中，不再只看 3001）；删除重复的 `restartProto` 自愈，自愈只保留 `ProtocolHeal` 一条路径
- `killProtocolResidue` 改为 TERM → 等 3s → 仍活着再 KILL（对齐 `aibot/proto_restart.py`），
  避免 SIGKILL 丢登录态
- 扫码等待态：自愈静默 30 分钟，并写 `files/aibot/need_qr.flag` 供远程判断；online 后自动清除
- 版本元数据：version.json（version=2.2.276 / code=443 / versionCode=443）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.276 / versionCode=443）
- v1.1.2 最终发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 443 > 442，不卸载、不清用户数据）；
  产物在 `D:\buildtest\release\upload276\`（full 571,552,161 B / single 376,700,509 B / frameworks 194,847,316 B）
- 仓库 apk_src_v2 Java 源码同步到 2.2.276：Container / ProtocolHeal / BotService / ProcessJanitor /
  MainActivity / Frameworks / RuntimeManager（QqNotifyService 按 .gitignore 系统级通道不入库）
- 真机长稳验证（2.2.276）：1000s+ 连续观察，19/19 次采样 3001 在线、0 掉线、协议端进程未变、
  900s 点无 kill、四框架 running、扫码后无需再次扫码
- 发布资料：RELEASE-v1.1.2.md 升 2.2.276、verification-log 记 V-2026-12-08-018、
  README / release-checklist 版本口径同步到 2.2.276（443）

## 2.2.275（2026-12-08）

- 本轮设备修复：
  - AstrBot 平台端口冲突：修正平台端口探测与占用处理，避免端口冲突导致平台无法启动
  - 协议端重启彻底化：重启流程确保只保留单组 QQ 进程，并清理孤儿 dbus 会话，不再残留双实例
  - 6 个自愈脚本内置：自愈脚本随 APK 内置，设备上缺失/被删时启动自动补装（真机 6/6）
  - `.state` 相位回写：框架真实状态（running / stopped / failed）回写 `.state.json` 的 `phase`，
    界面不再残留旧相位
  - runner 路径校验：拉起框架前校验 runner 路径存在与可执行，路径失效时明确报错而非静默失败
  - 更新检查分支修复：更新检测 / 热更新默认分支从不存在的 `v2-embedded-runtime` 改为实际存在的 `main`
- 版本元数据：version.json（version=2.2.275 / code=442 / versionCode=442）；
  apk_src_v2/AndroidManifest.xml（versionName=2.2.275 / versionCode=442）
- v1.1.2 发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 442 > 441，不卸载、不清用户数据）
- 发布资料：RELEASE-v1.1.2.md 升 2.2.275、verification-log 记 V-2026-12-08-017、
  README / release-checklist 版本口径同步到 2.2.275（442）
- 真机验证（2.2.275）：四框架 running、QQ online、qq 单组、6199 单监听、自愈脚本 6/6、.state 相位回写实测

## 2.2.274（2026-12-08）

- 版本元数据修正：version.json 的 `code` / `versionCode` 统一为 441（发布件 versionName=2.2.274 / versionCode=441），
  仓库副本同步（apk_src_v2/AndroidManifest.xml versionName=2.2.274 / versionCode=441），保证可复现 v1.1.2 发布构建
- v1.1.2 发布构建：full.apk / single.apk / frameworks.zip 三件套，debug 签名（CN=Botagent），
  与 v1.1.1 发布包同证书，可覆盖升级（versionCode 441，不卸载、不清用户数据）
- 发布资料补齐：RELEASE-v1.1.2.md 入仓 docs/releases/、verification-log 记 V-2026-12-08-016、
  README / release-checklist 升版 v1.1.2（2.2.274）

## 2.2.272 ~ 2.2.273（2026-12-07 ~ 12-08）

- 能力共享协议 v1「主人身份共享」（qq_bot.py）：
  - 能力桥 / 插件中间人 dispatch 携带 sender 上下文 `{role: owner|member, name?}` 与 `bot.self_id`
  - 主人按 config.json 的 owner_uid（OWNER_UID）判定：仅主人映射 owner，群管理员不自动升级，
    避免把 AstrBot 管理权放开
  - 入队消息携带发送者昵称与机器人 uin，QQ 消息里 sender 的 card/nickname 归入 `sender.name`
- 插件市场「可共享」标签（market_astrbot.py / webui.py / console.html）：
  - 新增 `GET /api/plugin_share?framework=astrbot[&refresh=1]`：扫描 AstrBot 已装插件目录，
    统计插件注册的消息命令（@filter.command / filter.command_group / CommandFilter / register_command），
    返回 `{ok, framework, plugins:{<插件目录>:{shareable, commands}}, scanned_at}`
  - 结果内存 + 磁盘双缓存（files/aibot/plugin_share.json，TTL 60s），扫描上限 2000 文件、单文件 256KB；
    只统计文本消息命令，LLM 工具与图片返回不在共享协议内
  - 已装列表与市场条目补 shareable/commands/installed_dir；console 显示「可共享 · N 命令」/「无命令」标签，
    并新增「只看可共享」筛选；接口失败静默降级（不显示 tag，不误报「无命令」）
  - 未安装插件本地无代码可预判，市场条目显示「装后检测」：安装后自动扫描出标签，不是「无命令」
- 真机 2.2.273：versionName=2.2.273 / versionCode=440；`/api/plugin_share` 实扫 4 个已装插件
  （livingmemory 1 命令、proactive_chat 9 命令、meme_manager 1 命令、arkstar_bridge 无命令）

## 2.2.269 ~ 2.2.271（2026-12-07）

- 修复「抓图机制冲突」：旧版以 root 启动的 qq_bot 残留进程（ppid=1）不会随 App 升级退出，
  两份 qq_bot 同时跑每小时抓图轮换/抢协议端连接（日志里几分钟就抓一次图）
  - ProcessJanitor 新增 root 孤儿清理：有 root 时用 su 清掉 uid=0、启动时间早于当前 App 的
    qq_bot.py / prefetch.py 残留（按启动时间比较，避免误杀当前进程）
  - 用「伪造 root 残留进程」真机验证：冷启动后被清理（JANITOR root orphan killed），
    补齐后仅保留 1 个 qq_bot 实例
- 说明：表情包插件 auto_collect/semantic 默认关闭，与宿主抓图无直接冲突；
  之前现象是宿主自身双实例导致

## 2.2.263 ~ 2.2.268（2026-12-07）

- 修复插件页「无法加载数据/资源」：
  - 插件页改走 AstrBot 官方 dashboard 路由（dashboard 上下文加载，数据接口鉴权正常）
  - iframe 高度修复：从固定 150px 撑满视口（同时设置祖先容器高度），资源广场/表情包管理可满屏显示、可滚动
- 修复面板页「划不动」：Dashboard 固定视口布局无滚动容器，注入 #app/.v-main overflow:auto 修复
- 修复「点插件打开面板跳对话页」：打开前校验框架运行状态；加载失败提示并回扩展页
- 修复 dashboard 自动登录回归：移除会干扰登录态的全局鉴权注入，token 注入后直接导航到目标页
- 说明：表情包「资源广场」远程资源目录首次加载较慢（10~30s，插件自身远程源），非宿主问题

## 2.2.261 ~ 2.2.262（2026-12-07）

- 修复「点插件打开面板跳对话页」：打开前校验框架运行状态；面板加载失败时提示并回到「控制→扩展」而不是跳回对话页
- 修复「框架面板页面划不动」：AstrBot Dashboard 为固定视口布局（body 高度=视口高、无滚动容器），
  加载后注入滚动修复（#app/.v-main 等 overflow:auto），真机验证 Dashboard 可正常上下滑动

## 2.2.260（2026-12-07）

- 修复「协议端起不来」：旧账号配置导致启动保护误判
  - 现象：napcat 配置目录残留测试账号 onebot11_*.json 时，脚本按字母序取到旧账号，
    与 .bot_uin 锁不一致 → 打印「账号不一致…已中止」并退出，协议端永远起不来
  - 修复：优先使用 .bot_uin（上次登录账号）；没有锁时才取最新的 onebot11 配置；
    不再因旧配置存在而中止启动
- 真机验证：清理旧账号配置后协议端正常拉起（QR 正常显示），新逻辑冷启动直接可用


## 2.2.258 ~ 2.2.259（2026-12-07）

- 新增「刷新状态」按钮（两处）：
  - 概览 → 运行状态卡片：手动刷新服务/QQ/协议端状态、框架列表、面板与插件控制台
    （点击后 toast「运行状态已刷新」）
  - 扩展 → 框架卡片：手动刷新框架列表、运行状态、面板信息与插件控制台
- 真机验证：两个按钮均显示在对应卡片右上角，点击后 toast 正常，状态重新拉取


## 2.2.257（2026-12-07）

- 低内存启动快路径：预装标记与依赖标记都已完成时，App 冷启动直接结束预装阶段，
  不再做任何解包/依赖检查（2GB 环境冷启动不再卡在「准备阶段」）
- 2GB 实验性压测（模拟可用内存≈1.9~2.1GB）通过：
  冷启动 + 四框架能力模式全部 running，Dashboard/插件页可打开，90 秒稳定性采样无 OOM


## 2.2.253 ~ 2.2.256（2026-12-07，v1.1.1）

- 录屏前回归修复：
  - 预装全部就绪后静默完成，不再出现「内置框架准备完成（有提示）」
  - pid 记录失真但端口在监听时（Yunzai），状态按端口可达判定 running 并清过期错误
  - AstrBot Dashboard 统计警告修复：proot 下 /proc/stat 不可读导致 psutil 抛错，
    启动前给 stat_service 打 CPU 补丁（CPU 显示 0，其余统计正常）
  - 框架卡片「打开面板」按钮改为整行宽按钮（不再被挤成两行）
  - 面板规则修正：AstrBot/Koishi 停止时隐藏按钮，不再误显示「无面板」
- 发行准备：v1.1.1 全内置版 / 单机版 / 框架包


## 2.2.251 ~ 2.2.252（2026-12-07）

- 插件页改为「独立内容页直载」，彻底解决窄屏自适应问题：
  - 不再走 dashboard 的 `/#/plugin-page/<plugin>/<page>` 外壳路由
  - 宿主用 dashboard.jwt_secret 自签 `plugin_page_asset / page_session` token，
    拼出 AstrBot 官方内容地址 `/api/v1/plugins/<plugin>/views/<page>/_t/<token>/`
  - token 在路径中，页面内 css/js/图片等相对资源自动继承，无需改写资源 URL
  - 插件页拿到整屏视口，自身响应式布局生效（真机 LivingMemory 满屏正常渲染）
  - 通用：任意插件、任意页面（来自 /api/plugin/get 动态发现）
- 回退之前的宽度/高度注入 hack；面板（dashboard 根页）仍走 JWT localStorage 注入


## 2.2.241 ~ 2.2.250（2026-12-07）

- console 兜底与诊断：`window.__ARK_UI` 版本标记、`ARKUI=` logcat 探针、DOM dump，
  确认 WebView 加载当前页面；NoneBot2/Yunzai 卡片「无面板」按钮已在真机生效
- 插件页自适应多轮尝试（高度注入 / 宽视口 / 白底）后收敛为最小干预：
  - 只把页面底色改白（避免宿主深色背景露出黑边），布局交给插件页面自身
  - 关闭宽视口模式（对 AstrBot dashboard 插件页反而破坏布局）
  - 结论：AstrBot 插件页是桌面布局，窄屏 WebView 下部分插件内容显示不完整；
    后续建议做「插件页独立窗口/外部浏览器打开」或等插件自身响应式
- 端口发现与面板探测保持 2.2.240 行为（4100 插件控制台可发现、面板 API 正确）


## 2.2.241（2026-12-07）

- console 页面载入调试：`window.__ARK_UI` 版本标记 + logcat `ARKUI=` 探针，
  确认 WebView 加载的是当前版本页面（2.2.241 已验证）
- console 末尾内联脚本再次兜底：把 NoneBot2/Yunzai 的「打开面板」替换为「无面板」
  （MutationObserver 持续生效）
- 去除触发 d8 内部错误的 ValueCallback 泛型类（改为 console.log 输出）


## 2.2.237 ~ 2.2.240（2026-12-07）

- 端口发现加固（插件自带控制台）：
  - root 扫描拆两步：先拿 LISTEN 端口（必须成功），再单独做 inode→pid 归因（失败不影响端口）
  - 真机结果：ports_scan.json = method:root，成功发现 4100；plugin_ui 再按 HTTP title 补提示
    → UI 显示「127.0.0.1:4100 · 主动消息管理端」，可直接打开
  - socket 扫描保留兜底；框架进入 running 后自动触发一次扫描
  - 新增调试动作 `--es fw 'scanports'`
- 面板能力与刷新：
  - /api/framework_panel 支持 refresh=1 跳过缓存，TTL 10s
  - 前端切到扩展分组/面板缺失时强制刷新并重试
  - 框架列表直接下发 panel/panelNote（AstrBot/Koishi 有面板，NoneBot2/Yunzai 无）
  - Java 侧 DOM 兜底（MutationObserver）把无面板框架的按钮替换为「无面板」
- 插件页高度：AstrBot Dashboard 插件页 iframe 注入 height/minHeight 修正（打开后 1.5s 再修一次）
- 修复：pid 记录失真但端口在监听时（Yunzai），列表按端口可达判定为 running 并清掉过期错误
- 修复：console 页面 URL 增加 `?v=<版本>`，避免 WebView 跨版本缓存旧界面


## 2.2.229 ~ 2.2.236（2026-12-07）

- 新增「插件自带控制台适配」（完全动态，无插件白名单）：
  - AstrBot 插件页面：优先调 `/api/plugin/get`（Bearer JWT）拿真实 pages，
    回退扫描 pages/views（任意深度 index.html、顶层 html），全部插件全部页面
  - 支持任意数量插件 × 任意数量页面：多页选择层、全局「插件控制台」列表
  - 页面直达：`/#/plugin-page/<插件>/<页面>`，WebView 内打开
- AstrBot / Koishi 面板「免登录打开」：
  - 宿主自签 dashboard JWT（cmd_config.dashboard.jwt_secret），注入 WebView localStorage['token']
  - AstrBot 启动前关闭强制改密（password_change_required=false）并写入宿主管理的 pbkdf2 密码
  - 实测：AstrBot Dashboard 直接进入；插件页（LivingMemory 知识图谱、meme_manager 表情包）正常渲染
- 框架面板能力探测 `/api/framework_panel`：
  - AstrBot/Koishi 有面板；NoneBot2（健康 JSON）/Yunzai（GitHub 占位页）显示「无面板」灰色按钮
- 端口发现（插件独立控制台）：
  - Java PortScanner：root 优先 /proc 精确扫描，无 root 时 socket 探测候选段；结果写 ports_scan.json
  - plugin_ui 优先读该文件；排除宿主/桥/redis 噪声；HTTP title 作为提示
  - 已知限制：root 归因与 socket 扫描在真机上偶发为空，待下一轮加固
- 修复：多框架同时启动端口冲突（Koishi 撞 AstrBot 6186）→ 全局唯一端口分配 + 启动后 LISTEN 校验
- 修复：框架自动安装完成后误报「安装出错」→ 预装 done 只提示完成，过期 error/failed 状态自动清理
- 节流：插件列表 30 条上限、插件控制台 20 条起步 + 展开全部


## 2.2.228（2026-12-07）

- 新增「低配设备框架休眠」（门控开启）：
  - 判定：ramTotalMB <= 4200 或 tier B/C 才默认开启（S/A 设备默认关，可在设置手动开）
  - 仅对「仅能力」框架生效：空闲 10 分钟（可调 1~120）自动 stop 释放内存，接管框架永不休眠
  - capability dispatch 命中休眠框架 → 自动唤醒（最多等 90 秒），首次调用慢几十秒属预期
  - 休眠状态用独立 marker 持久化，避免 stop 线程异步回写覆盖；UI 显示「已休眠（调用自动唤醒）」
  - 设置页新增开关与门控说明（等级 / 内存 / 阈值）
- 调试入口：`--es fw 'tier:B'`（强制等级）、`idle:<id>`（立即检查）、`sleep:<id>`（立即休眠）
- 实测内存地板（MI6 LineageOS）：
  - App（Java + webui + qq_bot）PSS 62~95MB
  - 协议端容器（Linux QQ + NapCat + Xvfb + node）RSS 430~540MB
  - NoneBot2 +51MB / Koishi +58MB（heap 192 上限）/ AstrBot +257MB
  - 结论：3GB 设备可跑「内置机器人 + 0~1 轻框架」；4GB 舒适；2GB 不可行
- 真机验证：sleep → marker/status sleeping；dispatch 8.5s 自动唤醒成功；自动 sweep 45s 内休眠


## v1.1.0 去敏重建（2.2.227）

- 去敏：移除 qq_bot.py 内置个人群号默认值、清空 qq_sys_groups.json、webui 遗留硬编码群号/群名、文档内群号
- 清理源码中残留的运行时 caps.json（发布包不再带旧注册表）
- 发布件重新打包（2.2.227），SHA256SUMS/发布说明同步


## v1.1.0 / 2.2.226（2026-12-07 发布）

- 发布 v1.1.0：全量回归 802 PASS / 0 FAIL，preflight 全过
- 市场修复：已安装状态缓存失效（Koishi 记录 mtime 参与）、版本以安装记录为准
- 市场列表条目补充 installed/installed_version 字段
- 发布说明重写为 RELEASE-v1.1.0.md；截图更新（对话内容已模糊）


## 2.2.225（2026-12-06）

- 聚合市场「已安装」状态同步：
  - 后端：AstrBot/Koishi 市场列表/详情条目新增 installed / installed_version
    （按 plugin 目录名、metadata name、归一化 repo 三路匹配；30s 缓存 + 目录 mtime 失效）
  - 前端：已安装卡片显示绿色「已安装」徽章、安装按钮禁用；版本差异显示「可更新」
  - 安装成功（含宿主安装）乐观标记，无需刷新
- 真机验证：meme_manager（已装 5.5.2）在市场显示「已安装」，LivingMemory 同样显示


## 2.2.224（2026-12-06）

- 聚合市场：插件卡片恢复描述（`item.desc`，最多 2 行省略，含 contain:content 保持性能）
- 控制→扩展：框架卡片增加固定简介（AstrBot/Koishi/NoneBot2/Yunzai 各自一句话）
- 市场兼容提示按 AstrBot 4.30.3 显示


## 2.2.223（2026-12-06）

- 内置 AstrBot 升级：4.26.7 → 4.30.3
  - 源码/PyPI sdist 重建，依赖闭包 150 pins + 151 wheels（含 uv）
  - 能力桥零改动兼容（4.30.3 pipeline/事件符号全部通过）
  - console.json 按 4.30.3 新配置结构更新；宿主 ensureAstrBotModel/Platform 适配（agent.provider_id、default id）
  - 实测：meme_manager 5.5.2（要求 >=4.28.2）安装成功并加载；3 个旧插件全部正常
  - 资源代价：fwpkg 74→144MB，容器约 2.0→4.3GB；AstrBot 进程 RSS ~257MB（与旧版相当）
- 市场兼容标注自动按 4.30.3 判断，绝大多数插件恢复可装


## 2.2.222（2026-12-06）

- 新增「宿主安装」：框架未运行时也能从聚合市场下载安装 AstrBot 插件
  （下载 → 剥顶层解压 → metadata 校验 → uv/pip 装依赖 → 重启框架生效）
  真机验证：AstrBot 停止状态下安装 proactive_chat 成功，启动后插件正常加载
- 新增市场兼容性标注：按插件 astrbot_version 对比本机 AstrBot 版本，
  不兼容显示「需升级 AstrBot」并禁装（内置 4.26.7，市场部分插件要求 4.28+）
- 修复：插件依赖安装被 PEP 668（EXTERNALLY-MANAGED）拦截
  - provisioning 自动清理 EXTERNALLY-MANAGED
  - astrbot/nonebot2/yunzai 启动环境注入 PIP_BREAK_SYSTEM_PACKAGES=1 + 清华源
- 调试：新增 `--es fw hostinstall:<marketId>|<name>|<url>|<repo>` 便于验证


## 2.2.221（2026-12-06）

- 设备/CPU 探测：新增 deviceProfile() 桥（SoC / CPU 型号 / 核心数与大核数 / 最大频率 / 内存 / 存储 / ABI / Android）
- 设备分级 S/A/B/C + maxFrameworks 建议（S=4、A=2、B=1、C=0）；阈值按真机读数校准
- 设置→关于 显示设备信息与等级徽章；扩展页顶部显示"建议最多 N 个框架（当前运行 M）"；引导页显示本机推荐
- 新增 docs/device-compat.md：硬性门槛 + 按 CPU 型号(S/A/B/C 档) + 各框架内存占用 + 推荐组合
- 实测：MI6（msm8998/8核大核4/5.6GB/arm64-v8a/Android 11）→ S 档


## 2.2.219（2026-12-06）

- 4GB 内存模拟真机验证（6GB 机 + 2GB tmpfs 压低可用内存）：
  - 全新安装（pm clear）：容器自动创建（无需点按钮）+ .ark_ready 标记，1.4G rootfs 完整解压
  - 四框架依赖：astrbot 43.5s / koishi 44.1s / nonebot2 7.8s / yunzai 45.4s，全部 ok=true
  - 四框架（仅能力）启动 ok=true；四路能力分发全部成功
- 修复：升级后旧界面（files/web 热更新加版本校验，不一致自动改名 web.stale.*）
- 修复：全新安装无人建容器（onCreate + setup 页自动 containerCreate）
- 修复：容器被并发 create 互相删目录（AtomicBoolean CREATING 互斥）
- 修复：容器解压未完成被判 ready（.ark_ready 标记 + 体积兜底）
- 修复：uv 硬链接失败回退 pip 300s（UV_LINK_MODE=copy + wrapper 默认 copy）
- 新增：setup 页容器创建进度显示


## 2.2.213（2026-12-06）

- 四框架混合模式验证通过（AstrBot 接管 + Koishi/NoneBot2/Yunzai 仅能力）：
  multi 返回 ok=true，四个能力全部 dispatch 成功
- capability 就绪判定三连修：
  1. 桥 /health 探测（不再等全量注册）
  2. 启动 20s 宽限期（进程 pid 写回前不再误判退出）
  3. queued/waiting-protocol 等过渡态持续等待（takeover 等协议端）
- Yunzai capability 超时 600s、其余 180s；multi 支持最多 4 个框架
- 新增 docs/4gb-test-plan.md（4GB 真机测试清单）


## 2.2.203（2026-12-06）

- 四框架能力桥补齐：NoneBot2（6196）/ Yunzai（6195）新增 /health + /cap/dispatch + 注册循环；
  虚拟 Bot / 合成事件驱动命令管线，capability 模式不连 OneBot
- 关键修复：宿主 _call_cap 未发送 X-Token → 框架桥返回 403 → 所有能力调用"没有能力命中"
  （补 _host_token/_cap_headers，token 与启动框架时注入的同源）
- 验证：broker "ping" → nonebot2:dispatch 回复 pong；
  broker "#状态" → yunzai:dispatch 回复真实状态；3001 连接 0（仅能力模式）
- 诊断：/api/cap/dispatch 失败时返回 debug（names/checks/skipped/module 信息）
- 磁盘：构建脚本增加自动清理旧产物（防 D 盘爆满）


## 2.2.197（2026-12-06）

- 框架「接管 / 仅能力」双模式：
  - 仅能力：框架不接 OneBot/QQ 消息（3001 连接数 0），只跑进程 + 能力桥；不等待协议端
  - 接管：行为不变（连 NapCat 处理消息）
  - AstrBot：仅能力时关闭 aiocqhttp 平台（匹配 id/type 兼容数组/字典结构，启动后复查 6199）
  - Koishi：包内新增虚拟 bot（arkstar-vcap），注册与命令分发不再依赖 OneBot adapter
- 真机验证：AstrBot 仅能力 6199 无监听、registry 正常、/help 分发成功；Koishi 仅能力 3001=0、registry 正常、broker echo 命中
- 框架启动进度条（phase/phaseText/progress/elapsedMs）
- 记录：NoneBot2 / Yunzai 暂无能力桥（能力共享仅覆盖 AstrBot + Koishi）


## 2.2.192（2026-12-06）

- 修复：`RuntimeManager.log()` 自递归导致 HEAL 阶段 StackOverflowError（改成 act.uiLog）
- 修复：自愈/自动启动协议端无限递归（IN_HEAL/STARTED 守卫 + 60s 冷却）
- 框架启动进度：frameworkStatus 增加 phase/phaseText/progress/elapsedMs/error；
  控制台卡片显示进度条（queued 10 → spawning 30 → waiting-port 70 → health 90 → running 100）
- 协议端就绪判定：6099+进程视为运行；QQ 未登录不再反复触发自愈
- UI：底部「市场」→「聚合」；左右方向切换动画 320ms/±12px；动画速度整体放慢
- 真机验证：启动 90 秒无 StackOverflow；AstrBot 启动进度条显示「等待协议端（3s）10%」


## 2.2.184（2026-12-06）

- 动效：新增非线性缓动运动系统（fast 150/base 220/slow 300ms；
  ease-standard(0.2,0,0,1)、ease-enter(0.22,1,0.36,1)、ease-exit(0.4,0,1,1)、ease-spring(0.34,1.56,0.64,1)）
- 落地：tab/页面进场（opacity+translateY 220ms）、胶囊 scaleX spring、按钮 :active、
  分组卡片 20ms stagger（前 8 张）、弹窗/Toast scale+opacity
- 性能：真机 tab 切换 Janky 7.41%（50th 7ms / 95th 19ms / 99th 23ms），达到 ≤10% 目标
- 约束：只动 transform/opacity；reduced-motion 全关；#main 不做动画


## 2.2.183（2026-12-06）

- 设计语言：扁平圆角（20px 卡片 / 14px 按钮输入 / 胶囊 999px / 1px 描边替代阴影；无渐变/模糊）
- 动画：全部过渡动画移除（tab/页面瞬切），只保留按钮 :active 微缩放
- 性能：控制页 6 分组惰性渲染（默认 DOM 205→~27 标签）、市场/设置页首次点击才挂载
- 性能数据（真机 gfxinfo，动画去掉后）：99 分位 21~24ms（历史 300ms）；滚动 Janky 小样本 10~28%
- 修复：WebView 层类型改回 NONE（整层离屏合成导致卡顿）；dpkg 抢锁、validateRoot、uv 自举


## 2.2.180（2026-12-06）

- 原生 UI（v1.2）M2/M3：对话页（ListView 气泡/发送/自动滚动/长按复制，走 `/api/stream`）
  控制页首版（状态卡、接管切换、框架列表启停直接调 Frameworks、模型入口）
- 设置页新增「试用原生界面（测试）」入口；经典界面保持默认
- 已知：无 AndroidX（ListView 替 RecyclerView）、聊天不持久化、市场/设置仍占位

## 2.2.179（2026-12-06）

- 原生 UI 骨架：NativeMainActivity（4 tab 占位）+ NativeApi（HTTP 客户端）+ 设置页入口
- 方案文档 docs/native-ui-plan.md


## 2.2.178（2026-12-06）

- 性能：去 blur/大阴影/渐变、轮询合并降频、DOM diff、content-visibility、WebView 硬件层
  - 真机 gfxinfo：Janky 32.6% → 14.8%，95 分位 73ms → 19ms，99 分位 300ms → 25ms
- 修复：dpkg/apt 抢锁导致依赖失败；validateRoot 误判删 root；uv 自举加速依赖
- 对外发布改为 debug 签名（用户要求，可直接覆盖升级）
- 已知：首启自动预装约 5-7 分钟（待 uv/锁修复复测）；Janky 未达 ≤10%；4GB 长稳未测


> 规则：每个版本一行一条，注明版本号/日期/变更/影响范围/验证方式。
> 详细审计见 `docs/audit/<日期>/`；发布件校验见 `release/SHA256SUMS.txt`。

## 2.2.171（2026-12-06）

- **P0 修复：框架安装并发冲突**
  - 现象：连续点击多个框架「导入」→ 并发解压同一容器/临时目录 → `tar: Error is not recoverable`
  - 修复：`Frameworks` 全局安装锁（第二个请求返回「正在安装 X，请稍候」）；安装前清理残留 root；运行中禁止安装；安装中禁止启动/重启协议端
  - 验证：真机顺序导入 4 个内置框架全部成功 + 全量测试
- **P0 修复：全内置版内置包不可见**
  - 根因：Android AssetManager 读不到 `assets/frameworks/` 子目录
  - 修复：框架包平铺打包到 `assets` 根；扫描根目录 + 固定候选兜底；安装根路径优先
  - 验证：`scanimport` 返回 4 项；真机导入 NoneBot2 成功
- 审查记录：`docs/audit/2026-12-06/java-audit-2026-12-06.md`

## 2.2.170（2026-12-06）

- 全内置版框架包平铺 assets 根（修复内置包不可见）
- 新增调试动作 `--es fw "scanimport"`
- 验证：真机 scanimport 返回 astrbot/koishi/nonebot2/yunzai 4 项

## 2.2.169（2026-12-06）

- assets 扫描增加固定候选兜底 + `builtinError` 诊断

## 2.2.168（2026-12-06）

- 初版 assets/frameworks 扫描（真机验证失败：子目录不可见）

## 2.2.167（2026-12-06）

- v1.1 Beta 正式签名（CN=Arkstar Host, RSA 4096, SHA-256 `71be6e45…`）
- README 重写、发布检查清单、截图脱敏
- 四框架聊天对齐（AstrBot/NoneBot2/Koishi/Yunzai）、能力共享、事件技能

## 2.2.166（2026-12-06）

- 多框架同时启动调试动作 `multi:<id1>,<id2>` + 内存保护（<300MB 拒绝）

## 2.2.165（2026-12-06）

- Yunzai AI 聊天插件 + 自动写入宿主 host/token

## 2.2.164（2026-12-06）

- NoneBot2 普通消息 AI 聊天（走宿主 Agent 接口）

## 2.2.163（2026-12-06）

- 框架在线状态真实化（livePid + cmdline/端口校验、列表去重、顶栏 10s 轮询 + 模式重读）

## 2.2.162 / 2.2.161（2026-12-06）

- 框架状态存活校验；Koishi arkstar-ai 插件配置形状修复（对象 vs 数组）

## 2.2.160（2026-12-05）

- Python `agent_reply` 统一链路 + `POST /api/agent/chat`；Koishi arkstar-ai 插件

## 2.2.159（2026-12-05）

- AstrBot 平台/模型自动注入（platform 数组为空、provider 为空两个根因）

## 2.2.158（2026-12-05）

- AstrBot platform 配置写入（6199 监听）

## 2.2.157（2026-12-05）

- NapCat 反向 ws 自动配置（AstrBot 接入）

## 2.2.156（2026-12-05）

- v1.1 Beta 初版：插件市场（AstrBot/Koishi）、能力桥 v1、中间人、事件技能、共享文件夹、4 tab 控制台
