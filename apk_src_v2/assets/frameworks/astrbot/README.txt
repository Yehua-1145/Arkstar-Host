AstrBot 框架包骨架（占位目录）
================================

这里只放结构，不含 AstrBot 本体，也没有编造下载地址或依赖列表。

真实打包时：
  1. 把 AstrBot 的文件打成 tar.gz（根目录直接是 main.py 等，不要再套一层目录）；
  2. 命名为 astrbot.tar.gz，放到 assets/frameworks/astrbot.tar.gz；
  3. 需要预装依赖时，在 assets/frameworks/astrbot.manifest.json 的
     install.steps[] 里写命令（格式见 docs/framework-spec.md）；
  4. 本目录（astrbot/）可以删掉，它只是给打包者看的说明。

宿主行为：
  · 安装：解包 assets/frameworks/astrbot.tar.gz -> files/frameworks/astrbot/root/
  · 运行：把 root/ 用 proot -b 挂到 manifest 的 run.workdir（/opt/astrbot），
          执行 run.cmd；stdout/stderr 落到 files/frameworks/astrbot/logs/run.log
  · 端口：从 6185 起找空闲端口，冲突 +1，最多 +50；实际端口写进 .state.json
