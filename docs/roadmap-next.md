# 下一轮要做的事（待开工）

> 记录时间：2026-12-02
> 状态：全部未开始，下次一起做

## 1. 引导页重做（大版本）

```
目标：首次使用的人能自己走完，不卡壳
· 分步：设备检测 → 装 QQ → 装容器 → 配模型 → 扫码 → 完成
· 每步都说明"为什么需要这一步 / 失败怎么处理"
· 支持回退与跳过，不让人死在某一屏
· 完成后写 setup_done（现有逻辑保留：之后不再进引导）
· 设置页加「重新引导」入口（删 setup_done 即可重走）
```

## 2. 多地址支持（每个模型独立 base_url）

```
现状：models 里只有 model 名，全共用 config.base_url
要做：models 支持 [{model, base_url, api_key}]，链路里逐项带地址
影响：
  · agent._model_chain() 返回 (model, url, key)
  · /api/model 的 chain 摘要要带上地址
  · 设置页兜底链每行要显示来源地址（可折叠）
  · /api/models 识别时按"地址+key"分别探测
```

## 3. API Key 加密存放

```
现状：config.json 明文 sk-...
方案候选：
  A. 用设备侧密钥（Android Keystore 经 App 桥接）加解密，py 只存密文
  B. 简单方案：AES-GCM，密钥存 files/keys/master（chmod 600 + app 私有目录）
  C. 折中：key 单独存 files/secrets/api_key，config.json 只留路径
要点：
  · 兼容老配置（明文自动迁移）
  · /api/model 永远只返回 key_hint，不回传明文
  · 日志、错误信息里禁止出现 key
```

## 4. 电话 / 短信通道真实实现

```
现状：channels/sms.py 只是占位（未实现）
要做：
  · 短信：安卓 SmsManager 发送 + BroadcastReceiver 接收
    （需要 App 侧权限与原生桥，py 侧只调用桥）
  · 电话：来电广播 → 通知/转写（不接听，只做提醒与记录）
  · 权限：SEND_SMS / READ_SMS / READ_PHONE_STATE，需在引导页里申请
  · 安全：默认关闭；只允许白名单号码；敏感操作二次确认
  · 与现有通道一致：走 channels.base.Channel 契约
```

## 5. 顺带的小项（有精力再做）

```
· /models 识别结果缓存（10 分钟内复用，避免反复打接口）
· 兜底链排序加长按反馈
· 状态页加"最近 5 次调用成功率"
· 对话页发图 → 直接用 flash 的多模态理解
```

## 交付方式建议

```
1. 先做 1（引导页）→ 作为大版本（2.1.0）
2. 再一起做 2/3/4 → 2.2.0
每步都要：手机实测 + 文档更新 + 提交推送
```
