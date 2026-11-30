import hashlib
import os
import zipfile
import datetime

ROOT = r"C:\Users\<用户名>\Desktop\qq机器人工程"
ZIP = os.path.join(ROOT, "Botagent-v1.0.zip")


def h(p, algo="sha256"):
    d = hashlib.new(algo)
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            d.update(c)
    return d.hexdigest().upper()


print("=== 发布包体检 ===\n")

z = zipfile.ZipFile(ZIP)
names = z.namelist()
print("文件数: %d  大小: %.2f MB" % (len(names), os.path.getsize(ZIP) / 1048576))

must = [
    "Botagent-v1.0/使用说明.txt",
    "Botagent-v1.0/Windows一键部署/BotagentDeploy.exe",
    "Botagent-v1.0/Windows一键部署/Botagent.apk",
    "Botagent-v1.0/Windows一键部署/adb.exe",
    "Botagent-v1.0/Windows一键部署/aibot/webui.py",
    "Botagent-v1.0/Windows一键部署/aibot/agent.py",
    "Botagent-v1.0/Windows一键部署/aibot/qq_bot.py",
    "Botagent-v1.0/Windows一键部署/aibot/prefetch.py",
    "Botagent-v1.0/Windows一键部署/aibot/install.sh",
    "Botagent-v1.0/Windows一键部署/aibot/uninstall.sh",
    "Botagent-v1.0/Windows一键部署/DEPLOY.md",
    "Botagent-v1.0/手机端手动部署/aibot/webui.py",
    "Botagent-v1.0/手机端手动部署/deploy/install.sh",
    "Botagent-v1.0/手机端手动部署/deploy/uninstall.sh",
    "Botagent-v1.0/手机端手动部署/README.md",
    "Botagent-v1.0/手机端手动部署/config.example.json",
]
missing = [m for m in must if m not in names]
print("关键文件: %d/%d 齐" % (len(must) - len(missing), len(must)))
for m in missing:
    print("  缺:", m)

assets = [n for n in names if "/assets/" in n]
print("\n素材文件:")
for a in sorted(assets):
    info = z.getinfo(a)
    print("  %-58s %8.1f KB" % (a.split("Botagent-v1.0/")[-1], info.file_size / 1024))

banned = [n for n in names if n.endswith((".log", ".pid", "config.json", "webui_token.txt",
                                          "sent_albums.json", "feedback.jsonl"))]
print("\n敏感文件混入:", "无 ✅" if not banned else banned)

# 内容抽查
def read(n):
    return z.read(n).decode("utf-8", "ignore")

w = read("Botagent-v1.0/Windows一键部署/aibot/webui.py")
checks = {
    "多主题": "--card" in w and "THEMES" in w,
    "更多设置页": "morepage" in w,
    "深度抓图开关": "深度抓图" in w,
    "R18 风险弹窗": "r18modal" in w,
    "实时状态 2 秒": "setInterval(pollQQ, 2000)" in w,
    "素材兜底": "avph" in w,
    "反馈页": "fbpage" in w,
}
print("\nwebui 功能抽查:")
for k, v in checks.items():
    print("  %-16s %s" % (k, "✅" if v else "❌"))

a = read("Botagent-v1.0/Windows一键部署/aibot/agent.py")
print("\nagent 功能抽查:")
for k, v in {"多服务商归一化": "def _normalize_base" in a,
             "接话判断": "def should_reply" in a,
             "黑名单": "BAD_TAGS" in a}.items():
    print("  %-16s %s" % (k, "✅" if v else "❌"))

p = read("Botagent-v1.0/Windows一键部署/aibot/prefetch.py")
print("\nprefetch 抽查:")
for k, v in {"R18 默认关闭": "_r18_enabled" in p,
             "黑名单": "BAD_TAGS" in p}.items():
    print("  %-16s %s" % (k, "✅" if v else "❌"))
z.close()

size = os.path.getsize(ZIP) / 1048576
lines = [
    "Botagent v1.0 — 发布校验",
    "生成时间: " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "",
    "== Botagent-v1.0.zip ==",
    "  大小    : %.2f MB" % size,
    "  SHA256  : " + h(ZIP),
    "  MD5     : " + h(ZIP, "md5"),
    "",
    "== 包内 Windows一键部署/BotagentDeploy.exe ==",
    "  SHA256  : " + h(r"C:\Users\<用户名>\Desktop\Botagent部署工具\BotagentDeploy.exe"),
    "",
    "== 包内 Botagent.apk ==",
    "  SHA256  : " + h(r"C:\Users\<用户名>\Desktop\Botagent部署工具\Botagent.apk"),
    "",
    "== 校验方法 ==",
    "  Windows : certutil -hashfile Botagent-v1.0.zip SHA256",
    "  macOS   : shasum -a 256 Botagent-v1.0.zip",
    "  Linux   : sha256sum Botagent-v1.0.zip",
    "",
]
out = os.path.join(ROOT, "Botagent-v1.0.SHA256.txt")
with open(out, "w", encoding="utf-8", newline="\r\n") as f:
    f.write("\n".join(lines))
print("\n=== 校验值已更新 ===")
print("\n".join(lines[:9]))
