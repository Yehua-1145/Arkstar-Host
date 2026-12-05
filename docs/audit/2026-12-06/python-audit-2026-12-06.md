# 宿主 Python 侧代码审查报告（2026-12-06）

范围：webui.py（agent/chat、market、broker、skills 事件、files 等新接口）/ qq_bot.py（agent_reply、事件分发、并发）/ skills.py / capability.py / plugin_broker.py / market_koishi.py / market_astrbot.py / shared_files.py
方法：逐文件静态审查（鉴权、参数校验、异常边界、None 解引用、并发写、超时、路径安全）+ 全量测试。
结论：未发现"接口 500 / None 解引用"类崩溃；确认 5 个问题**已修**（均附回归测试），5 个低风险项**待修**。

## 已修

| # | 严重级 | 位置 | 问题 | 修复 |
|---|---|---|---|---|
| 1 | 中 | skills.py `_save_state` | 两个进程整份覆盖 `_state.json`：qq_bot 落 hits 会冲掉 WebUI 刚 toggle 的 enabled（反之亦然） | 按 enabled/stats 分开合并落盘，只覆盖本进程改过的技能 |
| 2 | 中 | webui.py `GET / /panel /app /qr` | 未鉴权请求也把 TOKEN 注入 HTML，远程可直接拿到 token | 新增 `_token_for_page()`：仅本机/已鉴权注入，否则空串 |
| 3 | 中 | webui.py `/api/qr_url` `/api/qr.png` `/api/config(GET)` | 缺 token 校验：远程可拿登录二维码/配置提示 | 加 `_authorized()`，未授权 401 |
| 4 | 低 | qq_bot.py 事件分发 | 每条 notice 新建线程，戳一戳/刷群时可堆积 | inflight 上限 8，超限丢弃并记日志 |
| 5 | 低 | qq_bot.py `/api/agent/chat` 模型阶段 | 超时后后台线程继续跑，多框架并发可堆积 | 并发上限 4，满了返回结构化 busy |

## 待修（低风险，已评估）

- webui 其余只读 GET（/api/settings、/api/model、/api/persona、/api/tasks、/api/gallery、/api/login_state、/api/models）未鉴权：只泄露非密钥信息，前端均带 token，建议后续统一加。
- webui `config.json` 读-改-写无进程内锁：`tmp + os.replace` 保证文件不会损坏，但并发 POST 理论可能丢一次字段更新（settings/caps/broker/quota），建议加 `_CFG_LOCK`。
- `shared_files._resolve` 先 realpath 后 open（TOCTOU）：Android 单用户场景风险低；`..`、绝对路径、符号链接跟随、删除 ROOT 均已拦截。
- agent 轻量模型超时后后台线程会跑到内部预算（无工具、不发 QQ、无副作用），已有并发上限兜底。
- 事件名称解析在线程内同步等 2s（断网时线程寿命变长），已有并发上限。

## 重点复核（确认无问题）

- capability.py / plugin_broker.py：熔断/最近状态已落盘（caps.json / broker_state.json）+ 按 mtime 跨进程同步；dispatch 全路径 try/except，失败均返回结构化 dict。
- market_koishi.py / market_astrbot.py：缓存与安装记录均 `tmp+replace` + 进程内 RLock；网络超时/失败回退旧缓存；pkg/market_id 先校验再使用，无命令拼接。
- shared_files.py：路径穿越/绝对路径/`..`/符号链接/删除 ROOT/配额/单文件上限均有校验，上传落盘 `tmp+replace`。
- 新接口异常处理：/api/agent/chat、skills、files、market、cap、broker 全部 try/except 返回 JSON，不冒泡成 500。

## 回归结果

`tools/test_*.py` 全量 10 个文件、**802 项 PASS / 0 FAIL**：agent_chat 41、broker 108、caps 114、files 130、market_astrbot 90、market_koishi 132、skill_dispatch 23、skill_events 66、skills 68、webui 30。py_compile / pyflakes 无 undefined。
