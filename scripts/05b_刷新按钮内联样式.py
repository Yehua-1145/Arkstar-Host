import io

P = r"D:\BaiduNetdiskDownload\_probe\new\webui.py"
s = io.open(P, encoding="utf-8").read()

old = '<button id="btn-refresh" onclick="refreshNow()" title="立即刷新状态">⟳</button>'
new = (
    '<button id="btn-refresh" onclick="refreshNow()" title="立即刷新状态" '
    'style="flex:0 0 auto;width:36px;height:36px;min-width:36px;padding:0;margin:0;'
    'border-radius:50%;font-size:17px;line-height:1;background:transparent;'
    'color:var(--fg);border:1px solid var(--line)">⟳</button>'
)

if "style=\"flex:0 0 auto;width:36px" in s:
    print("已有内联样式")
elif old in s:
    s = s.replace(old, new, 1)
    io.open(P, "w", encoding="utf-8").write(s)
    print("已改为内联样式")
else:
    print("没找到按钮标签")
