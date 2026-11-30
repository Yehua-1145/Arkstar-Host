import io

W = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
w = io.open(W, encoding="utf-8").read()

# ---------- 1) 设置页：更多设置改成入口按钮 ----------
old_card = '''  <div class="card">
    <h2>更多设置</h2>
    <div class="row"><span>R18 抓图</span><span id="s-r18sw">—</span></div>
    <div class="mini" style="margin-top:8px">默认关闭。开启后才会自动下载成人向图集。</div>
    <div class="btns">
      <button id="btn-r18" onclick="askR18()">开启 R18 抓图</button>
    </div>
  </div>'''
new_card = '''  <div class="card">
    <h2>更多设置</h2>
    <div class="mini">抓图模式、抓取范围等高级选项</div>
    <div class="btns"><button onclick="openMore()">进入更多设置 →</button></div>
  </div>'''
if old_card in w:
    w = w.replace(old_card, new_card, 1)
    print("设置页改为入口按钮")

# ---------- 2) 新增「更多设置」独立页 ----------
if 'id="morepage"' not in w:
    page = '''
<!-- 更多设置（独立页） -->
<div id="morepage">
  <div class="fbhead">
    <button class="back" onclick="closeMore()">‹ 返回</button>
    <b>更多设置</b>
    <span style="width:64px"></span>
  </div>
  <div class="fbbody">
    <div class="card" style="margin:0 0 12px">
      <h2>抓图模式</h2>
      <div class="row"><span>深度抓图</span><span id="s-r18sw">—</span></div>
      <div class="mini" style="margin-top:10px">
        默认关闭，只抓普通图源。开启后会扩大抓取范围，可能包含 R18 内容。
      </div>
      <div class="btns">
        <button id="btn-r18" onclick="askR18()">开启深度抓图</button>
      </div>
      <div class="mini" id="morehint" style="margin-top:10px"></div>
    </div>
    <div class="card" style="margin:0">
      <h2>说明</h2>
      <div class="mini">
        · 关闭状态下只抓普通图源，占用更少空间<br>
        · 开启后抓取范围更大，图库增长更快<br>
        · 随时可以关闭，已下载的图片不会自动删除
      </div>
    </div>
  </div>
</div>
'''
    w = w.replace('<div class="toast" id="toast"></div>', page + '\n<div class="toast" id="toast"></div>', 1)
    print("更多设置独立页已加")

# 复用反馈页样式
w = w.replace("#fbpage{position:fixed;inset:0;z-index:80;",
              "#morepage{position:fixed;inset:0;z-index:80;background:var(--bg);display:none;\n"
              "  flex-direction:column;transform:translateX(100%);transition:transform .25s ease}\n"
              "#morepage.open{display:flex;transform:translateX(0)}\n"
              "#fbpage{position:fixed;inset:0;z-index:80;", 1)

# ---------- 3) 弹窗文案改「可能包含 R18 内容」 ----------
old_risk = '''    <h3>⚠️ 开启 R18 抓图</h3>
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
    </div>'''
new_risk = '''    <h3>⚠️ 开启深度抓图</h3>
    <div class="risk">
      开启后机器人会扩大抓取范围，从更多图源自动下载图片并保存到手机相册。
      <br><br>
      <b>该模式抓取的内容可能包含 R18 内容</b>，包括但不限于：
      <br>· 成人向写真 / 图集
      <br>· 成人向漫画
      <br><br>
      <b>风险提示：</b>
      <br>1. 这些内容仅限你本人设备使用，转发或传播可能违反法律法规
      <br>2. 图库会占用更多存储空间
      <br>3. 若手机被他人使用，相册里的内容会被看到
      <br>4. 部分图源需要代理才能访问
      <br><br>
      确认你已年满 18 周岁，并自行承担以上风险。
    </div>'''
if old_risk in w:
    w = w.replace(old_risk, new_risk, 1)
    print("弹窗文案已改")

# ---------- 4) JS：开关 + 页面控制 ----------
old_js = '''function askR18(){
  const on = $("btn-r18") && $("btn-r18").className === "danger";
  if(on){ setR18(false); return; }        // 已开启 -> 直接关
  $("r18modal").classList.add("open");    // 未开启 -> 先弹风险
}'''
new_js = '''function openMore(){
  $("morepage").classList.add("open");
  loadSettings();
}
function closeMore(){ $("morepage").classList.remove("open"); }

function askR18(){
  const on = $("btn-r18") && $("btn-r18").className === "danger";
  if(on){ setR18(false); return; }        // 已开启 -> 直接关
  $("r18modal").classList.add("open");    // 未开启 -> 先弹风险
}'''
if old_js in w:
    w = w.replace(old_js, new_js, 1)
    print("JS 页面控制已加")

# 保存成功后的提示文案
w = w.replace('toast(v ? "已开启 R18 抓图" : "已关闭 R18 抓图");',
              'toast(v ? "已开启深度抓图（可能含 R18 内容）" : "已关闭深度抓图");', 1)
w = w.replace('''      sw.innerHTML=on?'<span class="tag err">已开启</span>':'<span class="tag ok">已关闭</span>';''',
'''      sw.innerHTML=on?'<span class="tag err">已开启</span>':'<span class="tag ok">已关闭</span>';
      const hint=document.getElementById("morehint");
      if(hint) hint.textContent = on ? "当前：深度抓图（可能包含 R18 内容）" : "当前：普通抓图";''', 1)
w = w.replace('''      btn.textContent = on ? "关闭 R18 抓图" : "开启 R18 抓图";''',
'''      btn.textContent = on ? "关闭深度抓图" : "开启深度抓图";''', 1)

io.open(W, "w", encoding="utf-8").write(w)
print("完成")
