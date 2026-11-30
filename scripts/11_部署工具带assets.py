import io
P = r"C:\Users\<用户名>\Desktop\qq机器人工程\源码\deploy\pc\BotagentDeploy.py"
s = io.open(P, encoding="utf-8").read()

old = '''    def push_files(self, src, serial, progress=None):
        files = [f for f in os.listdir(src) if f.endswith(".py")]
        total = len(files)
        self.shell("mkdir -p " + PHONE_TMP, serial=serial)
        for i, f in enumerate(files, 1):
            rc, out, err = self.run(["push", os.path.join(src, f), PHONE_TMP + "/" + f],
                                    timeout=120, serial=serial)
            if progress:
                progress(i, total, f)
            if rc != 0:
                raise RuntimeError("推送 %s 失败：%s" % (f, err.strip()[:200]))
        return files'''

new = '''    def push_files(self, src, serial, progress=None):
        """推 .py 和 assets/（开屏图、头像都在这，缺了界面就是空框）。"""
        files = [f for f in os.listdir(src) if f.endswith(".py")]
        total = len(files)
        self.shell("mkdir -p " + PHONE_TMP, serial=serial)
        for i, f in enumerate(files, 1):
            rc, out, err = self.run(["push", os.path.join(src, f), PHONE_TMP + "/" + f],
                                    timeout=120, serial=serial)
            if progress:
                progress(i, total, f)
            if rc != 0:
                raise RuntimeError("推送 %s 失败：%s" % (f, err.strip()[:200]))

        # assets 目录（开屏图 / 头像）
        adir = os.path.join(src, "assets")
        if os.path.isdir(adir):
            self.shell("mkdir -p " + PHONE_TMP + "/assets", serial=serial)
            for f in os.listdir(adir):
                p = os.path.join(adir, f)
                if not os.path.isfile(p):
                    continue
                self.run(["push", p, PHONE_TMP + "/assets/" + f], timeout=120, serial=serial)
            if progress:
                progress(total, total, "assets/")
        return files'''

if old in s:
    s = s.replace(old, new, 1)
    print("push_files 已支持 assets")

# go.sh 里也要拷 assets
old2 = '"mkdir -p $HOME/aibot && cp -f *.py $HOME/aibot/",'
new2 = ('"mkdir -p $HOME/aibot/assets && cp -f *.py $HOME/aibot/",\n'
        '            "cp -f assets/* $HOME/aibot/assets/ 2>/dev/null",')
if old2 in s:
    s = s.replace(old2, new2, 1)
    print("go.sh 已补 assets 拷贝")

io.open(P, "w", encoding="utf-8").write(s)
