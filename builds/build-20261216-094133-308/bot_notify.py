# -*- coding: utf-8 -*-
"""إشعار دائم في شريط أندرويد + wake-lock — عشان النظام ما يقتلش البوت.

بيستخدم أدوات Termux API (termux-notification / termux-wake-lock). لو مش
مثبتة، البوت بيكمل عادي من غير إشعار (وبيسجّل سطر واحد في اللوج).
"""
import shutil
import subprocess
import threading
import time

NOTIFY_ID = "qureo_bot_status"
TITLE = "بوت أداة الحل شغال"

_lock = threading.Lock()
_state = {"available": None, "last": 0.0, "warned": False}


def _run(cmd, timeout=6):
    try:
        subprocess.run(cmd, timeout=timeout, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
        return True
    except Exception:
        return False


def has_notification():
    """هل termux-notification متاح؟"""
    if _state["available"] is None:
        _state["available"] = bool(shutil.which("termux-notification"))
    return bool(_state["available"])


def acquire_wakelock(log=None):
    """wake-lock يمنع النوم العميق طول ما البوت شغال."""
    if shutil.which("termux-wake-lock"):
        ok = _run(["termux-wake-lock"])
        if log and not ok:
            log("⚠️ termux-wake-lock اتنادى بس فشل — تأكد من Termux:API")
        return ok
    if log:
        log("ℹ️ termux-wake-lock مش متاح (pkg install termux-api + تطبيق Termux:API)")
    return False


def release_wakelock():
    if shutil.which("termux-wake-unlock"):
        _run(["termux-wake-unlock"])


def update(content, log=None, min_interval=20.0):
    """تحديث الإشعار الدائم (بحد أدنى بين التحديثات عشان ما نزحمش النظام)."""
    if not has_notification():
        if log and not _state["warned"]:
            _state["warned"] = True
            log("ℹ️ termux-notification مش متاح — الإشعار الدائم مش هيظهر "
                "(pkg install termux-api + تطبيق Termux:API).")
        return False
    now = time.time()
    with _lock:
        if now - _state["last"] < min_interval:
            return False
        _state["last"] = now
    return _run([
        "termux-notification",
        "--id", NOTIFY_ID,
        "--ongoing",                       # إشعار دائم مش بيتشال بالسحب
        "--priority", "low",
        "--title", TITLE,
        "--content", str(content)[:300],
        "--button1", "إيقاف الكل",
        "--button1-action", "pkill -f 'python.*bot.py'",
    ])


def clear():
    """مسح الإشعار عند الإيقاف."""
    if has_notification():
        _run(["termux-notification-remove", NOTIFY_ID])


def status_text(manager, max_len=120):
    """نص مختصر: شغال/مستني + نسبة المادة الحالية."""
    try:
        snap = manager.snapshot()
    except Exception:
        return "البوت شغال"
    running = snap.get("running") or []
    queued = snap.get("queued") or []
    parts = ["شغال: %d/%d" % (snap.get("active", 0), snap.get("max", 3))]
    if running:
        j = running[0]
        try:
            st = j.stats()
            parts.append("%s %d%%" % (st["subject"][:22], st["pct"]))
        except Exception:
            pass
    if queued:
        parts.append("مستني: %d" % len(queued))
    if not running and not queued:
        parts.append("مفيش شغل دلوقتي")
    return " · ".join(parts)[:max_len]
