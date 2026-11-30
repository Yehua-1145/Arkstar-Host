import io
P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

# 部署成功后自动装控制台 App
old = '''        if ok:
            self.log("部署完成", "ok")
            self.log("控制台：http://127.0.0.1:8080/app", "info")
            self.log("token：%s" % token, "info")
            self.show_token = token
            messagebox.showinfo("部署完成",
                                "已经装好并启动。\\n\\n"
                                "在手机浏览器打开：\\nhttp://127.0.0.1:8080/app\\n\\n"
                                "token：%s\\n（首次会显示二维码，扫码登录 QQ）" % token)
        else:
            messagebox.showwarning("部分步骤失败", "看日志里的红色行。")'''

new = '''        if ok:
            self.log("部署完成", "ok")
            self.log("控制台：http://127.0.0.1:8080/app", "info")
            self.log("token：%s" % token, "info")
            self.show_token = token

            # 顺手把手机控制台 App 装上并打开
            self.log("安装手机控制台 App…", "info")
            app_ok, app_msg = self.d.install_console(
                self.serial, launch=True,
                log=lambda m, t=None: self.log(m, t))

            tip = ("已经装好并启动。\\n\\n"
                   "手机浏览器打开：\\nhttp://127.0.0.1:8080/app\\n\\n"
                   "token：%s\\n（首次显示二维码，扫码登录 QQ）" % token)
            if app_ok:
                tip += "\\n\\n手机控制台 App 也装好了，桌面上多了个 Botagent 图标。"
            else:
                tip += "\\n\\n控制台 App 没装上：%s\\n（不影响使用，浏览器也能进）" % (app_msg or "未知原因")
            messagebox.showinfo("部署完成", tip)
        else:
            messagebox.showwarning("部分步骤失败", "看日志里的红色行。")'''

if old in s:
    s = s.replace(old, new, 1)
    io.open(P, "w", encoding="utf-8").write(s)
    print("部署后自动装控制台 App 已加")
else:
    print("锚点没找到")
