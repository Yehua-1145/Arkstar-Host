import os
import shutil
import zipfile

ROOT = r"C:\Users\<用户名>\Desktop\qq机器人工程"
SRC = os.path.join(ROOT, "源码")
TOOL = r"C:\Users\<用户名>\Desktop\Botagent部署工具"
STAGE = r"D:\BaiduNetdiskDownload\_probe\pkg_stage"
OUT = os.path.join(ROOT, "Botagent-v1.0.zip")

if os.path.isdir(STAGE):
    shutil.rmtree(STAGE)
base = os.path.join(STAGE, "Botagent-v1.0")
win = os.path.join(base, "Windows一键部署")
mob = os.path.join(base, "手机端手动部署")
os.makedirs(win)
os.makedirs(mob)

# ---------- Windows 部分 ----------
for name in ("BotagentDeploy.exe", "Botagent.apk", "adb.exe",
             "AdbWinApi.dll", "AdbWinUsbApi.dll", "botagent.ico"):
    p = os.path.join(TOOL, name)
    if os.path.isfile(p):
        shutil.copy2(p, os.path.join(win, name))

shutil.copytree(os.path.join(TOOL, "aibot"), os.path.join(win, "aibot"))
# 发布包统一用默认素材（你的个人图不算进去）
# 两张图随包带上（避免装完开屏/头像空白）
PERSONAL = [
    (r"C:\Users\<用户名>\Desktop\鱼.gif", "welcome.gif"),
    (r"D:\BaiduNetdiskDownload\_probe\bili_avatar_512.png", "bili_avatar.png"),
]
for src_p, name in PERSONAL:
    if os.path.isfile(src_p):
        shutil.copy2(src_p, os.path.join(win, "aibot", "assets", name))

# ---------- 手机端部分 ----------
shutil.copytree(os.path.join(SRC, "aibot"), os.path.join(mob, "aibot"))
for src_p, name in PERSONAL:
    if os.path.isfile(src_p):
        shutil.copy2(src_p, os.path.join(mob, "aibot", "assets", name))

for d in ("deploy",):
    shutil.copytree(os.path.join(SRC, d), os.path.join(mob, d))
# deploy 里不要带 pc 构建产物
for junk in ("pc/dist", "pc/build", "pc/release", "pc/Botagent.apk", "pc/BotagentDeploy.spec"):
    p = os.path.join(mob, "deploy", *junk.split("/"))
    if os.path.isdir(p):
        shutil.rmtree(p)
    elif os.path.isfile(p):
        os.remove(p)

for name in ("README.md", "config.example.json", ".gitignore", "Botagent.apk"):
    p = os.path.join(SRC, name)
    if os.path.isfile(p):
        shutil.copy2(p, os.path.join(mob, name))

shutil.copy2(os.path.join(ROOT, "源码", "deploy", "DEPLOY.md"), os.path.join(win, "DEPLOY.md"))

# ---------- 清理 __pycache__ ----------
for dirpath, dirnames, _ in os.walk(STAGE):
    for d in list(dirnames):
        if d == "__pycache__":
            shutil.rmtree(os.path.join(dirpath, d))
            dirnames.remove(d)

# ---------- 顶层说明 ----------
readme = """Botagent v1.0
=============

一套跑在安卓手机上的 QQ AI 机器人 + 手机控制台 + 电脑一键部署工具。


两种装法，任选其一
------------------

【A】Windows 一键部署（推荐，什么都不用会）
    进 Windows一键部署 文件夹，双击 BotagentDeploy.exe
    插上手机 → 点「开始部署」

    有 root：全自动装好并启动
    无 root：勾选「无 root 也全自动」，程序通过 Termux 完成安装

【B】手机手动部署（会打命令的用）
    进 手机端手动部署 文件夹，把 aibot 拷到手机
    在 Termux 里：bash install.sh


电脑端工具会做什么
------------------
  · 手机没装 Termux → 自动下载并安装（31MB）
  · 配好存储权限、后台限制、电池优化白名单
  · 推代码 + 素材 + 配置，生成访问 token
  · 启动服务并等待端口就绪
  · 一键卸载（可选保留配置）
  · 把控制台 App 装到手机上


装好之后
--------
  手机浏览器打开： http://127.0.0.1:8080/app
  首次会弹二维码，用要当机器人的 QQ 扫码登录

  App 里有五个页签：
    对话   直接在手机上跟 AI 说话
    状态   QQ 在线状态、端口、图库（每 2 秒实时刷新）
    模型   填 API Key、切换服务商
    控制台 重启 / 抓图 / 日志 / 二维码
    设置   三套主题、B 站主页、意见反馈


支持的服务商
------------
  任何 OpenAI 兼容接口：DeepSeek / OpenAI / 通义千问 / 本地 Ollama / 自定义
  也可以先不填 Key，装好后在手机控制台里再填。


常见问题
--------
  检测不到设备    换根数据线（有些只能充电），重新打开 USB 调试
  提示未授权      看手机屏幕点「允许」，勾选「一律允许」
  小米装不上      开发者选项里打开「USB 安装」和「USB 调试（安全设置）」
  无 root 没成功  确认装了官方 Termux 并等它初始化完成（出现 ~ $ 提示符）


目录说明
--------
  Windows一键部署/
      BotagentDeploy.exe   部署工具（单文件，免 Python）
      Botagent.apk         手机控制台
      adb.exe              已内置，不用另装 platform-tools
      aibot/               要部署的源码
      DEPLOY.md            更详细的部署与排错说明

  手机端手动部署/
      aibot/               源码（含 install.sh / uninstall.sh）
      deploy/              安装脚本与文档
      Botagent.apk         手机控制台
      README.md            完整功能与权限说明
      config.example.json  配置模板


两个包内容一致，区别只是「谁来执行安装」。
"""
with open(os.path.join(base, "使用说明.txt"), "w", encoding="utf-8") as f:
    f.write(readme)

# ---------- 打包 ----------
if os.path.exists(OUT):
    os.remove(OUT)
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for dirpath, _, files in os.walk(base):
        for fn in files:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, STAGE)
            z.write(full, rel)

size = os.path.getsize(OUT)
print("打包完成: %s (%.1f MB)" % (OUT, size / 1048576))
print("\n=== 顶层结构 ===")
for dirpath, dirnames, files in os.walk(base):
    depth = dirpath[len(base):].count(os.sep)
    if depth > 1:
        continue
    indent = "  " * depth
    print(indent + os.path.basename(dirpath or base) + "/")
    for fn in sorted(files):
        p = os.path.join(dirpath, fn)
        print(indent + "  %-22s %8.1f KB" % (fn, os.path.getsize(p) / 1024))
    for d in sorted(dirnames):
        print(indent + "  " + d + "/")
