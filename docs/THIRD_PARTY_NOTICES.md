# 第三方组件与许可声明（THIRD-PARTY NOTICES）

> Arkstar Host 2.2.152 · 2026-12-05
> 本文件说明随发布件分发的第三方组件及其许可义务。
> 完整合规评估见仓库 `docs/legal-compliance.md`。

## 一、随包分发的框架

| 组件 | 版本 | 许可证 | 我们的改动 | 源码获取 |
|---|---|---|---|---|
| AstrBot | 4.26.7 | AGPL-3.0 | 最小依赖裁剪（`rank_bm25`/`jieba` 可选导入），详见框架包内 `patches/README.md` 与 `PATCHES.md` | 上游：https://github.com/AstrBotDevs/AstrBot ；修改后对应源码可按本仓库 `docs/legal-compliance.md` 的联系方式索取，或按补丁在本地重建 |
| NoneBot2 | 2.5.0 | MIT | 无代码修改；仅添加启动器与健康服务 | 上游：https://github.com/nonebot/nonebot2 |
| Koishi | 4.18.11 | MIT | 配置装配、精选插件、`arkstar-guard` 中间件、能力桥插件（均为我们自己的代码，见框架包 `PATCHES.md`） | 上游：https://github.com/koishijs/koishi |
| Trss-Yunzai | 3.1.3 | 以仓库为准 | 改走 OneBot v11（新增 `lib/onebot-bridge.js`）、删除 puppeteer 等重依赖，详见框架包 `PATCHES.md` | 上游：https://github.com/TimeRainStarSky/Yunzai |

说明：

- 以上框架以 `.fwpkg` 形式提供，用户按需安装，**不修改其许可证**；
- 我们的修改均已记录在对应框架包的 `PATCHES.md`；
- 各框架许可证全文随框架包保留。

## 二、协议端

| 组件 | 说明 |
|---|---|
| NapCat（NapCat.Shell） | 第三方 QQ 协议端，上游已于 2026-11 停止维护。本产品仅内置其运行包以便用户在自己设备上使用；QQ 客户端本体需用户自备。使用第三方协议端可能违反服务提供方条款并导致账号受限，请自行评估风险。 |
| Linux QQ | 用户自行提供的安装包，不随本产品分发 |

## 三、插件市场数据

| 来源 | 说明 |
|---|---|
| AstrBot 插件市场（api.soulter.top / plugins.astrbot.app） | 仅用于在本机控制台展示插件信息；只缓存、不重新分发索引数据；安装动作交给用户设备上的 AstrBot 完成。所有插件版权归其作者。 |

## 四、其他第三方组件

| 组件 | 用途 | 许可 |
|---|---|---|
| PRoot（proot） | 在无 root 设备上运行 Linux 用户态 | GPL-2.0 |
| Ubuntu rootfs 24.04 | 容器基础系统 | 各包各自许可（Ubuntu 镜像） |
| Python 运行时 | 内置机器人解释器 | PSF License |
| Pillow / libjpeg / libtiff 等 | 图片处理 | 各自许可（HPND / BSD 等） |
| Node.js 运行时（框架按需下载） | Koishi/Yunzai | MIT |

## 五、我们自己的代码

- 许可证：非商业许可（见仓库 `LICENSE`）
- 对外表述：本项目**不是** OSI 开源项目，请勿使用 "open source" 宣传
- 商业授权请联系作者

## 六、联系方式与源码获取

- 仓库：https://github.com/Yehua-1145/Arkstar-Host
- AstrBot（AGPL）修改后对应源码获取：请通过仓库 issue 或发布页联系方式索取；
  或使用仓库 `docs/` 中的补丁说明，在上游源码上重建
