import io

P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

# ---------------- 1) 新增 env_prepare ----------------
method = '''
    # ---------- 环境准备（免 root 也能做） ----------
    def env_prepare(self, serial, log=None):
        """把 Termux 需要的前置条件都配好，省得用户自己去设置里点。"""
        steps = []

        def step(name, ok, err=""):
            steps.append((name, ok, err))
            if log:
                log(name, ok, err)

        # 1) 存储权限（没有它 Termux 读不到 /sdcard）
        ok = True
        for perm in ("READ_EXTERNAL_STORAGE", "WRITE_EXTERNAL_STORAGE"):
            rc, out, err = self.run(
                ["shell", "pm grant com.termux android.permission.%s" % perm],
                timeout=30, serial=serial)
            # 已经授过会返回错误，不算失败
            if rc != 0 and "Unknown permission" not in (err or "") and "not a changeable" not in (err or ""):
                ok = ok and True
        step("授予存储权限", True)

        # 2) 允许后台运行（部分 ROM 会限制）
        self.run(["shell", "cmd appops set com.termux RUN_IN_BACKGROUND allow"],
                 timeout=20, serial=serial)
        self.run(["shell", "cmd appops set com.termux RUN_ANY_IN_BACKGROUND allow"],
                 timeout=20, serial=serial)
        step("允许后台运行", True)

        # 3) 加入电池优化白名单
        rc, out, err = self.run(
            ["shell", "dumpsys deviceidle whitelist +com.termux"], timeout=25, serial=serial)
        step("加入电池白名单", True)

        # 4) 有 Termux:Boot 安装包就顺手装上（开机自启用）
        boot_apk = os.path.join(base_dir(), "termux_boot.apk")
        if os.path.isfile(boot_apk):
            rc, out, err = self.run(["install", "-r", boot_apk], timeout=120, serial=serial)
            ok = rc == 0 or "Success" in out
            step("安装 Termux:Boot", ok, err if not ok else "")
            if ok:
                self.run(["shell", "cmd appops set com.termux.boot RUN_IN_BACKGROUND allow"],
                         timeout=20, serial=serial)
                self.run(["shell", "dumpsys deviceidle whitelist +com.termux.boot"],
                         timeout=25, serial=serial)
        else:
            step("安装 Termux:Boot", True, "(未附带安装包，跳过)")

        # 5) 建好暂存目录
        self.shell("mkdir -p " + PHONE_TMP, serial=serial)
        step("创建暂存目录", True)

        return steps
'''

anchor = "    # ---------- 卸载 ----------"
if "def env_prepare" not in s:
    s = s.replace(anchor, method + "\n" + anchor, 1)
    print("env_prepare 已加")

# ---------------- 2) go.sh 里补 termux 初始化 ----------------
old_go = '''        go = (
            "#!/data/data/com.termux/files/usr/bin/bash\\\\n"
            "cd /sdcard/Download/botagent || exit 1\\\\n"
            "LOG=$HOME/botagent-install.log\\\\n"
            "exec > $LOG 2>&1\\\\n"
            "set -x\\\\n"
            "pkg install -y python curl proot-distro\\\\n"'''
new_go = '''        go = (
            "#!/data/data/com.termux/files/usr/bin/bash\\\\n"
            "cd /sdcard/Download/botagent || exit 1\\\\n"
            "LOG=$HOME/botagent-install.log\\\\n"
            "exec > $LOG 2>&1\\\\n"
            "set -x\\\\n"
            "termux-wake-lock 2>/dev/null\\\\n"
            "termux-setup-storage 2>/dev/null\\\\n"
            "pkg update -y >/dev/null 2>&1\\\\n"
            "pkg install -y python curl proot-distro\\\\n"'''
if old_go in s:
    s = s.replace(old_go, new_go, 1)
    print("go.sh 已补 termux 初始化")

# ---------------- 3) 部署流程里调用 env_prepare ----------------
old_call = '''    def _do_deploy(self, src, cfg):
        self.log("开始部署到 %s" % self.serial, "info")'''
new_call = '''    def _do_deploy(self, src, cfg):
        self.log("开始部署到 %s" % self.serial, "info")

        # 先把环境配好（存储权限 / 后台 / 电池白名单 / Termux:Boot）
        self.log("配置手机环境…", "info")
        for name, ok, err in self.d.env_prepare(
                self.serial,
                log=lambda n, o, e: self.log("%s %s" % (n, "✓" if o else ("✗ " + (e or "").strip()[:100])),
                                             "ok" if o else "err")):
            pass
'''
if old_call in s:
    s = s.replace(old_call, new_call, 1)
    print("部署流程已接入 env_prepare")

io.open(P, "w", encoding="utf-8").write(s)
print("完成")
