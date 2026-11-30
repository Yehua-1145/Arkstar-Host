import hashlib
import os
import shutil

ROOT = r"C:\Users\<用户名>\Desktop\qq机器人工程"
SRC = os.path.join(ROOT, "源码", "aibot")
TOOL = r"C:\Users\<用户名>\Desktop\Botagent部署工具"
TOOL_AIBOT = os.path.join(TOOL, "aibot")

# 1) 桌面工具里的 aibot 与源码同步
os.makedirs(TOOL_AIBOT, exist_ok=True)
for f in os.listdir(SRC):
    p = os.path.join(SRC, f)
    if os.path.isfile(p) and f.endswith((".py", ".sh")):
        shutil.copy2(p, os.path.join(TOOL_AIBOT, f))

# 2) assets：公开版用默认素材
src_assets = os.path.join(SRC, "assets")
dst_assets = os.path.join(TOOL_AIBOT, "assets")
os.makedirs(dst_assets, exist_ok=True)
for f in ("welcome.webp", "welcome.png", "bili_avatar.png"):
    p = os.path.join(src_assets, f)
    if os.path.isfile(p):
        shutil.copy2(p, os.path.join(dst_assets, f))

# 3) 你个人的图单独放「我的素材」，不进发布包
mine = os.path.join(TOOL, "我的素材")
os.makedirs(mine, exist_ok=True)
pairs = [
    (r"C:\Users\<用户名>\Desktop\鱼.gif", "welcome.gif"),
    (r"D:\BaiduNetdiskDownload\_probe\bili_avatar_512.png", "bili_avatar.png"),
]
for src, name in pairs:
    if os.path.isfile(src):
        shutil.copy2(src, os.path.join(mine, name))
        shutil.copy2(src, os.path.join(dst_assets, name))

def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:10]

print("=== 同步后的 aibot ===")
for f in sorted(os.listdir(TOOL_AIBOT)):
    p = os.path.join(TOOL_AIBOT, f)
    if os.path.isfile(p):
        print("  %-16s %7d B  %s" % (f, os.path.getsize(p), md5(p)))

print("\n=== assets ===")
for f in sorted(os.listdir(dst_assets)):
    p = os.path.join(dst_assets, f)
    if os.path.isfile(p):
        print("  %-18s %8d B" % (f, os.path.getsize(p)))

print("\n=== 我的素材（不进发布包）===")
for f in sorted(os.listdir(mine)):
    p = os.path.join(mine, f)
    if os.path.isfile(p):
        print("  %-18s %8d B" % (f, os.path.getsize(p)))
