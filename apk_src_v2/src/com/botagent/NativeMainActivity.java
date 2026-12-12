package com.botagent;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;

/**
 * 原生界面 v1.2：M2 对话页 + M3 控制页首版。
 * 无 AndroidX/AAR：消息与控制行用 ListView / LinearLayout 实现。
 */
public class NativeMainActivity extends Activity {

    static final int BG = 0xFF0F1419;
    static final int PANEL = 0xFF161D24;
    static final int PRIMARY = 0xFF2AD4A6;
    static final int TEXT = 0xFFE6EDF3;
    static final int MUTED = 0xFF8B98A5;
    static final int RED = 0xFFFF6B6B;

    private final String[] names = {"对话", "控制", "市场", "设置"};
    private FrameLayout content;
    private LinearLayout bottom;
    private TextView[] tabs = new TextView[4];
    private int current = 0;

    private NativeApi api;
    private final ArrayList<NativeMsg> messages = new ArrayList<NativeMsg>();
    ListView msgList;
    private NativeMsgAdapter msgAdapter;
    private EditText chatInput;
    Button sendBtn;

    private LinearLayout controlBox;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        api = new NativeApi(this);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);

        TextView title = new TextView(this);
        title.setText("Arkstar 原生界面（测试）");
        title.setTextColor(TEXT);
        title.setTextSize(18);
        title.setPadding(dp(16), dp(12), dp(16), dp(8));
        root.addView(title);

        content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        bottom = new LinearLayout(this);
        bottom.setOrientation(LinearLayout.HORIZONTAL);
        bottom.setBackgroundColor(PANEL);
        for (int i = 0; i < tabs.length; i++) {
            TextView tv = new TextView(this);
            tv.setText(names[i]);
            tv.setTextSize(15);
            tv.setGravity(Gravity.CENTER);
            tv.setPadding(0, dp(14), 0, dp(14));
            tv.setOnClickListener(new TabClick(this, i));
            bottom.addView(tv, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            tabs[i] = tv;
        }
        root.addView(bottom);
        setContentView(root);
        messages.add(new NativeMsg("原生对话页：输入消息后发送，走宿主 /api/stream。", false));
        showTab(0);
    }

    void showTab(int idx) {
        current = idx;
        for (int i = 0; i < tabs.length; i++) {
            tabs[i].setTextColor(i == idx ? PRIMARY : MUTED);
        }
        content.removeAllViews();
        if (idx == 0) {
            content.addView(buildChatPage());
        } else if (idx == 1) {
            content.addView(buildControlPage());
            loadControl();
        } else if (idx == 2) {
            content.addView(placeholderPage("市场", "M5：先内嵌现有 WebView 市场页。"));
        } else {
            content.addView(buildSettingsPage());
        }
    }

    private LinearLayout buildChatPage() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setBackgroundColor(BG);

        msgAdapter = new NativeMsgAdapter(this, messages);
        msgList = new ListView(this);
        msgList.setDivider(null);
        msgList.setBackgroundColor(BG);
        msgList.setAdapter(msgAdapter);
        page.addView(msgList, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setPadding(dp(8), dp(6), dp(8), dp(8));
        bar.setBackgroundColor(PANEL);
        chatInput = new EditText(this);
        chatInput.setHint("发指令…");
        chatInput.setTextColor(TEXT);
        chatInput.setHintTextColor(MUTED);
        chatInput.setTextSize(15);
        chatInput.setBackgroundColor(PANEL);
        bar.addView(chatInput, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        sendBtn = new Button(this);
        sendBtn.setText("发送");
        sendBtn.setTextColor(BG);
        sendBtn.setBackgroundColor(PRIMARY);
        sendBtn.setOnClickListener(new SendClick(this));
        bar.addView(sendBtn);
        page.addView(bar);
        scrollChatToBottom();
        return page;
    }

    private LinearLayout buildControlPage() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(BG);
        controlBox = new LinearLayout(this);
        controlBox.setOrientation(LinearLayout.VERTICAL);
        controlBox.setPadding(dp(12), dp(10), dp(12), dp(16));
        sv.addView(controlBox);
        page.addView(sv, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        return page;
    }

    private LinearLayout buildSettingsPage() {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(16), dp(16), dp(16), dp(16));
        TextView h = new TextView(this);
        h.setText("设置");
        h.setTextColor(TEXT);
        h.setTextSize(20);
        page.addView(h);
        TextView hint = new TextView(this);
        hint.setText("M4：模型/Token/界面模式持久化。当前仅验证原生入口。");
        hint.setTextColor(MUTED);
        hint.setTextSize(14);
        hint.setPadding(0, dp(8), 0, dp(12));
        page.addView(hint);
        Button back = new Button(this);
        back.setText("返回经典界面");
        back.setTextColor(PRIMARY);
        back.setOnClickListener(new BackClick(this));
        page.addView(back);
        return page;
    }

    private LinearLayout placeholderPage(String title, String hint) {
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(16), dp(16), dp(16), dp(16));
        TextView h = new TextView(this);
        h.setText(title + " · 页面占位");
        h.setTextColor(TEXT);
        h.setTextSize(20);
        page.addView(h);
        TextView t = new TextView(this);
        t.setText(hint);
        t.setTextColor(MUTED);
        t.setTextSize(14);
        t.setPadding(0, dp(10), 0, 0);
        page.addView(t);
        return page;
    }

    // ---------------- chat ----------------

    private boolean chatAtBottom() {
        if (msgList == null || msgAdapter == null) {
            return true;
        }
        return msgList.getLastVisiblePosition() >= msgAdapter.getCount() - 1;
    }

    void addChatMessage(String text, boolean mine, boolean error) {
        boolean bottom = chatAtBottom();
        messages.add(new NativeMsg(text, mine, error));
        while (messages.size() > 300) {
            messages.remove(0);
        }
        if (msgAdapter != null) {
            msgAdapter.notifyDataSetChanged();
        }
        if (bottom) {
            scrollChatToBottom();
        }
    }

    private void scrollChatToBottom() {
        if (msgList == null) {
            return;
        }
        msgList.post(new ChatScroll(this));
    }

    void sendChat() {
        final String text = chatInput == null ? "" : chatInput.getText().toString().trim();
        if (text.length() == 0 || sendBtn == null || !sendBtn.isEnabled()) {
            return;
        }
        chatInput.setText("");
        sendBtn.setEnabled(false);
        addChatMessage(text, true, false);
        new Thread(new ChatSendTask(this, text), "native-chat").start();
    }

    void copyText(String text) {
        try {
            ClipboardManager cm = (ClipboardManager)
                    getSystemService(Context.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(ClipData.newPlainText("arkstar", text));
            Toast.makeText(this, "已复制", Toast.LENGTH_SHORT).show();
        } catch (Throwable ignored) {
        }
    }

    // ---------------- control ----------------

    void loadControl() {
        new Thread(new ControlLoadTask(this), "native-control").start();
    }

    void renderControl(JSONObject q, JSONObject model, JSONArray fw, String mode, String error) {
        if (controlBox == null) {
            return;
        }
        controlBox.removeAllViews();
        if (error != null && error.length() > 0) {
            controlBox.addView(errorCard(error));
        }

        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        TextView h = new TextView(this);
        h.setText("控制");
        h.setTextColor(TEXT);
        h.setTextSize(20);
        head.addView(h, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        Button refresh = new Button(this);
        refresh.setText("刷新");
        refresh.setTextColor(PRIMARY);
        refresh.setOnClickListener(new RefreshClick(this));
        head.addView(refresh);
        controlBox.addView(head);

        LinearLayout status = card("状态");
        boolean botOk = q != null && q.optBoolean("bot", false);
        boolean online = q != null && q.optBoolean("online", false);
        boolean proot = q != null && q.optBoolean("proot", false);
        addRow(status, "服务", botOk ? "正常" : "异常", botOk ? PRIMARY : RED);
        addRow(status, "QQ", online ? "在线" : "未登录", online ? PRIMARY : RED);
        addRow(status, "协议端", proot ? "已连接" : "未连接", proot ? PRIMARY : RED);
        addRow(status, "端口", ports(q), MUTED);
        addRow(status, "账号", q.optString("uin", "—"), MUTED);
        addRow(status, "APK 版本", versionName(), MUTED);
        controlBox.addView(status);

        LinearLayout takeover = card("接管");
        TextView cur = new TextView(this);
        cur.setText("当前模式：" + ("framework".equals(mode) ? "框架接管" : "内置机器人"));
        cur.setTextColor(TEXT);
        cur.setTextSize(14);
        takeover.addView(cur);
        LinearLayout modeRow = new LinearLayout(this);
        modeRow.setOrientation(LinearLayout.HORIZONTAL);
        Button builtin = new Button(this);
        builtin.setText("内置机器人");
        builtin.setOnClickListener(new ModeClick(this, "builtin"));
        modeRow.addView(builtin);
        Button frame = new Button(this);
        frame.setText("框架接管");
        frame.setOnClickListener(new ModeClick(this, "framework"));
        modeRow.addView(frame);
        takeover.addView(modeRow);
        String runNames = runningNames(fw);
        TextView running = new TextView(this);
        running.setText(runNames.length() == 0 ? "当前没有框架在运行" : "运行中：" + runNames);
        running.setTextColor(runNames.length() == 0 ? MUTED : PRIMARY);
        running.setTextSize(14);
        takeover.addView(running);
        controlBox.addView(takeover);

        LinearLayout fwCard = card("框架");
        if (fw == null || fw.length() == 0) {
            addRow(fwCard, "已安装", "无（去经典界面导入）", MUTED);
        } else {
            for (int i = 0; i < fw.length(); i++) {
                JSONObject f = fw.optJSONObject(i);
                if (f == null) {
                    continue;
                }
                String id = f.optString("id", "");
                String name = f.optString("name", id);
                String ver = f.optString("version", "");
                boolean runningFw = "running".equals(f.optString("status", ""));
                TextView row = new TextView(this);
                row.setText(name + (ver.length() > 0 ? "  v" + ver : "")
                        + "  ·  " + (runningFw ? "运行中" : "已停止"));
                row.setTextColor(TEXT);
                row.setTextSize(14);
                row.setPadding(0, dp(8), 0, 0);
                fwCard.addView(row);
                LinearLayout btns = new LinearLayout(this);
                btns.setOrientation(LinearLayout.HORIZONTAL);
                Button act = new Button(this);
                act.setText(runningFw ? "停止" : "启动");
                act.setOnClickListener(new FrameworkClick(this, id, !runningFw));
                btns.addView(act);
                fwCard.addView(btns);
            }
        }
        controlBox.addView(fwCard);

        LinearLayout modelCard = card("模型");
        boolean configured = model != null && model.optBoolean("configured", false);
        addRow(modelCard, "模型",
                configured ? model.optString("model", "—") : "未配置", configured ? TEXT : RED);
        Button cfg = new Button(this);
        cfg.setText("去经典界面配置");
        cfg.setOnClickListener(new BackClick(this));
        modelCard.addView(cfg);
        controlBox.addView(modelCard);
    }

    private LinearLayout card(String title) {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setPadding(dp(12), dp(10), dp(12), dp(10));
        c.setBackgroundColor(PANEL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(8);
        c.setLayoutParams(lp);
        TextView h = new TextView(this);
        h.setText(title);
        h.setTextColor(PRIMARY);
        h.setTextSize(16);
        c.addView(h);
        return c;
    }

    private void addRow(LinearLayout parent, String label, String value, int color) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setPadding(0, dp(4), 0, 0);
        TextView k = new TextView(this);
        k.setText(label);
        k.setTextColor(MUTED);
        k.setTextSize(14);
        row.addView(k, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView v = new TextView(this);
        v.setText(value);
        v.setTextColor(color);
        v.setTextSize(14);
        row.addView(v);
        parent.addView(row);
    }

    private LinearLayout errorCard(String error) {
        LinearLayout c = card("错误");
        TextView t = new TextView(this);
        t.setText(error);
        t.setTextColor(RED);
        t.setTextSize(13);
        c.addView(t);
        return c;
    }

    private String boolVal(JSONObject q, String key) {
        return q != null && q.optBoolean(key, false) ? "正常" : "异常";
    }

    private String ports(JSONObject q) {
        if (q == null) {
            return "—";
        }
        JSONArray arr = q.optJSONArray("ports");
        if (arr == null || arr.length() == 0) {
            return "—";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < arr.length(); i++) {
            if (i > 0) {
                sb.append(" / ");
            }
            sb.append(arr.opt(i));
        }
        return sb.toString();
    }

    private String runningNames(JSONArray fw) {
        if (fw == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < fw.length(); i++) {
            JSONObject f = fw.optJSONObject(i);
            if (f != null && "running".equals(f.optString("status", ""))) {
                if (sb.length() > 0) {
                    sb.append(" / ");
                }
                sb.append(f.optString("name", f.optString("id", "")));
            }
        }
        return sb.toString();
    }

    private String versionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Throwable t) {
            return "—";
        }
    }

    NativeApi api() {
        return api;
    }

    void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }
}

/** tab 点击。 */
class TabClick implements View.OnClickListener {

    private final NativeMainActivity act;
    private final int idx;

    TabClick(NativeMainActivity a, int i) {
        this.act = a;
        this.idx = i;
    }

    @Override
    public void onClick(View v) {
        act.showTab(idx);
    }
}

/** 返回经典 WebView 界面。 */
class BackClick implements View.OnClickListener {

    private final NativeMainActivity act;

    BackClick(NativeMainActivity a) {
        this.act = a;
    }

    @Override
    public void onClick(View v) {
        act.finish();
    }
}

/** 一条原生消息。 */
class NativeMsg {
    final String text;
    final boolean mine;
    final boolean error;

    NativeMsg(String text, boolean mine) {
        this(text, mine, false);
    }

    NativeMsg(String text, boolean mine, boolean error) {
        this.text = text == null ? "" : text;
        this.mine = mine;
        this.error = error;
    }
}

/** 消息气泡 ListView 适配器；长按复制、自动换行。 */
class NativeMsgAdapter extends BaseAdapter {

    private final NativeMainActivity act;
    private final ArrayList<NativeMsg> data;

    NativeMsgAdapter(NativeMainActivity a, ArrayList<NativeMsg> d) {
        this.act = a;
        this.data = d;
    }

    @Override
    public int getCount() {
        return data.size();
    }

    @Override
    public Object getItem(int position) {
        return data.get(position);
    }

    @Override
    public long getItemId(int position) {
        return position;
    }

    @Override
    public View getView(int position, View convertView, ViewGroup parent) {
        TextView tv;
        if (convertView instanceof TextView) {
            tv = (TextView) convertView;
        } else {
            tv = new TextView(act);
            tv.setTextSize(15);
            tv.setTextColor(NativeMainActivity.TEXT);
            tv.setPadding(36, 22, 36, 22);
            tv.setLineSpacing(4f, 1f);
        }
        NativeMsg m = data.get(position);
        tv.setText(m.text);
        tv.setGravity(m.mine ? Gravity.RIGHT : Gravity.LEFT);
        tv.setTextColor(m.error ? NativeMainActivity.RED : NativeMainActivity.TEXT);
        GradientDrawable bg = new GradientDrawable();
        bg.setCornerRadius(28f);
        bg.setColor(m.error ? 0xFF3A1D22
                : (m.mine ? 0xFF17443A : NativeMainActivity.PANEL));
        tv.setBackground(bg);
        tv.setOnLongClickListener(new CopyClick(act, m.text));
        return tv;
    }
}

/** 发送按钮。 */
class SendClick implements View.OnClickListener {

    private final NativeMainActivity act;

    SendClick(NativeMainActivity a) {
        this.act = a;
    }

    @Override
    public void onClick(View v) {
        act.sendChat();
    }
}

/** 聊天滚到底。 */
class ChatScroll implements Runnable {

    private final NativeMainActivity act;

    ChatScroll(NativeMainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        ListView list = act.msgList;
        if (list != null && list.getAdapter() != null) {
            list.setSelection(list.getAdapter().getCount() - 1);
        }
    }
}

/** 长按复制。 */
class CopyClick implements View.OnLongClickListener {

    private final NativeMainActivity act;
    private final String text;

    CopyClick(NativeMainActivity a, String t) {
        this.act = a;
        this.text = t;
    }

    @Override
    public boolean onLongClick(View v) {
        act.copyText(text);
        return true;
    }
}

/** 后台发消息：POST /api/stream（SSE，读完整响应后一次性追加）。 */
class ChatSendTask implements Runnable {

    private final NativeMainActivity act;
    private final String text;

    ChatSendTask(NativeMainActivity a, String t) {
        this.act = a;
        this.text = t;
    }

    @Override
    public void run() {
        String reply = "";
        String error = "";
        try {
            String raw = act.api().postText("/api/stream", text);
            reply = parseSse(raw);
            if (reply.length() == 0) {
                reply = "（无回复）";
            }
        } catch (Throwable t) {
            error = "发送失败：" + t;
        }
        final String r = reply;
        final String e = error;
        act.runOnUiThread(new ChatDone(act, r, e));
    }

    private String parseSse(String raw) {
        if (raw == null) {
            return "";
        }
        StringBuilder out = new StringBuilder();
        String[] blocks = raw.split("\n\n");
        for (String block : blocks) {
            String ev = "message";
            StringBuilder data = new StringBuilder();
            String[] lines = block.split("\n");
            for (String line : lines) {
                if (line.startsWith("event:")) {
                    ev = line.substring(6).trim();
                } else if (line.startsWith("data:")) {
                    data.append(line.substring(5).trim());
                }
            }
            if (data.length() == 0) {
                continue;
            }
            try {
                JSONObject o = new JSONObject(data.toString());
                if ("text".equals(ev)) {
                    out.append(o.optString("t", ""));
                }
            } catch (Throwable ignored) {
            }
        }
        return out.toString().trim();
    }
}

/** 聊天结果回主线程。 */
class ChatDone implements Runnable {

    private final NativeMainActivity act;
    private final String reply;
    private final String error;

    ChatDone(NativeMainActivity a, String r, String e) {
        this.act = a;
        this.reply = r;
        this.error = e;
    }

    @Override
    public void run() {
        if (act.sendBtn != null) {
            act.sendBtn.setEnabled(true);
        }
        if (error.length() > 0) {
            act.addChatMessage(error, false, true);
        } else {
            act.addChatMessage(reply, false, false);
        }
    }
}

/** 控制页后台加载 /api/qq、/api/model、/api/settings、Frameworks.list。 */
class ControlLoadTask implements Runnable {

    private final NativeMainActivity act;

    ControlLoadTask(NativeMainActivity a) {
        this.act = a;
    }

    @Override
    public void run() {
        JSONObject q = null;
        JSONObject model = null;
        JSONArray fw = null;
        String mode = "builtin";
        String error = "";
        try {
            q = new JSONObject(act.api().get("/api/qq"));
            model = new JSONObject(act.api().get("/api/model"));
            JSONObject settings = new JSONObject(act.api().get("/api/settings"));
            mode = settings.optString("bot_mode", "builtin");
        } catch (Throwable t) {
            error = "状态读取失败：" + t;
        }
        try {
            fw = Frameworks.list(act);
        } catch (Throwable t) {
            error = error.length() == 0 ? "框架列表读取失败：" + t : error + "；框架列表读取失败";
        }
        act.runOnUiThread(new ControlRender(act, q, model, fw, mode, error));
    }
}

/** 控制页渲染回主线程。 */
class ControlRender implements Runnable {

    private final NativeMainActivity act;
    private final JSONObject q;
    private final JSONObject model;
    private final JSONArray fw;
    private final String mode;
    private final String error;

    ControlRender(NativeMainActivity a, JSONObject q, JSONObject m, JSONArray f,
                  String mode, String e) {
        this.act = a;
        this.q = q;
        this.model = m;
        this.fw = f;
        this.mode = mode;
        this.error = e;
    }

    @Override
    public void run() {
        act.renderControl(q, model, fw, mode, error);
    }
}

/** 控制页刷新。 */
class RefreshClick implements View.OnClickListener {

    private final NativeMainActivity act;

    RefreshClick(NativeMainActivity a) {
        this.act = a;
    }

    @Override
    public void onClick(View v) {
        act.loadControl();
    }
}

/** 启动/停止框架。 */
class FrameworkClick implements View.OnClickListener {

    private final NativeMainActivity act;
    private final String id;
    private final boolean start;

    FrameworkClick(NativeMainActivity a, String id, boolean start) {
        this.act = a;
        this.id = id;
        this.start = start;
    }

    @Override
    public void onClick(View v) {
        new Thread(new FrameworkActionTask(act, id, start), "native-fw").start();
    }
}

/** 框架启停后台任务。 */
class FrameworkActionTask implements Runnable {

    private final NativeMainActivity act;
    private final String id;
    private final boolean start;

    FrameworkActionTask(NativeMainActivity a, String id, boolean start) {
        this.act = a;
        this.id = id;
        this.start = start;
    }

    @Override
    public void run() {
        String msg;
        try {
            Container c = new Container(act);
            msg = start ? Frameworks.start(act, id, c) : Frameworks.stop(act, id, c);
        } catch (Throwable t) {
            msg = (start ? "启动失败：" : "停止失败：") + t;
        }
        final String m = msg == null ? "" : msg;
        act.runOnUiThread(new FrameworkDone(act, m, start));
    }
}

/** 框架操作结果回主线程并刷新。 */
class FrameworkDone implements Runnable {

    private final NativeMainActivity act;
    private final String msg;
    private final boolean start;

    FrameworkDone(NativeMainActivity a, String m, boolean start) {
        this.act = a;
        this.msg = m;
        this.start = start;
    }

    @Override
    public void run() {
        act.toast(msg.length() > 0 ? msg : (start ? "已启动" : "已停止"));
        act.loadControl();
    }
}

/** 切换内置/框架接管。 */
class ModeClick implements View.OnClickListener {

    private final NativeMainActivity act;
    private final String mode;

    ModeClick(NativeMainActivity a, String m) {
        this.act = a;
        this.mode = m;
    }

    @Override
    public void onClick(View v) {
        new Thread(new ModeTask(act, mode), "native-mode").start();
    }
}

/** 切换模式后台任务。 */
class ModeTask implements Runnable {

    private final NativeMainActivity act;
    private final String mode;

    ModeTask(NativeMainActivity a, String m) {
        this.act = a;
        this.mode = m;
    }

    @Override
    public void run() {
        String err = "";
        boolean changed = false;
        try {
            String resp = act.api().post("/api/settings", "{\"bot_mode\":\"" + mode + "\"}");
            try {
                JSONObject o = new JSONObject(resp == null ? "" : resp);
                changed = o.optBoolean("bot_mode_changed", false);
            } catch (Throwable ignored) {
            }
        } catch (Throwable t) {
            err = "切换失败：" + t;
        }
        final String e = err;
        final boolean ch = changed;
        act.runOnUiThread(new ModeDone(act, mode, e, ch));
    }
}

/** 模式切换结果。 */
class ModeDone implements Runnable {

    private final NativeMainActivity act;
    private final String mode;
    private final String error;
    private final boolean changed;

    ModeDone(NativeMainActivity a, String m, String e, boolean changed) {
        this.act = a;
        this.mode = m;
        this.error = e;
        this.changed = changed;
    }

    @Override
    public void run() {
        if (error.length() > 0) {
            act.toast(error);
        } else if (changed) {
            act.toast("已切换到" + ("framework".equals(mode) ? "框架接管" : "内置机器人")
                    + "，正在重启框架…");
        } else {
            act.toast("当前已是"
                    + ("framework".equals(mode) ? "框架接管" : "内置机器人"));
        }
        act.loadControl();
    }
}
