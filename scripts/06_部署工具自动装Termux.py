import io

P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

# ---------------- 1) Termux 下载 & 安装 ----------------
code = '''
    # ---------- Termux 自动安装（缺失时由电脑下载再推手机） ----------
    TERMUX_URLS = [
        "https://github.com/termux/termux-app/releases/download/v0.118.1/"
        "termux-app_v0.118.1+github-debug_arm64-v8a.apk",
        "https://github.com/termux/termux-app/releases/download/v0.118.0/"
        "termux-app_v0.118.0+github-debug_arm64-v8a.apk",
    ]

    def _local_termux_apk(self):
        """先看 exe 同目录有没有现成的 apk，有就直接用（离线可用）。"""
        here = base_dir()
        for n in os.listdir(here):
            low = n.lower()
            if low.startswith("termux") and low.endswith(".apk") and "boot" not in low:
                return os.path.join(here, n)
        return None

    def download_termux(self, log=None, progress=None):
        """下载 Termux 安装包到临时目录，返回路径（失败返回 None）。"""
        import urllib.request

        dst = os.path.join(os.environ.get("TEMP", "."), "termux-arm64.apk")
        if os.path.isfile(dst) and os.path.getsize(dst) > 20 * 1024 * 1024:
            if log:
                log("用已下载的 Termux 包（%d MB）" % (os.path.getsize(dst) // 1048576))
            return dst

        for url in self.TERMUX_URLS:
            try:
                if log:
                    log("下载 Termux：%s" % url.split("/")[-1])
                req = urllib.request.Request(url, headers={"User-Agent": "Botagent-Deploy"})

                def hook(count, block, total):
                    if progress and total > 0:
                        progress(count * block, total)

                urllib.request.urlretrieve(req.full_url, dst, reporthook=hook)
                if os.path.getsize(dst) > 20 * 1024 * 1024:
                    if log:
                        log("下载完成（%d MB）" % (os.path.getsize(dst) // 1048576), "ok")
                    return dst
            except Exception as e:
                if log:
                    log("下载失败：%s" % str(e)[:120], "warn")
        return None

    def ensure_termux(self, serial, log=None, progress=None):
        """确保手机装了 Termux；没装就由电脑下载 + 安装。返回 (ok, freshly_installed)。"""
        if self.termux_installed(serial):
            if log:
                log("手机已装 Termux", "ok")
            return True, False

        apk = self._local_termux_apk()
        if apk:
            if log:
                log("用本地 Termux 包：%s" % os.path.basename(apk))
        else:
            apk = self.download_termux(log=log, progress=progress)
        if not apk:
            if log:
                log("没能拿到 Termux 安装包（网络不通，且本地没有 apk）", "err")
            return False, False

        if log:
            log("安装 Termux 到手机…")
        rc, out, err = self.run(["install", "-r", apk], timeout=300, serial=serial)
        ok = "Success" in (out + err)
        if log:
            log("安装 Termux %s" % ("成功" if ok else ("失败：" + (err or out).strip()[:150])),
                "ok" if ok else "err")
        if not ok:
            return False, False

        # 装完首次启动要下 bootstrap，先给足时间
        if log:
            log("首次启动 Termux（要等它下载基础组件，约 40~90 秒）…")
        self.screen_on(serial)
        self.open_termux(serial)
        time.sleep(55)
        return True, True
'''

anchor = "    # ---------- 环境准备（免 root 也能做） ----------"
if "def ensure_termux" not in s:
    s = s.replace(anchor, code + "\n" + anchor, 1)
    print("ensure_termux 已加")

# ---------------- 2) 部署流程里调用 ----------------
old = '''        # 先把环境配好（存储权限 / 后台 / 电池白名单 / Termux:Boot）
        self.log("配置手机环境…", "info")'''
new = '''        # 0) 手机没装 Termux 就由电脑下载并安装
        ok_tx, fresh = self.d.ensure_termux(
            self.serial, log=lambda m, t=None: self.log(m, t))
        if not ok_tx:
            self.log("Termux 没装成功，部署中止", "err")
            messagebox.showerror("缺少 Termux",
                                 "手机上没装 Termux， 自动安装也没成功。\\n\\n"
                                 "可以：联网后重试，或手动装官方 Termux 再点部署。")
            return

        # 1) 先把环境配好（存储权限 / 后台 / 电池白名单 / Termux:Boot）
        self.log("配置手机环境…", "info")'''
if old in s:
    s = s.replace(old, new, 1)
    print("部署流程已接入 ensure_termux")

io.open(P, "w", encoding="utf-8").write(s)
print("完成")
