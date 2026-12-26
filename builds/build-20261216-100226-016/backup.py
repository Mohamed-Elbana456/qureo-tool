# -*- coding: utf-8 -*-
"""نسخ احتياطي يومي لبنك الإجابات والحالة — آخر 7 نسخ، واسترجاع بأمر واحد.

الاستخدام:
    python3 backup.py            نسخة احتياطية دلوقتي
    python3 backup.py start      نسخة "بداية تشغيل" (بتتنادى من start_bot.sh)
    python3 backup.py list       النسخ الموجودة
    python3 backup.py restore    رجوع لأحدث نسخة (أو رقم من القائمة)
    bash restore_backup.sh       نفس الأمر ده باختصار

كل نسخة مجلد كامل فيه ملفات البيانات المهمة، والاسترجاع بيعمل نسخة أمان من
الوضع الحالي الأول، فمفيش حاجة بتضيع.
"""
import os
import shutil
import time

import bot_store
import datastore

KEEP = 7               # آخر 7 نسخ من كل نوع
KEEP_SAFETY = 3        # نسخ "قبل الاسترجاع" بتتحفظ 3 بس
PREFIX = "backup-"
MARKER = "manifest.json"
START_TAG = "start"    # نسخة مع كل تشغيل للبوت
DAILY_TAG = "daily"    # نسخة يومية


def backup_dir():
    return os.path.join(bot_store.DATA_ROOT, "backups")


def _state_path():
    return os.path.join(backup_dir(), "last.json")


def data_files():
    """كل ملفات البيانات المهمة: الحالة، الإعدادات، والقائمة، وبنوك كل مستخدم."""
    out = []
    for path in (bot_store.STATE_FILE, bot_store.SETTINGS_FILE,
                 bot_store.ALLOW_FILE, bot_store.ADMIN_FILE,
                 os.path.join(bot_store.DATA_ROOT, "problems.json")):
        if os.path.exists(path):
            out.append(path)
    users_root = os.path.join(bot_store.DATA_ROOT, "users")
    if os.path.isdir(users_root):
        for uid in sorted(os.listdir(users_root)):
            folder = os.path.join(users_root, uid)
            if not os.path.isdir(folder):
                continue
            for name in sorted(os.listdir(folder)):
                if not name.endswith(".json") or name.startswith("."):
                    continue
                out.append(os.path.join(folder, name))
    return out


def make(tag="", log=None):
    """نسخة احتياطية جديدة. بترجع مسارها (أو None لو مفيش ملفات)."""
    files = data_files()
    os.makedirs(backup_dir(), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = ("-" + tag) if tag else ""
    name = ""
    base_ms = int((time.time() % 1) * 1000)
    for bump in range(0, 1000):
        candidate = PREFIX + stamp + "-%03d" % ((base_ms + bump) % 1000) + suffix
        if not os.path.exists(os.path.join(backup_dir(), candidate)):
            name = candidate
            break
    if not name:
        name = PREFIX + stamp + "-%03d" % base_ms + suffix
    folder = os.path.join(backup_dir(), name)
    os.makedirs(folder, exist_ok=True)
    saved = []
    for path in files:
        rel = os.path.relpath(path, bot_store.DATA_ROOT).replace(os.sep, "__")
        target = os.path.join(folder, rel)
        try:
            datastore.write_json(target, datastore.read_json(path, {}))
            saved.append(rel)
        except Exception as e:
            if log:
                log("⚠️ نسخة %s فشلت: %s" % (os.path.basename(path), str(e)[:80]))
    datastore.write_json(os.path.join(folder, MARKER),
                         {"created": time.time(), "files": saved,
                          "data_root": bot_store.DATA_ROOT})
    _state = datastore.read_json(_state_path(), {})
    _state["last"] = name
    _state["ts"] = time.time()
    if tag == DAILY_TAG:
        _state["daily_ts"] = _state["ts"]
        _state["daily"] = name
    datastore.write_json(_state_path(), _state)
    prune(log=log)
    if log:
        log("💾 نسخة احتياطية: %s (%d ملف) — آخر %d نسخ محفوظة."
            % (name, len(saved), KEEP))
    return folder


def list_backups():
    root = backup_dir()
    out = []
    try:
        names = sorted(n for n in os.listdir(root)
                       if n.startswith(PREFIX) and
                       os.path.isdir(os.path.join(root, n)))
    except OSError:
        return out
    for name in names:
        folder = os.path.join(root, name)
        manifest = datastore.read_json(os.path.join(folder, MARKER), {})
        out.append({"name": name, "path": folder,
                    "created": manifest.get("created") or 0,
                    "files": len(manifest.get("files") or [])})
    out.reverse()          # الأحدث الأول
    return out


def latest():
    items = list_backups()
    return items[0] if items else None


def _tag_of(name):
    """نوع النسخة من اسمها: start / daily / safety."""
    tail = name[len(PREFIX):]
    if tail.endswith("-" + START_TAG):
        return START_TAG
    if tail.endswith("-" + DAILY_TAG):
        return DAILY_TAG
    return "safety"


def prune(keep=KEEP, log=None):
    """آخر keep نسخة لكل نوع (بداية/يومي)، ونسخ الأمان أقل — عشان ما تتكوّمش."""
    groups = {}
    for item in list_backups():
        groups.setdefault(_tag_of(item["name"]), []).append(item)
    removed = 0
    for tag, items in groups.items():
        limit = keep if tag in (START_TAG, DAILY_TAG) else KEEP_SAFETY
        for item in items[limit:]:
            shutil.rmtree(item["path"], ignore_errors=True)
            removed += 1
    if removed and log:
        log("🧹 اتمسحت %d نسخة قديمة (آخر %d من كل نوع)." % (removed, keep))
    return removed


def restore(name=None, log=None):
    """استرجاع نسخة: (نجح؟, رسالة). الأحدث لو مفيش اسم."""
    items = list_backups()
    if not items:
        return False, "مفيش أي نسخة احتياطية — مفيش حاجة نرجعلها."
    pick = None
    if name in (None, "", "latest"):
        pick = items[0]
    else:
        text = str(name).strip()
        if text.isdigit():
            idx = int(text)
            if 1 <= idx <= len(items):
                pick = items[idx - 1]
        if pick is None:
            for item in items:
                if item["name"] == text or item["name"].startswith(PREFIX + text):
                    pick = item
                    break
    if pick is None:
        return False, "مفيش نسخة بالاسم/الرقم ده. شوف: python3 backup.py list"

    # نسخة أمان من الوضع الحالي قبل أي استرجاع
    make(tag="before-restore", log=log)
    manifest = datastore.read_json(os.path.join(pick["path"], MARKER), {})
    files = manifest.get("files") or []
    restored = 0
    for rel in files:
        src = os.path.join(pick["path"], rel)
        target = os.path.join(bot_store.DATA_ROOT, rel.replace("__", os.sep))
        try:
            datastore.write_json(target, datastore.read_json(src, {}))
            restored += 1
        except Exception as e:
            if log:
                log("⚠️ استرجاع %s فشل: %s" % (rel, str(e)[:80]))
    msg = "♻️ رجعنا نسخة %s — %d ملف." % (pick["name"], restored)
    if log:
        log(msg)
    return True, msg


def maybe_daily(log=None):
    """نسخة يومية واحدة بالكتير — بتتنادى من البوت كل ساعة."""
    state = datastore.read_json(_state_path(), {})
    last = float(state.get("daily_ts") or 0)
    today = time.strftime("%Y-%m-%d")
    last_day = time.strftime("%Y-%m-%d", time.localtime(last)) if last else ""
    if last_day == today:
        return None
    return make(tag=DAILY_TAG, log=log)


def on_start(log=None):
    """نسخة مع كل تشغيل للبوت (غير اليومية)."""
    return make(tag=START_TAG, log=log)


def main(argv=None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    bot_store.ensure_dirs()
    cmd = argv[0] if argv else "make"
    if cmd in ("start", "on-start"):
        path = on_start(log=print)
        print(path or "مفيش ملفات تتعملها نسخة.")
        return 0
    if cmd in ("make", "backup"):
        path = make(log=print)
        print(path or "مفيش ملفات تتعملها نسخة.")
        return 0
    if cmd in ("list", "ls"):
        items = list_backups()
        if not items:
            print("مفيش نسخ احتياطية.")
            return 0
        print("النسخ الاحتياطية (الأحدث الأول):")
        for i, item in enumerate(items, 1):
            when = time.strftime("%Y-%m-%d %H:%M",
                                 time.localtime(item["created"] or 0))
            print("  %d) %s — %s — %d ملف" % (i, item["name"], when, item["files"]))
        return 0
    if cmd in ("restore", "رجوع"):
        ok, msg = restore(argv[1] if len(argv) > 1 else None, log=print)
        print(msg)
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
