# 实验分支说明（experimental）

> 用途：承载各种"奇怪想法"与未验证改动的实验场。
> 创建：2026-12-11 · 维护：项目负责人 + AI 协作

## 分支分工

| 分支 | 用途 | 规则 |
|---|---|---|
| `main` | 稳定线 / 发布线 | 只接受已验证改动；发布 Release 只从 main 出 |
| `experimental` | 试验场 | 允许不稳定、半成品、未验证；**不发 Release** |
| `clean-history` | 历史清理归档 | 只读，不再使用 |

## 实验分支可以做什么

```
· 各种奇怪想法、激进改动、半成品
· 新协议端/新通道/新自愈策略的试验
· 性能/内存/兼容性暴力测试
· 未经真机验证的代码
```

## 实验分支禁止做什么

```
· 不发 GitHub Release、不挂正式 tag
· 不改 main 的发布产物（upload/ 目录）
· 不把实验代码直接合进 main（必须走验证）
· 不在实验分支上跑"唯一一份"长稳数据（长稳用 main 的稳定包）
```

## 版本号与产物约定

```
实验版本号建议：2.2.277-exp.N（versionCode 用 9000+N，避免和正式版混淆）
构建产物目录：D:\buildtest\exp\
发布说明：不写、不发
```

## 合并回 main 的条件（全部满足）

```
1. preflight 全过
2. 真机冒烟通过（启动/QQ/四框架/控制台）
3. 无回归（对照 main 的行为）
4. CHANGELOG 有记录
5. 涉及协议端/自愈/权限的改动，至少观察 24h 无异常
```

## 工作流建议

```
· 小想法：直接在 experimental 上改
· 大改动：从 experimental 拉 feature 分支（exp/xxx），验证后再回合 experimental
· 稳定后：experimental → main 走 PR/合并，附验证记录
```

## 常用命令

```bash
# 切到实验分支
git checkout experimental

# 从 main 同步最新稳定代码
git checkout experimental
git merge main

# 实验完想丢弃
git checkout main
git branch -D experimental
```

## TTS 预览特性（2026-12-21）

- TTS 语音（CosyVoice2 / send_voice / voice_mode）定位为**预览功能**：2.2.280/v1.1.3 随包附带但默认关闭。
- 后续 TTS 新功能（听感优化、服务化、多音色、自动语音策略等）只在 experimental 分支开发与构建实验包，不直接进稳定线。
- 稳定线 main 只修 bug；TTS 相关修复如影响默认关闭路径需按常规验证后合入。
