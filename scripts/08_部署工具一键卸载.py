import io

P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

# ---------------- Deployer：卸载能力 ----------------
method = '''
    # ---------- 卸载 ----------
    def kill_app_procs(self, serial, root=True):
        """只杀 cmdline 里带安装目录的进程，避免误杀别的实例。"""
        cmd = (
            "for d in /proc/[0-9]*; do "
            "c=$(tr '\\\\0' ' ' < $d/cmdline 2>/dev/null); "
            "case \\"$c\\" in *%s*) kill -9 ${d#/proc/} 2>/dev/null;; esac; "
            "done; echo done" % APP_DIR
        )
        rc, out, err = self.shell(cmd, serial=serial, root=root, timeout=60)
        return rc == 0

    def uninstall(self, serial, purge=False, with_proot=False, root=True):
        steps = []

        # 1) 备份配置（非彻底删除时）
        if not purge:
            rc, out, err = self.shell(
                "cp -f %s/config.json /sdcard/Download/botagent-config-backup.json" % APP_DIR,
                serial=serial, root=root, timeout=40)
            steps.append(("备份配置到 /sdcard/Download/", True, ""))

        # 2) 停进程
        ok = self.kill_app_procs(serial, root=root)
        steps.append(("停止进程", ok, ""))

        # 3) 删目录
        rc, out, err = self.shell("rm -rf " + APP_DIR, serial=serial, root=root, timeout=60)
        steps.append(("删除程序目录", rc == 0, err))

        # 4) 删开机自启
        rc, out, err = self.shell(
            "rm -f %s/.termux/boot/start-botagent.sh" % TERMUX_HOME,
            serial=serial, root=root, timeout=40)
        steps.append(("移除开机自启", rc == 0, ""))

        # 5) 清 sdcard 暂存
        self.shell("rm -rf " + PHONE_TMP, serial=serial, root=root, timeout=40)

        # 6) 可选删 proot
        if with_proot:
            rc, out, err = self.shell(
                "proot-distro remove ubuntu >/dev/null 2>&1; echo rc=$?",
                serial=serial, root=root, timeout=180)
            steps.append(("删除 proot Ubuntu", "rc=0" in out, err))

        return steps
'''

anchor = "    # ---------- 无 root 全自动：界面自动化 ----------"
if "def uninstall(" not in s:
    s = s.replace(anchor, method + "\n" + anchor, 1)
    print("Deployer.uninstall 已加")

# ---------------- UI：卸载按钮 ----------------
old_btn = '''        tk.Button(bot, text="打开控制台", width=12, command=self.open_console).pack(side="left")'''
new_btn = '''        tk.Button(bot, text="打开控制台", width=12, command=self.open_console).pack(side="left")
        tk.Button(bot, text="一键卸载", width=10, fg="#c0392b", command=self.uninstall).pack(side="left", padx=6)'''
if old_btn in s and "一键卸载" not in s:
    s = s.replace(old_btn, new_btn, 1)
    print("卸载按钮已加")

# ---------------- UI：卸载逻辑 ----------------
ui = '''
    def uninstall(self):
        if self.busy:
            return
        if not self.d.adb:
            messagebox.showerror("缺少 adb", "没找到 adb.exe。")
            return
        self.scan()
        if not self.serial:
            messagebox.showerror("没有设备", "请先连接手机。")
            return

        ans = messagebox.askyesnocancel(
            "确认卸载",
            "要从手机上卸载 Botagent 吗？\\n\\n"
            "选「是」：删除程序，配置备份到 /sdcard/Download/\\n"
            "选「否」：连配置一起彻底删除\\n"
            "选「取消」：什么都不做")
        if ans is None:
            return
        purge = (ans is False)
        with_proot = messagebox.askyesno(
            "proot 容器",
            "要不要连 proot Ubuntu 一起删？\\n\\n"
            "（约 500MB，里面有 Linux QQ 和登录状态；\\n"
            "   留着的话下次可以复用）")

        self.busy = True
        self.btn_go.config(state="disabled")

        def work():
            try:
                rooted = self.d.has_root(self.serial)
                self.log("开始卸载（%s）" % ("有 root" if rooted else "无 root"), "info")
                if not rooted:
                    self.log("无 root：需要在手机上手动跑一次卸载脚本", "warn")
                    self.d.shell("mkdir -p " + PHONE_TMP, serial=self.serial)
                    self.log("请让手机连电脑后，在 Termux 里执行：", "warn")
                    self.log("bash /sdcard/Download/botagent/uninstall.sh" % (), "info")
                else:
                    steps = self.d.uninstall(self.serial, purge=purge,
                                             with_proot=with_proot, root=True)
                    ok = True
                    for name, passed, err in steps:
                        if passed:
                            self.log("%s ✓" % name, "ok")
                        else:
                            ok = False
                            self.log("%s ✗ %s" % (name, (err or "").strip()[:150]), "err")
                    if ok:
                        self.log("卸载完成" + ("（含配置）" if purge else "（配置已备份）"), "ok")
                        messagebox.showinfo("卸载完成",
                                            "手机上已经没有 Botagent 了。\\n\\n"
                                            + ("配置也删了。" if purge else
                                               "配置备份在 /sdcard/Download/botagent-config-backup.json"))
                    else:
                        messagebox.showwarning("部分步骤失败", "看日志里的红色行。")
            except Exception as e:
                self.log("卸载出错：%s" % e, "err")
            finally:
                self.busy = False
                self.btn_go.config(state="normal")

        threading.Thread(target=work, daemon=True).start()
'''

anchor2 = "    def open_console(self):"
if "def uninstall(self):" not in s.split("def open_console")[0].rsplit("class App", 1)[-1]:
    s = s.replace(anchor2, ui + "\n" + anchor2, 1)
    print("卸载 UI 逻辑已加")

io.open(P, "w", encoding="utf-8").write(s)
print("完成")
