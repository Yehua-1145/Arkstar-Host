import io

P = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
s = io.open(P, encoding="utf-8").read()

old_hdr = '''  <span class="mini" id="hdr"></span>
</header>'''
new_hdr = '''  <span class="mini" id="hdr"></span>
  <button id="btn-refresh" onclick="refreshNow()" title="立即刷新状态">⟳</button>
</header>'''

if 'id="btn-refresh"' in s:
    print("已存在，跳过")
else:
    assert old_hdr in s, "锚点仍不对"
    s = s.replace(old_hdr, new_hdr, 1)
    print("头部刷新按钮已加")

css = '''
#btn-refresh{background:none;border:1px solid var(--line);color:var(--fg);
  border-radius:8px;width:30px;height:30px;font-size:16px;line-height:1;
  margin-left:8px;padding:0;cursor:pointer}
#btn-refresh:active{background:var(--line)}
#btn-refresh.spin{animation:spin .7s linear infinite}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
'''
if "#btn-refresh{" not in s:
    s = s.replace("img.qr{width:230px;", css + "img.qr{width:230px;", 1)
    print("样式已加")

js = '''
/* 手动刷新：在线状态 + 图库，立即生效 */
async function refreshNow(){
  const b = document.getElementById("btn-refresh");
  if(b) b.classList.add("spin");
  try{
    _gal.ts = 0;
    await pollQQ();
    await loadGallery();
    if($("t-status") && $("t-status").classList.contains("active")) fillStatus(window._lastQQ);
    toast("已刷新");
  }catch(e){
    toast("刷新失败");
  }finally{
    setTimeout(function(){ if(b) b.classList.remove("spin"); }, 500);
  }
}
'''
if "function refreshNow" not in s:
    s = s.replace("function fillStatus(d){", js + "\nfunction fillStatus(d){", 1)
    print("refreshNow 已加")

s = s.replace('<button onclick="loadStatus()">刷新</button>',
              '<button onclick="refreshNow()">刷新</button>', 1)

io.open(P, "w", encoding="utf-8").write(s)
print("写入完成")
