# QQ 发送桥（Xposed + Frida）逆向笔记

> 记录时间：2026-11-19
> 目标：让机器人用手机 QQ 自己的账号**在后台发消息**（不开界面、不点屏幕）
> 结论：**链路已摸清，最后一步未打通**。本文记录所有已确认的事实，方便下次继续。

---

## 1. 环境

```
手机      Mi 6 / Android 11 / arm64 / Magisk 30.7（Zygisk 原本关）
框架      Vector（LSPosed 的活跃分支）v2.2 + NeoZygisk v2.4
QQ        9.3.75（versionCode 16580，targetSdk 34）
手机号     10002（收发都指这个号）
```

安装记录：

```
Vector      https://github.com/JingMatrix/Vector/releases（Zygisk 模块 + manager.apk）
NeoZygisk   https://github.com/JingMatrix/NeoZygisk/releases（Magisk 30.7 自带 Zygisk 不可用）
magisk --install-module <zip>
magisk --sqlite "update settings set value=1 where key='zygisk'"
启用模块    /data/adb/lspd/cli modules enable com.botagent.qqsend
作用域      /data/adb/lspd/cli scope set com.botagent.qqsend com.tencent.mobileqq/0
```

模块源码：`源码/xposed_send/`（构建：`build_qqsend.ps1`，产物 24.5 KB）

---

## 2. 模块现在能做什么（已验证）

```
GET  http://127.0.0.1:18732/health        模块存活
GET  /probe?cls=<类名>                    反射该类全部方法签名
GET  /ctors?cls=<类名>                    反射构造器 / 字段 / 静态方法
GET  /send?to=<uin>&text=<文本>&type=private|group
GET  /last                                最近一次结果
```

多进程端口：主进程 18732 / MSF 18733 / pushservice 18734 / gameservice 18736

数据目录（QQ 私有，root 可读）：
`/data/user/0/com.tencent.mobileqq/files/qqsend/`
（注意：QQ 写不了 `/sdcard`，targetSdk 34 没有存储权限）

---

## 3. QQ 真实的发送 API（从设备反射得到）

```java
// 外部可用的壳
IKernelMsgService.sendMsg(long msgId,
                          com.tencent.qqnt.kernelpublic.nativeinterface.Contact,
                          ArrayList<MsgElement>, HashMap<String,String>,
                          IOperateCallback): void

// JNI 层（CppProxy 里）
native_sendMsg(long, long, Contact, ArrayList, HashMap, IOperateCallback)

// 数据类
Contact(int chatType, String peerUid, String guildId)   // chatType: 1=私聊 2=群
TextElement() + setContent(String)
MsgElement()  + setElementType(1) + setTextElement(TextElement)
IOperateCallback.onResult(int, String)
```

`libkernel.so`（51.5 MB）里确实有对应的静态导出符号：

```
Java_com_tencent_qqnt_kernel_nativeinterface_IKernelMsgService_00024CppProxy_native_1sendMsg
native_1addSendMsg / native_1resendMsg / native_1reqToOfflineSendMsg
```

（共 2055 个 `Java_*` 导出，`libkernel.so` 未剥离符号表）

---

## 4. 走不通的路径（都已实测）

| 路径 | 结果 |
|---|---|
| Xposed hook `IKernelMsgService.sendMsg` | 不触发 |
| Xposed hook `CppProxy` 构造器 `(long)` | 不触发（对象不是 Java 侧创建的） |
| Xposed hook `native_sendMsg` | 不触发；且**替换 native 方法会破坏 JNI 绑定**，之后自己调用报 `UnsatisfiedLinkError` |
| 反射 `new CppProxy(ptr)` + 调 `sendMsg` | 构造成功、方法被调用，但 JNI 层抛 `UnsatisfiedLinkError`（没有 RegisterNatives 绑定） |
| QQ 官方 `openapi` provider（`content://com.tencent.mobileqq.openapi.provider`） | `isSupport` / `sendMessage` 全部返回 null，接口已废弃 |

## 5. 走通了一半的路径

**Frida + libkernel.so**（frida-server 17.27.1 arm64，已推到 `/data/local/tmp`）

```
hook Java_..._native_1sendMsg（按地址，不依赖 Java 绑定）
→ 用户真发一条消息时命中：
   HIT sendMsg env=0x... thiz=0x... a2=<ptr> a3=<msgId> a4/a5/a6/a7=<对象>
→ 可以用 JNIEnv 函数表 NewGlobalRef 把 thiz 变成全局引用（已验证拿到）
```

JNI 参数布局（实测）：

```
args[0] JNIEnv*
args[1] jobject  (CppProxy 实例)
args[2] jlong    native 指针
args[3] jlong    msgId（随机 64 位）
args[4] jobject  Contact
args[5] jobject  ArrayList<MsgElement>
args[6] jobject  HashMap
args[7] jobject  IOperateCallback
```

**未完成的部分**：Frida 17 不再内置 Java bridge（脚本里 `Java` 未定义、`require` 也不可用），
所以不能在 Frida 里 `Java.use(...)` 构造对象；改用 JNI 函数表手写调用（NewStringUTF /
GetMethodID / CallVoidMethod / CallObjectMethodA）的脚本已经写好（`_probe/frida_replay_send.py`），
但还没在真实发送上跑通验证。

---

## 6. 下次继续的两种做法

### A. Frida 纯 JNI 调用（推荐先试）

思路：不自己造对象，复用真实发送时抓到的 contact / list / map / cb 引用，
把 list 里那条 MsgElement 的 TextElement 内容改掉，再用新 msgId 调一次 sendMsg。

已写好的脚本：`_probe/frida_replay_send.py`

需要的 JNINativeInterface 索引（arm64）：

```
31  GetObjectClass
33  GetMethodID
34  CallObjectMethod
36  CallObjectMethodA
61  CallVoidMethod
167 NewStringUTF
21  NewGlobalRef
```

风险：复用的是同一条消息对象，可能被内核检查 `elementId` 重复。

### B. 进程内 native helper（更稳，成本高）

写一个 .so，注册进 QQ 进程，直接持 JNIEnv 调用 `native_sendMsg`。
需要 NDK 交叉编译 + 注入（可用 LSPosed 的 native hook 或直接 dlopen 到 QQ 进程）。

---

## 7. 现在可用的替代方案（如果不再逆向）

```
收：通知监听（系统通道）
发：root + adb 驱动（am start 打开会话 → input text → 点发送）
    约 1~2 秒，要亮屏，能发中文
```

这条路不依赖 QQ 版本，不会因为 QQ 升级失效。

---

## 8. 遗留物

```
源码/xposed_send/                 模块源码 + 构建脚本 + build/qqsend.apk
_probe/frida_replay_send.py       JNI 手写调用（未验证）
_probe/capture_ptr_and_send.py    抓指针 + 写 kernel_ptr.txt + 试探发送
/data/local/tmp/frida-server      17.27.1 arm64
/data/user/0/com.tencent.mobileqq/files/qqsend/   模块日志与候选表
```
