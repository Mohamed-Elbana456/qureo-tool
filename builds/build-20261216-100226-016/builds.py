# -*- coding: utf-8 -*-
"""نسخ البناء والرجوع لنسخة سابقة بأمر واحد.

    bash rollback.sh            رجوع للبناء اللي قبله
    bash rollback.sh 2          رجوع لبناءين لورا
    bash rollback.sh list       البنايات المحفوظة
    python3 builds.py snapshot  حفظ نسخة من البناء الحالي (بيتنادى من start_bot.sh)

البنايات بتتحفظ في مجلد البيانات (مش جوه مجلد التطبيق) عشان ما تتبهدلش لو
المجلد اتمسح أو الزيب اتفك فوقه. الكود بس هو اللي بيتحفظ — البيانات ليها
نسخ احتياطية لوحدها (backup.py).
"""
import hashlib
import os
import shutil
import time

import bot_store
import datastore

APP_DIR = os.path.dirname(os.path.abspath(__file__))
KEEP = 3
CODE_EXTS = (".py", ".sh", ".html", ".js", ".json", ".md", ".txt")
SKIP_NAMES = {
    "qureo_answers.json", "spx_api_bank.json", "spx_api_bank_subject3.json",
    "spx_game_results.json", "answers_archive.json", "answers_archive_subject3.json",
    "bot_settings.json", "bot_stats.json", "bot_state.json", "bot_allow.json",
    "problems.json", "package-lock.json",
}


def builds_dir():
    return os.path.join(bot_store.DATA_ROOT, "builds")


def _state_path():
    return os.path.join(builds_dir(), "current.json")


def code_files(app_dir=None):
    app_dir = app_dir or APP_DIR
    out = []
    try:
        names = sorted(os.listdir(app_dir))
    except OSError:
        return out
    for name in names:
        path = os.path.join(app_dir, name)
        if not os.path.isfile(path) or name.startswith("."):
            continue
        if name in SKIP_NAMES or name.endswith(".lock") or name.endswith(".bak"):
            continue
        if not name.lower().endswith(CODE_EXTS):
            continue
        out.append(name)
    return out


def fingerprint(app_dir=None):
    """بصمة محتوى الكود — لو ما اتغيرتش مفيش داعي لنسخة جديدة."""
    h = hashlib.sha256()
    for name in code_files(app_dir):
        try:
            with open(os.path.join(app_dir or APP_DIR, name), "rb") as f:
                h.update(name.encode("utf-8"))
                h.update(f.read())
        except OSError:
            continue
    return h.hexdigest()


def list_builds():
    root = builds_dir()
    out = []
    try:
        names = sorted(n for n in os.listdir(root)
                       if n.startswith("build-") and os.path.isdir(os.path.join(root, n)))
    except OSError:
        return out
    for name in names:
        folder = os.path.join(root, name)
        info = datastore.read_json(os.path.join(folder, "build.json"), {})
        out.append({"name": name, "path": folder,
                    "created": info.get("created") or 0,
                    "files": len(info.get("files") or []),
                    "fingerprint": info.get("fingerprint") or ""})
    out.reverse()
    return out


def snapshot(force=False, log=None, app_dir=None):
    """حفظ البناء الحالي لو اتغير. بيرجع اسم البناء الجديد أو None."""
    app_dir = app_dir or APP_DIR
    fp = fingerprint(app_dir)
    state = datastore.read_json(_state_path(), {})
    if not force and state.get("fingerprint") == fp:
        return None
    os.makedirs(builds_dir(), exist_ok=True)
    now = time.time()
    base = "build-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) \
        + "-%03d" % int((now % 1) * 1000)
    name = base
    bump = 1
    while os.path.exists(os.path.join(builds_dir(), name)):
        bump += 1
        name = "%s_%d" % (base, bump)
    folder = os.path.join(builds_dir(), name)
    os.makedirs(folder, exist_ok=True)
    saved = []
    for fname in code_files(app_dir):
        try:
            shutil.copy2(os.path.join(app_dir, fname), os.path.join(folder, fname))
            saved.append(fname)
        except OSError:
            continue
    datastore.write_json(os.path.join(folder, "build.json"),
                         {"created": time.time(), "files": saved, "fingerprint": fp})
    datastore.write_json(_state_path(), {"name": name, "fingerprint": fp,
                                         "ts": time.time()})
    _prune(log=log)
    if log:
        log("📦 بناء محفوظ: %s (%d ملف) — ترجع له بـ: bash rollback.sh"
            % (name, len(saved)))
    return name


def _prune(keep=KEEP, log=None):
    items = list_builds()
    removed = 0
    for item in items[keep:]:
        shutil.rmtree(item["path"], ignore_errors=True)
        removed += 1
    if removed and log:
        log("🧹 اتمسحت %d بناية قديمة (الحد %d)." % (removed, keep))
    return removed


def rollback(steps=1, log=None, app_dir=None):
    """الرجوع للبناء اللي قبله (أو steps لورا): (نجح؟, رسالة)."""
    app_dir = app_dir or APP_DIR
    items = list_builds()
    state = datastore.read_json(_state_path(), {})
    current = state.get("name")
    older = [b for b in items if b["name"] != current]
    if not older:
        # مفيش غير البناء الحالي: نجرب البناء اللي بعده في القائمة
        older = items[1:] if len(items) > 1 else []
    try:
        steps = max(1, int(steps))
    except (TypeError, ValueError):
        steps = 1
    if len(older) < steps:
        return False, ("مفيش بناء قديم كفاية — المحفوظ: %d بناء. "
                       "أول ما تشغّل البوت بيحفظ البناء الحالي لوحده."
                       % len(items))
    target = older[steps - 1]
    # نسخة أمان من الوضع الحالي قبل ما نستبدل أي ملف
    snapshot(force=True, log=log, app_dir=app_dir)
    restored = 0
    for fname in (datastore.read_json(os.path.join(target["path"], "build.json"), {})
                  .get("files") or []):
        src = os.path.join(target["path"], fname)
        dst = os.path.join(app_dir, fname)
        try:
            tmp = dst + ".rollback.tmp"
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            restored += 1
        except OSError as e:
            if log:
                log("⚠️ رجوع %s فشل: %s" % (fname, str(e)[:80]))
    datastore.write_json(_state_path(), {"name": target["name"],
                                         "fingerprint": target.get("fingerprint") or "",
                                         "ts": time.time()})
    msg = ("♻️ رجعنا للبناء %s — %d ملف. أوقف البوت وشغّله تاني: "
           "bash stop_bot.sh && bash start_bot.sh" % (target["name"], restored))
    if log:
        log(msg)
    return True, msg


def main(argv=None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    bot_store.ensure_dirs()
    cmd = argv[0] if argv else "snapshot"
    if cmd == "snapshot":
        name = snapshot(log=print)
        if name is None:
            print("ℹ️ الكود ما اتغيرش من آخر نسخة — مفيش بناء جديد.")
        return 0
    if cmd in ("list", "ls"):
        items = list_builds()
        if not items:
            print("مفيش بنايات محفوظة لسه.")
            return 0
        print("البنايات المحفوظة (الأحدث الأول):")
        for i, item in enumerate(items, 1):
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(item["created"] or 0))
            print("  %d) %s — %s — %d ملف" % (i, item["name"], when, item["files"]))
        return 0
    if cmd in ("rollback", "رجوع"):
        ok, msg = rollback(argv[1] if len(argv) > 1 else 1, log=print)
        print(msg)
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
