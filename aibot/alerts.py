"""邮件告警模块：QQ/NapCat 掉线或恢复时，把通知转发到邮箱。

配置写在 aibot/config.json 里（控制台可改，也可以直接改文件）：

  "alert_email": {
    "enabled": true,
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "smtp_ssl": true,
    "user": "xxx@qq.com",
    "pass": "授权码",          ← QQ 邮箱要用"授权码"，不是登录密码
    "to": ["you@example.com"],
    "min_interval": 1800       ← 同类告警最短间隔（秒），防轰炸
  }

设计要点：
  · 失败不影响主流程（邮件发不出去只记日志）
  · 同类告警按 min_interval 去重（掉线只发一次，恢复再发一次）
  · 只在状态"翻转"时发，不重复轰炸
"""
import io
import json
import os
import smtplib
import ssl
import sys
import time
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

AIBOT_DIR = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(AIBOT_DIR, "config.json")
STATE_PATH = os.path.join(AIBOT_DIR, "alert_mail_state.json")

DEFAULTS = {
    "enabled": False,
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "smtp_ssl": True,
    "user": "",
    "pass": "",
    "to": [],
    "min_interval": 900,
    "subject_prefix": "Arkstar",
}


def _log(msg):
    try:
        line = "[%s] [alert_mail] %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg)
        with io.open(os.path.join(AIBOT_DIR, "alert_mail.log"), "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass
    print(line.strip())


def load_cfg():
    """读告警配置；缺的字段自动复用 config.json 里已有的 smtp 配置。"""
    cfg = dict(DEFAULTS)
    explicit_enabled = False
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        part = data.get("alert_email") or {}
        if isinstance(part, dict):
            if "enabled" in part:
                explicit_enabled = True
            cfg.update({k: v for k, v in part.items() if k in DEFAULTS})

        # 复用旧字段（反馈功能的 smtp 配置）
        smtp = data.get("smtp") or {}
        if isinstance(smtp, dict):
            if not cfg.get("smtp_host"):
                cfg["smtp_host"] = smtp.get("host") or cfg["smtp_host"]
            if not cfg.get("smtp_port"):
                cfg["smtp_port"] = smtp.get("port") or cfg["smtp_port"]
            if not cfg.get("user"):
                cfg["user"] = smtp.get("user") or ""
            if not cfg.get("pass"):
                cfg["pass"] = smtp.get("pass") or ""
            if not cfg.get("to"):
                t = smtp.get("to") or ""
                cfg["to"] = [x.strip() for x in str(t).replace(";", ",").split(",") if x.strip()]
        if not cfg.get("to"):
            fb = str(data.get("feedback_email") or "").strip()
            if fb:
                cfg["to"] = [fb]
        # 没显式开关时：有完整凭据就默认开
        if not explicit_enabled:
            cfg["enabled"] = bool(cfg.get("user") and cfg.get("pass") and cfg.get("to"))
    except Exception as e:
        _log("读配置失败: %s" % e)
    if isinstance(cfg.get("to"), str):
        cfg["to"] = [x.strip() for x in cfg["to"].split(",") if x.strip()]
    return cfg


def _load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_state(st):
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    except Exception as e:
        _log("写状态失败: %s" % e)


def send(subject, body, key="", force=False):
    """发一封告警邮件。

    key: 同类告警的标识（如 "offline" / "recovered"），用于按 min_interval 去重
    force: 忽略去重（测试用）
    返回 (ok, 说明)
    """
    cfg = load_cfg()
    if not cfg.get("enabled"):
        return (False, "邮件告警未开启")
    host = (cfg.get("smtp_host") or "").strip()
    user = (cfg.get("user") or "").strip()
    pwd = (cfg.get("pass") or "").strip()
    to = cfg.get("to") or []
    if not host or not user or not pwd or not to:
        return (False, "邮件配置不完整（host/user/pass/to）")

    st = _load_state()
    now = int(time.time())
    if key and not force:
        last = int((st.get("sent") or {}).get(key) or 0)
        if now - last < int(cfg.get("min_interval") or 1800):
            return (False, "同类告警 %ds 内已发过，跳过" % (now - last))

    prefix = cfg.get("subject_prefix") or "Arkstar"
    full_subject = "[%s] %s" % (prefix, subject)
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(full_subject, "utf-8")
    msg["From"] = formataddr((str(Header("Arkstar", "utf-8")), user))
    msg["To"] = ", ".join(to)

    port = int(cfg.get("smtp_port") or 465)
    try:
        if cfg.get("smtp_ssl", True):
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, timeout=25, context=ctx) as s:
                s.login(user, pwd)
                s.sendmail(user, to, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=25) as s:
                s.ehlo()
                try:
                    s.starttls(context=ssl.create_default_context())
                    s.ehlo()
                except Exception:
                    pass
                s.login(user, pwd)
                s.sendmail(user, to, msg.as_string())
        st.setdefault("sent", {})[key or "manual"] = now
        st["last_ok"] = now
        _save_state(st)
        _log("已发送: %s -> %s" % (full_subject, ",".join(to)))
        return (True, "已发送")
    except Exception as e:
        st["last_error"] = str(e)[:200]
        st["last_error_ts"] = now
        _save_state(st)
        _log("发送失败: %s" % e)
        return (False, "发送失败: %s" % e)


def notify_offline(reason="", extra=""):
    body = (
        "Arkstar 检测到 QQ 掉线。\n\n"
        "时间：%s\n"
        "原因：%s\n"
        "%s\n"
        "处理建议：\n"
        "  1) 打开控制台 App 看「状态」页\n"
        "  2) 需要重新扫码时，点右上角「扫码」\n"
        "  3) 如果长时间不恢复，检查协议端容器是否在跑\n"
    ) % (time.strftime("%Y-%m-%d %H:%M:%S"), reason or "未知",
         ("附注：%s" % extra) if extra else "")
    return send("QQ 掉线了", body, key="offline")


def notify_recovered(minutes=0):
    body = (
        "Arkstar 的 QQ 已恢复在线。\n\n"
        "时间：%s\n"
        "掉线时长：约 %d 分钟\n"
    ) % (time.strftime("%Y-%m-%d %H:%M:%S"), int(minutes))
    return send("QQ 已恢复", body, key="recovered")


if __name__ == "__main__":
    # 手动测试：python3 alerts.py
    ok, msg = send("测试邮件", "这是一封来自 Arkstar 的测试邮件。\n时间：%s"
                   % time.strftime("%Y-%m-%d %H:%M:%S"), key="manual", force=True)
    print("结果:", ok, msg)
