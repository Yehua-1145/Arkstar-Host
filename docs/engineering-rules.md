# 工程规范（Arkstar Host）

> 这份文件的每一条都来自真实的翻车。违反任意一条，都可能让"看起来能跑"的版本在真机上崩溃。
> 2026-12-04 一晚上出了 4 次自伤事故，全部是下面这些规则没执行到位。

## 0. 铁律：改完必须跑自检

```
python tools/preflight.py          # 检查
python tools/preflight.py --fix    # 检查 + 把源码同步到 buildtest
```

`build.ps1` 默认会先跑 preflight，不通过就拒绝打包（确要跳过用 `-SkipPreflight`）。

preflight 覆盖：

| 检查 | 拦什么 |
|------|--------|
| A | python 语法、**未定义名字**（random/_json/_log/_os_path 这类） |
| B | 内嵌 JS 语法（console.html / setup.html） |
| C | javac 全量编译 |
| D | 明文密钥（sk-、gh*_、私钥） |
| E | assets 里混进临时文件 |
| F | 源码 → buildtest 不同步 |
| G | version.json 与 AndroidManifest 版本一致 |

## 1. 源码是唯一真相，buildtest 只是构建副本

```
源码：<源码目录>\   ← 只在这里改
副本：<构建目录>\                                   ← 只由 preflight --fix 同步
```

**禁止**直接编辑 `<构建目录>\*`。改完源码一律 `preflight --fix`。

## 2. Python：改了哪个函数，就要真的跑一次那个分支

`py_compile` 只能证明语法合法，证明不了运行时不炸。历史事故：

```
· _backoff_bump 用了 random 但没 import      → 断线时 NameError，机器人反复崩
· _claim_owner 用了 _json 但没 import        → 私聊全部静默丢弃
· _endpoint() 名字写错（实际叫 _normalize_base）→ 多模型链一跑就 NameError
· webui 把采样函数写在文件末尾，却在中途调用  → webui 启动即崩（服务"没起来"）
```

规则：

```
1. 新增 import 后，跑一次真正调用它的路径（造个小脚本 import 模块并调该函数）
2. 函数定义必须在使用之前（模块级执行顺序），找不到 main 就用 __main__ guard 定位
3. 所有 except 里必须 log，禁止静默 pass 掉会影响行为的异常
   （本次三个"没回消息"全是静默失败，排查花了 2 小时）
```

## 3. Java：只用 javac 能过的写法

```
· 不许用匿名内部类（d8 会失败）
· 内部类引用外部 Activity 用显式字段（act.getFilesDir()），不要靠隐式 this
· 每个类单独文件或包内类，插入新类必须放在 public class 之前/之后同一文件内允许
```

## 4. 前端：只改一块，改完立刻 node --check

```
console.html 由多人/多轮修改过，插代码前先 grep 锚点是否唯一
网页里 setInterval 的重试逻辑必须有"成功即清除"的出口，否则会一直转
```

## 5. 构建与发版

```
1. 改源码
2. python <工具目录>\bump.py <code> <version>   ← 同时改 Manifest 与 version.json
3. python tools\preflight.py --fix
4. build.ps1 -Out ...            ← 内部会再跑一次 preflight
5. 装机后必须验证：版本号 / webui 端口 / /api/qq online / 发一条消息
```

## 6. 真机验证的最小清单

```
· App 顶栏：QQ 在线
· /api/qq：online=true, bot=1, nap_state=online
· 私聊发一句：有回复
· 群里 @机器人：有回复
· /api/stability 的采样行：bat=xx% chg=放电|充电
```

## 7. 密钥与隐私

```
· 任何 Key 只写在设备配置里，禁止进仓库、禁止进日志、禁止贴到提交信息
· 提交信息里不写敏感词（仓库历史已清洗过一次，别再引入）
· QQ 号在代码/文档里只出现占位符（10001/10002/10003）
```

## 8. 提交纪律

```
一次提交只做一件事，提交信息写"改了什么 + 为什么"
改动涉及多文件时，提交前跑 preflight，避免"源码改了、构建副本没改"
```

## 构建签名策略（2026-12-21 定稿）

- **本项目只发布 debug 签名构建**（debug.keystore，CN=Botagent），不使用 release keystore 发布。
- 所有 Release（v1.1.0 起，含 v1.1.3/2.2.280）均为 debug 签名；覆盖升级必须保持同一 debug 证书。
- 构建时若检测到 release keystore 配置，临时移走以强制 debug 签名（构建后恢复），不要改成 release 签名发布。
- 实验版（9000+ versionCode）同样只用 debug 签名，且不随正式 Release 发布。
