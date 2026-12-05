# AstrBot 模型配置：宿主模型自动注入（最小可用 provider）

> 2026-12-05 · AstrBot 4.26.7 源码 + 真类实证（`fw_pkgs/astrbot/test/provider_test.py`，22 项断言 PASS）
> 结论：真机报「LLM 请求失败：未找到任何可用的对话模型（提供商）」= `provider`/`provider_sources` 为空；
> 在 `data/cmd_config.json` 写下面最小块并设 `default_provider_id` 即可。

## 1. 最小可用 JSON（写入 `data/cmd_config.json` 顶层；已有配置只补/替换保留 id 条目）

```json
{
  "provider_sources": [{
    "id": "arkstar_host",
    "type": "openai_chat_completion",
    "provider_type": "chat_completion",
    "provider": "openai",
    "enable": true,
    "key": ["<HOST_API_KEY>"],
    "api_base": "<HOST_BASE_URL>/v1",
    "timeout": 120,
    "proxy": "",
    "custom_headers": {}
  }],
  "provider": [{
    "id": "arkstar_host_model",
    "provider_source_id": "arkstar_host",
    "model": "<HOST_MODEL>",
    "modalities": [],
    "custom_extra_body": {},
    "enable": true
  }],
  "provider_settings": {"enable": true, "default_provider_id": "arkstar_host_model"}
}
```

## 2. 字段要点（`provider/manager.py`、`sources/openai_source.py` 实证）

- source = 接口/凭据：`id` 唯一；`type="openai_chat_completion"`；`provider_type="chat_completion"`（必须，manager 据此走 chat 分支）；`key` **必须是字符串数组**（单 key 也写 `["sk-..."]`；写字符串加载不报错，但真正请求时报 `'str' object has no attribute 'copy'`）；`api_base` 为 OpenAI 兼容根（以 `/v1` 结尾，**不要**带 `/chat/completions`）；`timeout/proxy/custom_headers` 可选。
- provider = 模型条目：`id`（= default_provider_id）、`provider_source_id` 指向 source id、`model`、`enable`；`type/provider_type/key/api_base` 启动时从 source 合并，无需重复。
- `provider_settings.default_provider_id` 填 **provider（模型）id**；`provider_settings.enable` 保持 true。写错 id 会回退第一个 provider（不报「无模型」，但不推荐）。
- 只有 `provider_source_id` 为空 / `provider_type` 非 `chat_completion` 的条目不会走 chat 分支。
- `key` 至少要有 1 个非空字符串；宿主无鉴权时也要填占位（如 `"sk-local"`），否则 OpenAI 客户端初始化/请求会失败。

## 3. 写入时机（Java `ensureAstrBotModel`）

- 文件：`<ASTRBOT_ROOT>/data/cmd_config.json`（AstrBot 主配置，**不是** `data/config/`）。
- AstrBot 启动前 / 停止时写：读现有 JSON → `provider_sources`/`provider` 保持数组 → 替换保留 id 条目 → 原子写（tmp+rename）→ 再启动。
- `arkstar.follow_host_model=false` 时跳过（与宿主 `applyHostModel` 行为一致）。
- 只写 partial 即可：AstrBot 启动时 `AstrBotConfig` 会自动补齐其余默认键（实测保留 provider 块）。

## 4. `console.json` 修正（当前 inherit_model 字段名错误）

```json
"inherit_model": {
  "base_url": "provider_sources.0.api_base",
  "api_key": "provider_sources.0.key.0",
  "model": "provider.0.model"
}
```

- fields 里同步改：`provider_sources.0.base_url` → `provider_sources.0.api_base`，`provider_sources.0.api_key` → `provider_sources.0.key.0`（宿主 `putPath` 支持 `a.0.key.0` 自动建数组）；`provider.0.id` 默认值建议改成 `arkstar_host_model`。
- 注意：`applyHostModel` 只写这 3 个值，**不能单独凑出合法 provider**（缺 id/type/provider_source_id/default_provider_id）→ 必须由 `ensureAstrBotModel` 写完整块，`inherit_model` 只负责「跟随宿主切换模型/Key」时覆盖这 3 个值。

## 5. 验证（本机真 AstrBot 4.26.7 + mock OpenAI `/v1/chat/completions`）

- 默认配置 provider 空 ⇒ 无 chat provider；写上述块启动真 `CoreLifecycle` 后 `provider_insts=1`、`get_using_provider()` 非空、`text_chat()` 返回 `PONG`，请求头 `Authorization: Bearer sk-...`、路径 `/v1/chat/completions`、model 正确。
- 证据：`fw_pkgs/astrbot/test/logs/provider-test.txt`；复现：`...\python test\provider_test.py --src <astrbot-src>`。
