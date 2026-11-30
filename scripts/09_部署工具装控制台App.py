import io

P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

# ---------------- Deployer：推送控制台 APK ----------------
code = '''
    # ---------- 推送手机控制台 App ----------
    CONSOLE_PKGS = ["com.phoneagent"]

    def find_console_apk(self):
        here = base_dir()
        for n in ("Botagent.apk", "PhoneAgent.apk", "botagent.apk"):
            p = os.path.join(here, n)
            if os.path.isfile(p):
                return p
        for n in os.listdir(here):
            if n.lower().endswith(".apk") and ("botagent" in n.lower() or "phoneagent" in n.lower()):
                return os.path.join(here, n)
        return None

    def console_installed(self, serial):
        rc, out, _ = self.run(["shell", "pm list packages"], timeout=25, serial=serial)
        return any(("package:" + p) in (out or "") for p in self.CONSOLE_PKGS)

    def install_console(self, serial, launch=True, log=None):
        apk = self.find_console_apk()
        if not apk:
            return False, "没找到控制台安装包（Botagent.apk），请放到本程序同目录"

        if log:
            log("安装控制台 App：%s" % os.path.basename(apk))
        rc, out, err = self.run(["install", "-r", apk], timeout=180, serial=serial)
        blob = (out or "") + (err or "")
        ok = "Success" in blob
        if not ok:
            if "SHARED_USER" in blob.upper():
                for p in self.CONSOLE_PKGS + ["com.termux.boot"]:
                    self.run(["uninstall", p], timeout=60, serial=serial)
                rc, out, err = self.run(["install", "-r", apk], timeout=180, serial=serial)
                blob = (out or "") + (err or "")
                ok = "Success" in blob
            if not ok and "USER_RESTRICTED" in blob:
                return False, "小米系统拦了安装：开发者选项里打开「USB 安装」再试"

        if log:
            log("控制台 App %s" % ("安装成功" if ok else ("安装失败：" + blob.strip()[:120])),
                "ok" if ok else "err")
        if not ok:
            return False, blob.strip()[:200]

        if launch:
            self.run(["shell", "input keyevent 224"], timeout=15, serial=serial)
            self.run(["shell", "am start -n com.phoneagent/.MainActivity"], timeout=30, serial=serial)
            if log:
                log("已在手机上打开控制台")
        return True, ""
'''

anchor = "    # ---------- 卸载 ----------"
if "def install_console" not in s:
    s = s.replace(anchor, code + "\n" + anchor, 1)
    print("install_console 已加")

# ---------------- UI：新按钮 + 逻辑 ----------------
old_btn = '''        tk.Button(bot, text="一键卸载", width=10, fg="#c0392b", command=self.uninstall).pack(side="left", padx=6)'''
new_btn = '''        tk.Button(bot, text="一键卸载", width=10, fg="#c0392b", command=self.uninstall).pack(side="left", padx=6)
        tk.Button(bot, text="装控制台App", width=12, bg="#1f6feb", fg="white",
                  command=self.install_console).pack(side="left")'''
if old_btn in s and "装控制台App" not in s:
    s = s.replace(old_btn, new_btn, 1)
    print("按钮已加")

ui = '''
    def install_console(self):
        """把手机控制台 App（Botagent.apk）装到手机上并打开。"""
        if self.busy:
            return
        if not self.d.adb:
            messagebox.showerror("缺少 adb", "没找到 adb.exe。")
            return
        self.scan()
        if not self.serial:
            messagebox.showerror("没有设备", "请先连接手机。")
            return
        if not self.d.find_console_apk():
            messagebox.showerror("缺少安装包",
                                 "没找到 Botagent.apk。\\n\\n"
                                 "把 Botagent.apk 放到本程序同一目录再来点这个按钮。")
            return

        self.busy = True

        def work():
            try:
                ok, msg = self.d.install_console(
                    self.serial, launch=True,
                    log=lambda m, t=None: self.log(m, t))
                if ok:
                    self.log("控制台已装好并在手机上打开", "ok")
                    messagebox.showinfo("完成",
                                        "控制台 App 已安装并打开。\\n\\n"
                                        "以后在手机上直接点桌面图标即可。")
                else:
                    self.log("控制台安装失败：%s" % msg, "err")
                    messagebox.showwarning("没装上", msg)
            except Exception as e:
                self.log("出错：%s" % e, "err")
            finally:
                self.busy = False

        threading.Thread(target=work, daemon=True).start()
'''

anchor2 = "    def open_console(self):"
if "def install_console(self):" not in s.split("class App")[1]:
    s = s.replace(anchor2, ui + "\n" + anchor2, 1)
    print("UI 逻辑已加")

io.open(P, "w", encoding="utf-8").write(s)
print("完成")
