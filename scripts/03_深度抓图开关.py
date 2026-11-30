import io

# ================= 1) prefetch.py：默认不抓 r18 =================
P = r"D:\BaiduNetdiskDownload\_probe\new\prefetch.py"
s = io.open(P, encoding="utf-8").read()

helper = '''def _r18_enabled():
    """是否允许抓 R18。默认关闭，需要用户在控制台「更多设置」里手动开启。"""
    try:
        import json as _json
        with open("/data/data/com.termux/files/home/aibot/config.json", encoding="utf-8") as f:
            d = _json.load(f)
        return bool(d.get("r18_prefetch"))
    except Exception:
        return False


'''
if "_r18_enabled" not in s:
    anchor = "def _proxy_up():"
    i = s.index(anchor)
    s = s[:i] + helper + s[i:]
    print("prefetch: _r18_enabled 已加")

# 在主流程里拦掉 r18
old = '''    n_r18 = need_r18'''
if old in s:
    s = s.replace(old, '''    if not _r18_enabled():
        log("r18 抓图默认关闭（要开启：控制台 → 设置 → 更多设置）")
        n_r18 = 0
    else:
        n_r18 = need_r18''', 1)
    print("prefetch: r18 开关已接入")

io.open(P, "w", encoding="utf-8").write(s)

# ================= 2) webui.py：设置页 + 接口 =================
W = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
w = io.open(W, encoding="utf-8").read()

# ---- 2.1 后端：/api/settings ----
get_route = '''        if path == "/api/settings":
            cfg = _cfg_read()
            self._json({"r18_prefetch": bool(cfg.get("r18_prefetch"))})
            return

'''
if "/api/settings" not in w:
    anchor = '        if path == "/api/model":'
    i = w.index(anchor)
    w = w[:i] + get_route + w[i:]
    print("webui: GET /api/settings 已加")

post_route = '''        if path == "/api/settings":
            if not self._guard_dangerous():
                return
            import json as _j
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = _j.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except Exception as e:
                self._json({"ok": False, "error": "解析失败: %s" % e})
                return
            cfg = _cfg_read()
            if "r18_prefetch" in body:
                cfg["r18_prefetch"] = bool(body["r18_prefetch"])
            try:
                _cfg_write(cfg)
                self._json({"ok": True, "r18_prefetch": bool(cfg.get("r18_prefetch"))})
            except Exception as e:
                self._json({"ok": False, "error": str(e)})
            return

'''
if "/api/settings" not in w.split("def do_POST")[1][:3000]:
    anchor = '        if path == "/api/console":'
    i = w.index(anchor)
    w = w[:i] + post_route + w[i:]
    print("webui: POST /api/settings 已加")

# ---- 2.2 前端：更多设置卡片 ----
old_card = '''  <div class="card">
    <h2>反馈</h2>'''
new_card = '''  <div class="card">
    <h2>更多设置</h2>
    <div class="row"><span>R18 抓图</span><span id="s-r18sw">—</span></div>
    <div class="mini" style="margin-top:8px">默认关闭。开启后才会自动下载成人向图集。</div>
    <div class="btns">
      <button id="btn-r18" onclick="askR18()">开启 R18 抓图</button>
    </div>
  </div>

  <div class="card">
    <h2>反馈</h2>'''
if old_card in w and "更多设置" not in w:
    w = w.replace(old_card, new_card, 1)
    print("webui: 更多设置卡片已加")

# ---- 2.3 前端：弹窗 + 逻辑 ----
modal = '''
<!-- R18 风险确认弹窗 -->
<div id="r18modal">
  <div class="r18box">
    <h3>⚠️ 开启 R18 抓图</h3>
    <div class="risk">
      开启后机器人会自动从成人向图源下载图片并保存到手机相册，包括：
      <br>· 成人向 cosplay 写真
      <br>· 成人向漫画 / 图集
      <br><br>
      <b>风险提示：</b>
      <br>1. 这些内容仅限你本人设备使用，转发或传播可能违反法律法规
      <br>2. 图库会占用更多存储空间
      <br>3. 若手机被他人使用，相册里的内容会被看到
      <br>4. 部分图源需要代理才能访问
      <br><br>
      确认你已年满 18 周岁，并自行承担以上风险。
    </div>
    <div class="btns">
      <button class="danger" onclick="setR18(true)">我已了解，开启</button>
      <button onclick="closeR18()">取消</button>
    </div>
  </div>
</div>
'''
if 'id="r18modal"' not in w:
    w = w.replace('<div class="toast" id="toast"></div>', modal + '\n<div class="toast" id="toast"></div>', 1)
    print("webui: 弹窗已加")

css = '''
/* R18 确认弹窗 */
#r18modal{position:fixed;inset:0;z-index:90;background:rgba(0,0,0,.72);display:none;
  align-items:center;justify-content:center;padding:20px}
#r18modal.open{display:flex}
.r18box{background:var(--card);border:1px solid var(--line);border-radius:16px;
  padding:20px;max-width:420px;width:100%;max-height:86vh;overflow:auto}
.r18box h3{margin:0 0 12px;font-size:17px;color:#f85149}
.r18box .risk{font-size:13px;line-height:1.75;color:var(--fg)}
.r18box .risk b{color:#f85149}
'''
if ".r18box{" not in w:
    w = w.replace("img.qr{width:230px;", css + "img.qr{width:230px;", 1)
    print("webui: 弹窗样式已加")

js = '''
/* ---------------- R18 抓图开关 ---------------- */
async function loadSettings(){
  try{
    const d=await jget("/api/settings");
    const on=!!d.r18_prefetch;
    const sw=$("s-r18sw"), btn=$("btn-r18");
    if(sw){
      sw.innerHTML=on?'<span class="tag err">已开启</span>':'<span class="tag ok">已关闭</span>';
    }
    if(btn){
      btn.textContent = on ? "关闭 R18 抓图" : "开启 R18 抓图";
      btn.className = on ? "danger" : "";
    }
  }catch(e){}
}
function askR18(){
  const on = $("btn-r18") && $("btn-r18").className === "danger";
  if(on){ setR18(false); return; }        // 已开启 -> 直接关
  $("r18modal").classList.add("open");    // 未开启 -> 先弹风险
}
function closeR18(){ $("r18modal").classList.remove("open"); }
async function setR18(v){
  const d=await jpost("/api/settings",{r18_prefetch:!!v});
  closeR18();
  if(d.ok){
    toast(v ? "已开启 R18 抓图" : "已关闭 R18 抓图");
    loadSettings();
  }else{
    toast("保存失败：" + (d.error||""));
  }
}
'''
if "function askR18" not in w:
    w = w.replace("/* ---------------- 主题 / 反馈 ---------------- */", js + "\n/* ---------------- 主题 / 反馈 ---------------- */", 1)
    print("webui: 开关 JS 已加")

# 进入设置页时加载开关状态
w = w.replace('''    if(d.dataset.t==="console"){ loadLog(); loadQR(); }''',
'''    if(d.dataset.t==="console"){ loadLog(); loadQR(); }
    if(d.dataset.t==="settings"){ loadSettings(); }''', 1)

# 启动时也读一次
w = w.replace('''loadStatus();
setInterval(pollQQ, 2000);''',
'''loadStatus();
loadSettings();
setInterval(pollQQ, 2000);''', 1)

io.open(W, "w", encoding="utf-8").write(w)
print("webui 完成")
