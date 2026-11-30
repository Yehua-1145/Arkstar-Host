import io

P = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
s = io.open(P, encoding="utf-8").read()

# ---------- 1) 状态轮询改成 2 秒、始终刷新顶部圆点 ----------
old = '''async function loadStatus(){
  try{
    const d=await jget("/api/qq");
    const on=d.online===true;
    $("dot").className="dot "+(on?"on":"off");
    $("hdr").textContent=on?"在线":"离线";
    $("s-qq").textContent=on?"已登录":"未登录";
    $("s-ports").textContent=(d.ports||[]).join(" / ")||"无";
    $("s-proc").textContent=(d.bot??"?")+" / "+(d.proot??"?");
    $("s-mode").textContent=(d.mode||"—").toUpperCase();
    const m=await jget("/api/gallery");
    $("s-r18").textContent="cos "+(m.cos??0)+" · set "+(m.set??0)+" · manga "+(m.manga??0)+"（共 "+(m.total??0)+"）";
    $("s-safe").textContent=(m.safe??0)+" 张";
    $("s-mem").textContent=(m.mem_mb??"?")+" MB 可用";
  }catch(e){$("hdr").textContent="连接失败"}
}'''

new = '''let _gal = {ts:0};

/* 顶部状态：每 2 秒刷一次，不管在哪个页签都更新 */
async function pollQQ(){
  if(document.hidden) return;
  try{
    const d=await jget("/api/qq");
    const on=d.online===true;
    $("dot").className="dot "+(on?"on":"off");
    $("hdr").textContent=on?"在线":"离线";
    $("hdr").style.color=on?"#3fb950":"#f85149";
    if($("t-status").classList.contains("active")) fillStatus(d);
    else window._lastQQ = d;
  }catch(e){
    $("dot").className="dot off";
    $("hdr").textContent="连接失败";
    $("hdr").style.color="#f85149";
  }
}

function fillStatus(d){
  if(!d) return;
  const on=d.online===true;
  $("s-qq").textContent=on?"已登录":"未登录";
  $("s-qq").style.color=on?"#3fb950":"#f85149";
  $("s-ports").textContent=(d.ports||[]).join(" / ")||"无";
  $("s-proc").textContent=(d.bot??"?")+" / "+(d.proot??"?");
  $("s-mode").textContent=(d.mode||"—").toUpperCase();
}

/* 图库数字不用刷太勤 */
async function loadGallery(){
  if(document.hidden) return;
  if(Date.now()-_gal.ts < 10000) return;
  _gal.ts=Date.now();
  try{
    const m=await jget("/api/gallery");
    $("s-r18").textContent="cos "+(m.cos??0)+" · set "+(m.set??0)+" · manga "+(m.manga??0)+"（共 "+(m.total??0)+"）";
    $("s-safe").textContent=(m.safe??0)+" 张";
    $("s-mem").textContent=(m.mem_mb??"?")+" MB 可用";
  }catch(e){}
}

async function loadStatus(){
  await pollQQ();
  fillStatus(window._lastQQ);
  await loadGallery();
}'''

if old in s:
    s = s.replace(old, new, 1)
    print("实时刷新逻辑已替换")

# ---------- 2) 定时器：2 秒轮询，页面回来立即刷 ----------
old_t = '''loadStatus();
setInterval(()=>{if($("t-status").classList.contains("active"))loadStatus()},5000);'''
new_t = '''loadStatus();
setInterval(pollQQ, 2000);
setInterval(loadGallery, 15000);
document.addEventListener("visibilitychange", ()=>{ if(!document.hidden) { pollQQ(); loadGallery(); } });'''
if old_t in s:
    s = s.replace(old_t, new_t, 1)
    print("定时器已改 2 秒")

# ---------- 3) 状态页加一行「最后更新」 ----------
old_row = '''    <div class="row"><span>可用内存</span><span id="s-mem">—</span></div>'''
new_row = '''    <div class="row"><span>可用内存</span><span id="s-mem">—</span></div>
    <div class="row"><span>最后刷新</span><span id="s-ts">—</span></div>'''
if old_row in s and "s-ts" not in s:
    s = s.replace(old_row, new_row, 1)
    print("加了刷新时间行")

s = s.replace('''  $("s-mode").textContent=(d.mode||"—").toUpperCase();
}''',
'''  $("s-mode").textContent=(d.mode||"—").toUpperCase();
  const t=document.getElementById("s-ts");
  if(t) t.textContent=new Date().toLocaleTimeString("zh-CN",{hour12:false});
}''', 1)

io.open(P, "w", encoding="utf-8").write(s)
print("完成")
