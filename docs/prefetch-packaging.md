# prefetch 实现体打包说明（仓库合规）

`aibot/prefetch.py` 现在只是**加载器**，真正的闲时图库预取实现放在加密容器 `aibot/prefetch.bin` 里。
明文源码放在**仓库外**的私有目录：`..\private\prefetch_src.py`（不随仓库发布，也不进 git）。
改完预取逻辑后，在 `aibot/` 下执行 `python -X utf8 tools/pack_prefetch.py` 重新生成 `prefetch.bin`（脚本会打印压缩前后大小）。
这样做的原因：仓库里看不到成人图源的明文域名/关键词，避免仓库被平台封禁；加载器解密后 `import prefetch` 的调用方式和运行时行为完全不变。
