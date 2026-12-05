# Java 宿主侧审查（2026-12-06）

范围：Frameworks / FrameworkImportJob / FwJob / ProtocolRestarter / livePid。
只修确认影响发布的问题，没有做大重构。

## 已修

1. **P0 并发安装**：`install` / `installFromFile` 共用全局 `AtomicReference INSTALLING`；
   第二个安装直接返回「正在安装 X，请稍候」，不会同时解包/跑 pip 破坏 root。
2. **P0 运行中安装**：`installPackage` 安装前检查 `state.status=running` + `livePid`，
   运行中拒绝安装，避免删 root 把正在跑的框架打断。
3. **P1 安装中启动/重启**：`Frameworks.start` 在安装期间拒绝启动；
   `ProtocolRestarter` 在安装期间拒绝重启协议端，避免抢容器/端口。
4. **P1 重复点启动**：`STARTING` 集合按 id 去重，返回「正在启动 X，请稍候」。
5. **P1 状态陈旧**：`livePid` 校验 cmdline/cwd 特征（`/opt/<id>`、`fw_<id>.sh`、run.cmd 脚本名）
   或端口监听；`reconcileAll` 在 onResume 后台执行，list/status 都走同一判定并写回 stopped。
6. **P2 安装前清理**：`installPackage` 在解包前 `deleteTree(root)`，重装不会叠加旧文件；
   cache 临时包由 `installAssets` finally 删除。

## 待修 / 已知限制

- **P2 失败残留**：解包到一半失败时 root 可能留下部分文件；下次安装前会清空，本次未做失败回滚。
- **P2 磁盘空间**：没有预检剩余空间，靠 TarExtractor 抛「No space left on device」并返回可读错误。
- **P2 catch ignored**：状态写入/日志清理类大量 `catch (Throwable ignored)` 属有意静默；
  安装/启动主路径已改为返回错误或写 `.state.json`，未逐条改日志噪声。
- **P3 多框架并发资源**：multi 启动有 300MB 预检，但启动过程中内存继续下降没有二次检查。
- **P3 端口兜底误判**：端口被其它进程占用时，PID 复用场景可能误判 running；概率低。
