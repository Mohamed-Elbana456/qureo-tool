# -*- coding: utf-8 -*-
"""فحص ملفات بيانات الأدوات وإصلاحها من النسخ الاحتياطية.

    python check_data.py            # فحص فقط (مش بيغيّر أي حاجة)
    python check_data.py --repair   # إصلاح: لو الملف تلف بيرجّعه من .bak

استخدمه لو حسّيت إن الإجابات المحفوظة ضاعت أو ظهرت رسالة "ملف البيانات تالف".
"""
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import datastore

# (الاسم, هل بيتكتب بواسطة التطبيق؟)
FILES = [
    ("qureo_answers.json", True),
    ("spx_api_bank.json", True),
    ("spx_api_bank_subject3.json", True),
    ("spx_game_results.json", True),
    ("answers_archive.json", False),
    ("answers_archive_subject3.json", False),
]


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _fmt(n):
    if n < 0:
        return "—"
    if n < 1024:
        return "%d بايت" % n
    return "%.0f كيلوبايت" % (n / 1024.0)


def main():
    repair = "--repair" in sys.argv
    print("=" * 60)
    print("  فحص ملفات بيانات الأداة")
    print("=" * 60)
    print("مجلد البيانات: %s" % datastore.data_dir(APP_DIR))
    if datastore.is_shared_storage(APP_DIR):
        print("(التطبيق على التخزين المشترك — البيانات بتتحفظ في المجلد الخاص أعلاه)")
    print("")

    problems = 0
    for name, writable in FILES:
        path = datastore.data_path(APP_DIR, name) if writable else os.path.join(APP_DIR, name)
        label = os.path.basename(path)
        if not os.path.exists(path) and not os.path.exists(path + ".bak"):
            print("• %-32s غير موجود (هيتعمل أول حفظ)" % label)
            continue
        ok, err, data = datastore.check_file(path)
        entries = len(data) if isinstance(data, dict) else 0
        bak_ok, _, _ = datastore.check_file(path + ".bak")
        line = "• %-32s %-9s %4d عنصر  نسخة احتياطية: %s" % (
            label, _fmt(_size(path)), entries, "سليمة" if bak_ok else "لا توجد")
        if ok:
            print(line)
            continue
        problems += 1
        print(line)
        print("   ⛔ تالف: %s" % err)
        if repair:
            fixed = datastore.read_json(path, {}, log=lambda m: print("   " + m))
            ok2, err2, _ = datastore.check_file(path)
            if ok2:
                print("   ✅ اتصلّح من النسخة الاحتياطية (%d عنصر)" % len(fixed))
            else:
                print("   ⚠️ مفيش نسخة احتياطية سليمة — الملف هيفضل فاضي (%s)" % err2)

    print("")
    if problems == 0:
        print("✅ كل الملفات سليمة.")
        return 0
    if repair:
        print("خلص الإصلاح. جرّب تشغيل الأداة تاني.")
    else:
        print("في %d ملف مشكلة. شغّل: python check_data.py --repair" % problems)
    return 1


if __name__ == "__main__":
    sys.exit(main())
