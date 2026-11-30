import io

W = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
w = io.open(W, encoding="utf-8").read()

# ---------- 1) 后端：新增「强制出二维码」动作 ----------
old = '''    if action == "restart_napcat":
        rc, o, e = run("sh /data/local/tmp/restart_nap.sh", 180)
        return (rc == 0), "NapCat 重启中（约 60 秒）", {}'''

new = '''    if action == "restart_napcat":
        rc, o, e = run("sh /data/local/tmp/restart_nap.sh", 180)
        return (rc == 0), "NapCat 重启中（约 60 秒）", {}

    if action == "qr_restart":
        # 快速登录/密码登录都失败时，强制走扫码：临时停用凭据文件再重启
        run("if [ -f /data/local/tmp/.napcat_secret ]; then "
            "mv -f /data/local/tmp/.napcat_secret /data/local/tmp/.napcat_secret.off; fi", 20)
        run("rm -f " + QR_PATH + " 2>/dev/null", 20)
        rc, o, e = run("sh /data/local/tmp/restart_nap.sh", 180)
        return (rc == 0), "正在强制重新生成二维码（约 50~70 秒）", {}'''

if 'action == "qr_restart"' not in w:
    if old in w:
        w = w.replace(old, new, 1)
        print("后端 qr_restart 已加")
    else:
        print("❌ 后端锚点没找到")

# ---------- 2) /api/qr.png 缺图时给出可读原因 ----------
old_404 = '''        if not _os.path.isfile(QR_PATH):
            self._json({"error": "还没有二维码，先点「重启 NapCat」"})'''
if old_404 in w:
    w = w.replace(old_404,
'''        if not _os.path.isfile(QR_PATH):
            st = _qr_state() or {}
            self._json({"error": "还没有二维码",
                        "hint": st.get("hint", "点下面的「重新生成二维码」按钮"),
                        "online": st.get("online", False)})''', 1)
    print("qr.png 缺图提示已改")

# ---------- 3) 前端：控制台加「重新生成二维码」按钮 ----------
old_btn = '''      <button onclick="act('restart_napcat')">重启 NapCat</button>'''
new_btn = '''      <button class="danger" onclick="act('qr_restart')">重新生成二维码</button>
      <button onclick="act('restart_napcat')">重启 NapCat</button>'''
if old_btn in w and "qr_restart'" not in w.split("function act")[0]:
    w = w.replace(old_btn, new_btn, 1)
    print("控制台按钮已加")

# ---------- 4) 前端：二维码区显示状态提示 ----------
old_qr = '''    if(force||d.url!==qlast){qlast=d.url;$("qrimg").src="/api/qr.png?token="+T+"&t="+Date.now()}'''
new_qr = '''    const hint=$("qrhint");
    if(d.online){ if(hint) hint.textContent="QQ 已在线，不需要二维码"; }
    else if(!d.url){ if(hint) hint.textContent="还没生成二维码 —— 点「重新生成二维码」"; }
    else if(hint) hint.textContent="有效时间约 3 分钟，过期会自动刷新";
    if(force||d.url!==qlast){qlast=d.url;$("qrimg").src="/api/qr.png?token="+T+"&t="+Date.now()}'''
if old_qr in w:
    w = w.replace(old_qr, new_qr, 1)
    print("二维码状态提示已加")

# 加个提示元素
old_img = '''<img id="qrimg"'''
if 'id="qrhint"' not in w:
    w = w.replace('''<img id="qrimg"''',
                  '''<div class="mini" id="qrhint" style="margin:8px 0"></div>\n<img id="qrimg"''', 1)
    print("提示元素已加")

io.open(W, "w", encoding="utf-8").write(w)
print("完成")
