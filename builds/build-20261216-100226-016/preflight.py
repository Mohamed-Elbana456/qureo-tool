# -*- coding: utf-8 -*-
"""فحص سريع قبل بدء أي شغل: الملفات موجودة وسليمة؟ أول سطر في اللوج بيقول.

    python3 preflight.py        فحص وطبع السطر

بيتحقق من: الحالة، الإعدادات، القائمة، بنك كل مستخدم، وسجل المشاكل.
لو ملف تالف: بيقول اسمه والسبب، وبيرجّع نسخة من .bak لو موجودة.
"""
import os

import bot_store
import datastore


def _bank_files():
    out = []
    root = os.path.join(bot_store.DATA_ROOT, "users")
    if os.path.isdir(root):
        for uid in sorted(os.listdir(root)):
            folder = os.path.join(root, uid)
            if not os.path.isdir(folder):
                continue
            for name in sorted(os.listdir(folder)):
                if name.endswith(".json") and not name.startswith("."):
                    out.append(os.path.join(folder, name))
    for name in ("qureo_answers.json", "spx_api_bank.json",
                 "spx_api_bank_subject3.json", "spx_game_results.json"):
        path = os.path.join(bot_store.DATA_ROOT, name)
        if os.path.exists(path):
            out.append(path)
    return out


def check(log=None):
    """(سليم؟, السطر, التفاصيل) — السطر هو اللي بيتكتب أول حاجة في اللوج."""
    targets = [bot_store.STATE_FILE, bot_store.SETTINGS_FILE,
               bot_store.ALLOW_FILE, os.path.join(bot_store.DATA_ROOT, "problems.json")]
    targets.extend(_bank_files())
    missing = []
    repaired = []
    corrupt = []
    checked = 0
    for path in targets:
        name = os.path.basename(path)
        checked += 1
        if not os.path.exists(path):
            if path in (bot_store.STATE_FILE, bot_store.SETTINGS_FILE,
                        bot_store.ALLOW_FILE, os.path.join(bot_store.DATA_ROOT,
                                                           "problems.json")):
                missing.append(name)      # ملفات البوت بتتعمل لوحدها أول مرة
                continue
            missing.append(name)
            continue
        ok, err, _ = datastore.check_file(path)
        if ok:
            continue
        datastore.read_json(path, {}, log=log)      # بيصلّح من .bak
        ok2, err2, _ = datastore.check_file(path)
        if ok2:
            repaired.append(name)
        else:
            corrupt.append("%s (%s)" % (name, err))
    ok_all = not corrupt
    parts = ["🔎 فحص الملفات: %d ملف" % checked]
    # حالة بنك الإجابات + تنبيه لو النسخة الاحتياطية فيها إجابات أكتر
    try:
        import restore_bank
        notes = []
        for bank in restore_bank.find_banks():
            n = restore_bank.count_answers(bank)
            bak = bank + ".bak"
            bn = restore_bank.count_answers(bak) if os.path.exists(bak) else None
            if n is not None:
                notes.append("%s: %d إجابة" % (os.path.basename(bank), n))
            if bn is not None and (n is None or bn > n):
                notes.append("⚠️ النسخة الاحتياطية فيها %d إجابة — اعمل: bash restore_bank.sh" % bn)
        if notes:
            parts.append("📚 " + " · ".join(notes))
    except Exception:
        pass
    if corrupt:
        parts.append("❗ تالف: %s" % "، ".join(corrupt))
    if repaired:
        parts.append("🔧 اتصلّح من النسخة الاحتياطية: %s" % "، ".join(repaired))
    if missing:
        parts.append("🆕 جديد (هيتعمل أول تشغيل): %s" % "، ".join(missing))
    if ok_all and not repaired:
        parts.append("كل حاجة سليمة ✅")
    line = " · ".join(parts)
    return ok_all, line, {"checked": checked, "missing": missing,
                          "repaired": repaired, "corrupt": corrupt}


def main():
    bot_store.ensure_dirs()
    ok, line, _ = check(log=print)
    print(line)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
