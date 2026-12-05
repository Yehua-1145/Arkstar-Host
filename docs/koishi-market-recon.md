# Koishi 插件市场接入 / 安装机制调研（源码实证）

> 对象：`D:\buildtest\assets\frameworks\koishi.fwpkg`（tar.gz 解压）= Koishi **4.18.11** + `koishi-plugin-adapter-onebot@6.9.5` + Node **v24.11.1**；run 阶段包根 bind 到 `/opt/koishi`。fwpkg 内文件行号稳定；`apk_src_v2` 的 Java 正被其他任务改动，按符号名引用。

## 1. 结论：不能开箱直装，但补两处 + 自举 npm 后可装（有条件）
- 三个硬卡点：① 容器**没有 npm**（`install-node.sh:41-43` 装完 Node 后删掉 `lib/node_modules/npm`、`bin/npm|npx|corepack`）；② `index.js` **写死 require**，市场新装包不会被加载；③ `data/arkstar.json` 只有 help/admin/echo/schedule 四个开关，改它引入不了新包。
- 可行链路（已用本机 Node 24 全流程跑通）：自举 npm 11 → `npm install --prefix /opt/koishi/ext` → `index.js` 加 10 行动态加载 → 写 `data/arkstar.json` 的 `plugins.extra` → 重启框架。

## 2. 我们当前的插件加载机制（写死 require + 4 个开关）
- `index.js:215-233` 无条件 require 并 `app.plugin()` server/database-memory/console/http/adapter-onebot；`index.js:235-247` 仅按 `cfg.plugins.*` 决定 4 个固定包：
```js
if (plugins.help) { try { app.plugin(load(require('@koishijs/plugin-help')), {}) } catch (e) { log('help plugin skipped:', e.message) } }
```
- 配置链路：`index.js:56-61` 内置 `plugins` 默认值、`:94-95` 合并 `data/arkstar.json`（fwpkg **不含 data/**，运行时由宿主写）；`console.json:2` `"file":"data/arkstar.json"` 是**宿主 UI 的配置 schema**，`:55-64` 的 `plugins.*` 四个字段就是注入进这个 JSON 的布尔开关。
- 结论：新增插件**必须改 index.js**（或改造桥内加载器），只改 data 无效。建议补丁（实测：绝对路径 require + `app.plugin()` 后命令已注册）：
```js
const EXT = path.join(__dirname, 'ext', 'node_modules')   // 市场插件独立目录，不动随包 node_modules
for (const it of cfg.plugins.extra || []) {
  const name = typeof it === 'string' ? it : it.package, conf = (it && it.config) || {}
  try { app.plugin(load(require(path.join(EXT, name))), conf); log('plugin loaded:', name) }
  catch (e) { log('plugin load failed:', name, e.message) }   // 单个失败不影响启动
}
```

## 3. 市场数据源：官方 `registry.koishi.chat/index.json`（npm 派生快照）
- 官方 `@koishijs/plugin-market@2.11.12`（`lib/node/index.js:448`）文档串给出搜索源：全球 `https://registry.koishi.chat/index.json`、大陆 `registry.koishi.t4wefan.pub/index.json`。实测主源 200、**5,517,743 B**、3.6~13.5 s（Cloudflare，带 `ETag` / `CF-Cache-Status: HIT`）；`koishi-registry.yumetsuki.moe/index.json` 同内容 3.59 s 更快可做回退；`koi.nyan.zone/registry/index.json` 11 MB（更大，字段可能不同）。**query 参数被忽略（无服务端搜索/分页）**→ 宿主全量拉、本地过滤、缓存（30 min + 磁盘 + If-None-Match）。
- 顶层 `{"version":6,"time":…,"total":4949,"objects":[…]}`；真实条目（截断）：
```json
{"package":{"name":"koishi-plugin-adapter-onebot","version":"6.9.5","description":"OneBot Adapter for Koishi","date":"2026-10-08T06:48:55.906Z","links":{"npm":"…","homepage":"…","repository":"…"}},
 "shortname":"adapter-onebot","downloads":{"lastMonth":1649},"verified":false,
 "manifest":{"description":{"en":"…","zh":"…"},"service":{"required":[],"optional":[],"implements":["adapter"]}},
 "category":"adapter","rating":5.288883109555678,"portable":false,"installSize":143118,"publishSize":89552}
```
- 4949 条中 zh 描述 4846 条；`verified` **仅 85 条，语义是「包名以 `@koishijs/plugin-` 开头」**（`@koishijs/registry` Scanner：`verified = official`），**不是审核/信任**。该 JSON 由 npm 搜索 `/-/v1/search?text=koishi+plugin&size=250&from=N` + 逐包 packument + `peerDependencies.koishi` 与 `"4"` 相交过滤生成 → 只保证 4.x 大版本，**不保证 4.18.11**。官方 market 插件本身要求 `ctx.loader.writable`（json/yaml 配置）+ 包管理器，我们没有 loader，**不能直接复用**，只能借它的数据源。
- 兜底：npm 官方搜索 `https://registry.npmjs.org/-/v1/search?text=keywords%3Akoishi&size=250&from=0`（实测 total=4500；`from` 翻页有效、`size≤250`；字段 `downloads{monthly,weekly}`、`package{name,version,description,links,date}`、`score`；无显式排序=relevance）。`text=koishi-plugin-` 的 total=313299 是全文噪声；`registry.npmmirror.com/-/v1/search` 索引稀疏（`-echo` 仅 11 条）不要用。
- **推荐**：列表/搜索/详情用官方 JSON（有中文描述、category、service 依赖、月下载）；安装前查 `https://registry.npmmirror.com/<pkg>/latest` 的 `peerDependencies.koishi` 做真实兼容判定；短名→包名按官方规则（`foo`→`@koishijs/plugin-foo`|`koishi-plugin-foo`；`@s/foo`→`@s/koishi-plugin-foo`）。

## 4. 安装：容器内无 npm → 自举 npm 11 → 装到 `/opt/koishi/ext`
- 现状：无 npm（见 §1）。npm **12.2.3 要求 node `^22.22.2||^24.15||>=26`，24.11.1 不满足**；**npm 11.21.3** engines `^20.17.0 || >=22.9.0` ✓（官方 Node tar 本来自带 npm 11，只是被安装脚本删了）。
- 自举（建议两条都做）：(a) 改 `install-node.sh:41-43`：只删 `include/ share/man share/doc`、保留 npm（+约 12 MB rootfs，长期解）；(b) 现场补：`curl -fL -o /tmp/npm.tgz https://cdn.npmmirror.com/packages/npm/11.21.3/npm-11.21.3.tgz`（实测 3,023,371 B，registry 302→cdn）→ `tar -xzf /tmp/npm.tgz -C /opt/node24/lib/node_modules`。`/opt/node24` 在 rootfs 不在 bind，容器重建会丢 → 每次装前探测/补齐。
- 安装命令（容器内、run 阶段 bind 视图；§6 的 exec 必须带 `root→/opt/koishi`）：
```sh
export PATH=/opt/node24/bin:$PATH     # prootEnv() 的 PATH 只有 /usr/sbin:/usr/bin:/sbin:/bin
/opt/node24/bin/node /opt/node24/lib/node_modules/npm/bin/npm-cli.js install \
  --prefix /opt/koishi/ext koishi-plugin-chess@4.3.0 \
  --registry=https://registry.npmmirror.com --no-save --no-audit --no-fund \
  --package-lock=false --legacy-peer-deps
```
- 实测（本机 npm 11.16 同参数）：chess 1 s/31 KB；adapter-onebot 1 s/2 包（拉 `qface`）。`--legacy-peer-deps` 防止在 ext 里重复装 `koishi`；插件 `require('koishi')` 沿 `ext/node_modules → /opt/koishi/node_modules` 命中本体（已实测从 ext 目录加载成功）。
- 为什么 `--prefix /opt/koishi/ext`：不重写随包 `package.json`/`package-lock.json`（187 包）、不触发 npm reify 重算/剪枝；卸载=删目录；`ext` 在 bind 的 root 里**持久化**。装前先装到 `ext.tmp` 再 `mv`（npm 写盘非原子，防断电半装）。
- 热加载：**可行**。实测 `app.start()` 后再 `app.plugin()` 立即生效（命令已注册）、`fork.dispose()` 立即卸载；但 v1 建议装完 stop+start 最稳，热加载留给桥 `/cap/plugins/load|unload` 二期。

## 5. 配置写入 / 启用 / 卸载
1. 启用：宿主写 `frameworks/koishi/data/arkstar.json`（run 时 bind 到 `/opt/koishi/data`，见 `Frameworks.bindsFor()`）加 `plugins.extra:[{"package":"koishi-plugin-chess","config":{}}]`；想从控制台改就在 `console.json` 加一个 textarea 字段。
2. 生效：Android `Frameworks.stop()+start()`（JS 桥 `frameworkStop/frameworkStart`）；桌面 `POST /api/framework/stop|start`。
3. 已装列表：扫 `/opt/koishi/ext/node_modules/*/package.json`（含 scoped）读 `name/version/description`，与 `plugins.extra` 比对得 enabled/版本。
4. 卸载：`node npm-cli.js uninstall --prefix /opt/koishi/ext <pkg> --no-save --package-lock=false`（或 `rm -rf ext/node_modules/<pkg>`）→ 删 `plugins.extra` 对应项 → 重启；插件自己的 `data/` 数据要用户确认后再删。

## 6. 宿主需要加的桥方法 / API
- **Java（apk_src_v2，容器侧唯一执行者）**：已有 `Container.run(argv,timeoutSec,ui,extraBinds,workdir)`；run 阶段的 bind 表是 `Frameworks.bindsFor(ctx,id,c,workdir)`（`root→workdir` + `data→workdir/data`）。**新增** `Frameworks.exec(ctx,id,argv,timeoutSec,c,ui)` = `c.run(argv,timeout,ui,bindsFor(…),workdirOf(mf))`（与启动同视图，写 `/opt/koishi` 即落宿主 `root/`），退出码照 `installPackage` 的 `[FW_RC]` 尾标记。再在 `MainActivity` 的 `framework*` 桥旁加 `frameworkMarketInstall(id,pkg,ver)` / `frameworkMarketUninstall(id,pkg)` / `frameworkMarketInstalled(id)`：ensure-npm → npm install → merge `data/arkstar.json` → stop+start；长任务后台线程 + `ui.uiLog` 进度，返回 `{"ok","rc","tail"}`。
- **Python（aibot/ 与桌面宿主）**：新增 `aibot/market_koishi.py`（结构照 `market_astrbot.py`）：`fetch_index()`（官方 JSON，30 min + 磁盘 + If-None-Match）、`search(q,page,page_size)`、`detail(name)`、`installed()`、`install(name,version)`、`uninstall(name)`；HTTP 照 `/api/market/astrbot/*` 的形状：`GET /api/market/koishi/list|detail|installed`、`POST /api/market/koishi/install|uninstall`。桌面 `host_core.py` 加 `FrameworkHost.exec(fid,argv,timeout)`（复用 `_run_install_step` 的 Popen+`_kill_tree`），`run_host.py` 暴露同名路由。
- 安装前兼容校验：packument `peerDependencies.koishi` semver ∩ `4.18.11`；市场 `manifest.service.required` 里 `puppeteer`(149 条)/`chatluna`(105)/`canvas`(29) 等我们没装的服务标“不可用”。

## 7. 风险
- **网络**：npmmirror 通；市场 JSON 5.5 MB / 3.6~13.5 s，移动网络更慢 → 必须缓存 + 镜像回退；首装要下 npm 3 MB + 插件依赖；纯离线需预置 npm tgz（可由宿主下载后 `Container.importFile` 推进 `/tmp`）。
- **依赖编译**：proot arm64 上 node-gyp/canvas/sharp 基本失败，puppeteer 缺 Chromium；`installSize` 不可信（最大条目 1.6 GB）；内存上限 192 MB，重插件易 OOM。
- **版本兼容**：市场只保证 `peerDependencies.koishi` 与 `4` 相交，2026 年新插件可能要求 `^4.19+`；Node 24.11 可 `require()` ESM，但含 top-level await 的会失败；装后必须试跑一次（`plugin load failed` 只 warn 不退出）。
- **升级丢失**：框架升级 = 保留 `data/`、替换 `root/`（`installPackage` 先 `deleteTree(root)`）→ `ext/node_modules` 全丢而 `arkstar.json` 留着；建议已装清单另存 `data/market_koishi.json`，升级后一键重装。
- **安全**：插件 = 任意 JS，可读 `data/`（含 arkstar.json/token）、可执行容器命令；`verified` 只是官方命名（4949 中 85 条），4600+ 社区包无审核 → 默认只允许 verified/白名单，不要把任意 npm 包名透传给用户（typosquatting）。

## 8. 宿主端 Python 实现（`aibot/market_koishi.py` + `webui.py`）

> 实测（2026-12）：官方 `index.json` 5,517,624 B / 4949 条，本机 19.2 s（Cloudflare）；
> 精简后磁盘缓存 **1.77 MB**（省 68%），`blocked`（>200 MB）20 条、`deprecated`
> 286 条、`insecure` 124 条、`verified` 85 条 —— 与调研一致。

- **取用字段**（全部来自真实 JSON，见 `_normalize_entry`）：`package.name`、
  `package.version`、`package.description`、`package.keywords`→`tags`、
  `package.links.repository|homepage`→`repo`、
  `package.publisher.username|maintainers[0].username|author`→`author`、
  `downloads.lastMonth`→`downloads`、`manifest.description`（dict{zh,en} 或 str，
  中文优先）→`desc`、`category`、`verified`、`deprecated`（实测为原因字符串，
  非空即弃用）、`insecure`、`installSize`。
- **索引缓存**：`files/aibot/market_koishi.json`（TTL 6 h，另存 `source/etag/
  fetched_at`）；刷新带 `If-None-Match`，304 只更新 `fetched_at`；主源失败自动换
  `koishi-registry.yumetsuki.moe`；两源都失败回退旧缓存（`stale=true`）。
  `User-Agent: ArkstarHost/1.0 (KoishiPluginMarket)`，两次联网至少间隔 **60 s**
  （合规限速，`force=true` 也不绕过，命中时返回旧缓存 + `rate_limited=true`）。
- **安装记录**（`files/frameworks/koishi/data/market_koishi.json`，**Java 侧也读**）：
  ```json
  {"version":1,"updated_at":1796463000.0,
   "plugins":[{"pkg":"koishi-plugin-chess","version":"4.3.0",
               "installed_at":"2026-12-05T09:30:00Z","installed_ts":1796463000.0,
               "size_bytes":30000,"size_mb":0.03}]}
  ```
  按 `pkg` 去重；记录只增删本地状态，真正 npm 安装由 Java 桥完成后再调
  `POST /api/market/koishi/record`。
- **启用配置**（`files/frameworks/koishi/data/arkstar.json`）：只改 `plugins.extra`，
  **读-改-写**，保留其它顶层键/`plugins` 其它开关/其它插件项（含历史 string 形式与
  用户 `config`）；写入 `{"package":"<pkg>","config":{}}`，按 pkg 去重，卸载删该 pkg
  全部形式；配置读不出/结构异常时宁可不写并返回 `bad_arkstar`，绝不覆盖。
- **已装检测**：`files/frameworks/koishi/root/ext/node_modules/<pkg>`（scoped 拆两层）；
  ext 目录不存在时 `on_disk=null`，以安装记录为准（不猜路径）。
- **API**（token 鉴权沿用）：`GET /api/market/koishi/list?q=&page=&page_size=`、
  `GET /api/market/koishi/installed`、`GET /api/market/koishi/status`、
  `POST /api/market/koishi/record {pkg,version,action:"install|uninstall"}`。
  列表条目带 `install_size`（字节）/`install_size_mb`/`blocked`/`reason`。
- **4GB 内存约束**：`install_size > 200 MB`（实测 20 条，最大 1.6 GB）在 API 返回
  `blocked=true, reason="体积过大（4GB 设备不建议）"`；**4GB 设备建议只装 1~2 个
  插件**，重插件在 192 MB 堆上限下易 OOM。`installSize` 只是 npm 包体积估算，
  依赖/缓存不计入。
- **自测**：`python -X utf8 tools\test_market_koishi.py`（mock 索引服务器，不联网/
  不碰设备）—— 132 项 PASS，覆盖缓存/TTL/限速/ETag/回退/搜索分页排序/
  记录写入与 arkstar 合并/去重/install_size 阻断/API 形状。

## 9. 国内可达性（2026-12-05 实测补充）

`
registry.koishi.chat / koishi-registry.yumetsuki.moe 均在境外：
  设备直连 → Network is unreachable（国内网络不可达）
  需要代理（梯子）才能拉取索引；npm 安装本身走 registry.npmmirror.com（国内可达）
产品处理：
  · 界面明确注明「Koishi 市场需要代理」
  · 失败时给替代路径：本地导入 .fwpkg / 打开 Koishi 面板手动安装 / npm 手动装
  · 不视为产品缺陷
`
