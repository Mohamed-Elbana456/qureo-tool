# -*- coding: utf-8 -*-
"""سجل حركات المالك في لوحة التحكم: إيه اللي اتغير، مين عمله، وامتى.

كل زرار في اللوحة بيعدي من هنا، عشان أي تغيير في البوت يبقى ليه أثر:
الفاعل (معرّف المالك)، الحركة، الهدف، والحالة قبل وبعد.
"""
import os
import time

import bot_store
import datastore

MAX_ENTRIES = 500
FILE_NAME = "admin_audit.json"

# أسماء الحركات بالعربي — بتظهر في شاشة السجل
LABELS = {
    "workers": "عدد التشغيل المتزامن",
    "attempts": "عدد المحاولات",
    "pause": "إيقاف/تشغيل البوت",
    "ban": "حظر مستخدم",
    "unban": "فك حظر",
    "stop": "وقف عملية",
    "resume": "تشغيل عملية",
    "clearbank": "مسح بنك إجابات",
    "wipe": "مسح بيانات مستخدم",
    "clean": "تنظيف الملفات",
}


def path():
    return os.path.join(bot_store.DATA_ROOT, FILE_NAME)


def log(admin_id, action, target="", before=None, after=None, note=""):
    """تسجيل حركة واحدة. بيرجع الإدخال اللي اتكتب."""
    entry = {"ts": time.time(), "admin": int(admin_id or 0), "action": str(action or ""),
             "target": str(target or ""), "before": before, "after": after,
             "note": str(note or "")}

    def _mut(data):
        if not isinstance(data, dict):
            data = {}
        items = data.get("entries") if isinstance(data.get("entries"), list) else []
        items.append(entry)
        data["entries"] = items[-MAX_ENTRIES:]
        return data

    datastore.update_json(path(), _mut, {"entries": []})
    return entry


def entries(limit=20):
    """آخر الحركات، الأحدث الأول."""
    data = datastore.read_json(path(), {})
    items = data.get("entries") if isinstance(data, dict) else []
    items = [e for e in (items or []) if isinstance(e, dict)]
    return list(reversed(items))[:max(1, int(limit or 20))]


def entries_for(uid, limit=20):
    uid = str(uid)
    return [e for e in entries(MAX_ENTRIES) if str(e.get("target")) == uid][:max(1, int(limit or 20))]


def label(action):
    return LABELS.get(str(action or ""), str(action or ""))
