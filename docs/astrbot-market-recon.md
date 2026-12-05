# AstrBot 插件市场 / 安装机制调研（源码实证）

> 对象：`D:\buildtest\assets\frameworks\astrbot.fwpkg` → 解压得 AstrBot **4.26.7**（`manifest.json`、`astrbot/__init__.py:3`、`pyproject.toml:3`）。以下路径均相对解压根。

## 1. 结论：能直接装（有条件）
- **能**。4.26.7 自带 `/api/v1` REST，可按「市场插件 id」安装：宿主 Python 直接 `POST /api/v1/plugins/install/github` 并带 `install_method:"market"`，无需 git、无需改 AstrBot。
- 唯一硬前提是**鉴权凭据**：插件路由要 dashboard JWT 或带 `plugin` scope 的 API Key。**无 CORS/CSRF 障碍**——CORS 只约束浏览器；宿主是服务端 HTTP 调用，且 `/api/v1` 完全绕过 dashboard JWT 中间件（`dashboard/server.py:260`），由路由级 `require_scope("plugin")` 把关。
- 版本门槛：2026-12-05 市场快照 3693 个插件里，**1560 个兼容 4.26.7、444 个要求更高版本**（如 `anka/meme_manager` 需 `>=4.28.2`）、1689 个未声明；不兼容返回 `status:"warning"`，可 `ignore_version_check=true` 强装（风险见 §5）。

## 2. 市场数据源
AstrBot 里写死（`dashboard/services/plugin_service.py:1054-1073`）：
- 主源 `GET https://api.soulter.top/astrbot/plugins`（实测 200、约 3.7 MB，顶层 dict，键=市场 id，`$meta` 除外）
- 校验 `GET https://api.soulter.top/astrbot/plugins-md5` → `{"md5":"13cb…"}`
- 兜底 `https://github.com/AstrBotDevs/AstrBot_Plugins_Collection/raw/refs/heads/main/plugin_cache_original.json`（实测 200 但**>2 分钟**，且是旧格式 676 KB、无 `download_url`，不可用于直接装）
- 本地缓存 `data/plugins.json`；`GET /api/v1/plugins/market?force_refresh=true|custom_registry=<url>` 可强制刷新

真实字段样例（原样节选）：
```json
"$meta":{"schema_version":1,"name":"AstrBot Official Plugin Market","version":"2026-12-05T07:29:33.622567Z","homepage":"https://cloud.astrbot.app","repository":"https://github.com/AstrBotDevs/astrbot-cloud","categories":[{"id":"utility","display_name":"实用工具"},{"id":"media","display_name":"媒体"}]},
"anka/meme_manager":{"author":"anka","name":"meme_manager","version":"5.5.2","repo":"https://github.com/anka-afk/astrbot_plugin_meme_manager","desc":"为 AstrBot 提供 WebUI 表情包管理页面、资源广场和语义检索功能…","display_name":"表情包管理器","download_url":"https://astrbot-cloud-test-s3.astrbot.app/plugins/releases/anka/meme_manager/5.5.2/meme_manager-5.5.2-907d21c65177.zip","changelog_url":"https://cloud.astrbot.app/api/v1/market/plugins/…/changelog.md?version=5.5.2","logo":"https://…png","tags":["表情包","图片管理","AI","WebUI"],"category":"media","astrbot_version":">=4.28.2","updated_at":"2026-12-04T06:47:28.397536Z","commit_sha":"907d21c…","stars":578,"download_count":217014}
```
字段覆盖：`author/name/version/repo/desc/display_name/download_url/category/updated_at/commit_sha/stars/download_count` 100% 有；`astrbot_version` 2004 个、`tags` 1832、`logo` 1646 有。
另：`plugins.astrbot.app` 只是 Cloud 的 SPA（GET 返回 1989 B HTML）；其真接口是 `https://cloud.astrbot.app/api/v1/market/plugins?page=1&page_size=N&category=<id>`，返回 `{code,msg,data:{items,total,page,page_size,categories,category_counts}}`，字段含 `plugin_id/repository_url/download_url/astrbot_version/downloads/likes/github_stars`。4.26.7 **不消费**它，可作我们浏览层的备用源。

## 3. 安装 API（方法/路径/body/鉴权/返回）
鉴权（两条路）：
- `POST /api/v1/auth/login` `{"username","password"[,"code"]}` → `{"status":"ok","data":{"token":"<JWT HS256, exp=7d>",…}}`（`dashboard/services/auth_service.py:326-336,400-409`），后续 `Authorization: Bearer <token>`；登录限流 burst 3 / 1 s（`server.py:38-46`）。
- API Key：`Authorization: ApiKey <key>` / `X-API-Key: <key>`（`dashboard/api/auth.py:44-56,145-148`），需 scope `plugin`（`auth_service.py:50-62`），创建需 `system` scope（`/api/v1/api-keys`）。
- 同机可读 `data/cmd_config.json` 的 `dashboard.jwt_secret`（明文，`server.py:470-477`）自签 JWT，绕过密码/TOTP。

路由（`dashboard/api/plugins.py`，前缀 `/api/v1`）：
| 方法/路径 | body | 说明 |
|---|---|---|
| `POST /plugins/install/github`（:501-530） | `{repository\|url, download_url, proxy, ignore_version_check, install_method:"market", market_plugin_id, registry_url}` | 主装入口；`install_method` 等靠 `OpenModel extra="allow"` 透传（`schemas.py:8-9`） |
| `POST /plugins/install/url`（:533-561） | 同上（`url` 优先） | 备用装入口 |
| `POST /plugins/install/upload`（:564-574） | multipart `file=<插件 zip>` + `ignore_version_check` | 手动导入 zip（旧用户路径） |
| `GET /plugins/market`（:577-589） | `?force_refresh=&custom_registry=` | 代理市场 JSON |
| `DELETE /plugins/by-id?plugin_id=<名>`（:695-706） | `{delete_config,delete_data}` | 卸载 |
| `POST /plugins/update`（:431-457） | `{plugin_id}` 单 / `{names:[…]}` 批量 | 更新 |
| `GET /plugins/failed`（:423）/`DELETE /plugins/failed/{plugin_id}`（:927） | — | 失败记录查询/清理 |
返回统一包装 `{"status":"ok|error|warning","message":…,"data":…}`（`plugins.py:104-132`、`responses.py`）；**业务失败也是 HTTP 200**（仅鉴权失败为 401），必须看 `status`。成功装 = `{"status":"ok","message":"安装成功。","data":{"repo":…,"readme":…,"name":…}}`。

安装内部（`dashboard/services/plugin_service.py:1566-1616` → `core/star/star_manager.py:1614-1738` → `core/star/updator.py:25-36`）：`install_method=market` 时先回查市场条目取 `repo/download_url`（:1260-1313，查不到即报「插件源中未找到该插件」）；`download_url` 存在就 **HTTP 下 zip**（无 git），否则下 `https://github.com/<a>/<r>/archive/refs/heads/<branch>.zip`；解压到 `data/plugins/<目录>`（先按仓库名、再按 metadata `name` 重命名，:1651/1667-1679）；`_ensure_plugin_requirements` 用**进程内 pip** 装 `requirements.txt`（`core/utils/pip_installer.py`，默认 index `https://mirrors.aliyun.com/pypi/simple/`，`core/config/default.py:303`）；最后 `load()` 立即注册 = **热加载，无需重启**（:1680-1692）。

## 4. 我们宿主怎么调（建议代理 API）
1. 启动/首配：`POST http://127.0.0.1:6185/api/v1/auth/login` 缓存 JWT（401 重登）；TOTP 开启时让用户输一次 `code`；同机能读 `cmd_config.json` 时优先自签。
2. `GET /api/market/astrbot/list`：宿主缓存 + 代理 `GET /api/v1/plugins/market`（或直连 cloud API 分页/分类），归一化 `{id,name,display_name,desc,author,version,repo,download_url,astrbot_version,compatible}` 供搜索。
3. `POST /api/market/astrbot/install` `{market_id}`：查归一化条目 → 调 `/api/v1/plugins/install/github`，body=`{url:repo, download_url, install_method:"market", market_plugin_id:market_id, registry_url:null, ignore_version_check:false}`；若返回 `error` 且含「未找到该插件」，**去掉 `install_method` 只传 `url+download_url` 重试**（保证能装，只是装源记为 github）；若 `warning_type=astrbot_version_unsupported`，UI 二次确认后 `ignore_version_check=true` 重试。
4. `POST /api/market/astrbot/uninstall` → `DELETE /api/v1/plugins/by-id?plugin_id=<名>`；`GET /api/market/astrbot/installed` → `GET /api/v1/plugins`（含 `install_source/updates_enabled`）。
5. 旧 `.fwpkg` 手动导入与本机制**互不影响**：`.fwpkg` 是我们自己的框架包；AstrBot 插件的「手动导入」入口是 `install/upload` 的 zip。

## 5. 风险与失败模式
- **鉴权**：4.26.7 默认密码已改为启动日志里的随机强密码，用户改密/开 TOTP 后宿主必须交互或读配置；登录限流易触发。
- **版本升级**：444/3693 需 >4.26.7；升级 AstrBot 后 `/api/v1` 可能再变（4.26.7 同时保留 legacy `/api/plugin/*`，可版本分支回退，但 legacy 走中间件 JWT 校验）。
- **网络**：主源 soulter.top 可用；GitHub raw 兜底极慢且旧格式；安装包 S3 走 Cloudflare（HEAD 200、1.3 s）。缺 `download_url` 会回退 GitHub archive，移动网络下易超时。
- **依赖**：pip 同步安装可能数分钟/失败；安装是**同步长请求**（无 job id/进度），宿主需长超时，并靠 `/plugins/failed` + 日志页确认；异常统一回「插件操作失败，请查看服务端日志。」
- **冲突/限制**：同名 `data/plugins/<dir>` 已存在直接失败（`star_manager.py:1652-1655`）；`_ensure_not_demo` 在 demo 模式禁止装/卸/更。
- **数据源漂移**：`plugins.astrbot.app` 只是 SPA，AstrBot 实际用 `api.soulter.top`，长期可能迁移（cloud API 是新方向）。

## 6. 若「直接装」不可行的备选
1. **只浏览 + 跳转面板（最稳）**：宿主渲染市场列表/详情，安装按钮在 WebView 打开 AstrBot 面板 `http://127.0.0.1:6185/#/extension-marketplace`（已装页 `#/extension`，前端为 hash 路由），复用其原生安装（凭据/版本/TOTP 全由它处理）。
2. **下载+上传**：宿主自己下 `download_url` 的 zip，再 multipart `POST /api/v1/plugins/install/upload`；绕开 AstrBot 的 GitHub 下载，但**不绕**鉴权与版本检查。
3. **兜底凭据**：若都拿不到可访问 AstrBot 数据目录的权限，只能让用户在我们设置里填一次面板账号密码（存本地加密），不要试图提权或改 AstrBot 配置。
