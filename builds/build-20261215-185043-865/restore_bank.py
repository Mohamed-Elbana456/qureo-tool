# -*- coding: utf-8 -*-
"""استرجاع بنك الإجابات من النسخة الاحتياطية اللي جنبه (qureo_answers.json.bak).

    bash restore_bank.sh            استرجاع لو النسخة الاحتياطية فيها إجابات أكتر
    bash restore_bank.sh --force    استرجاع على طول

البوت/التطبيق بيكتب نسخة احتياطية (ملف .bak) قبل أي حفظ، فالملف ده هو آخر
حالة سليمة للبنك قبل آخر كتابة.
"""
import os
import shutil
import time

import datastore

APP_DIR = os.path.dirname(os.path.abspath(__file__))


def count_answers(path):
    """عدد الإجابات في بنك qureo (مجموع الإجابات في كل فصل)، أو None لو تالف."""
    data = datastore.read_json(path, None)
    if not isinstance(data, dict):
        return None
    total = 0
    for value in data.values():
        if isinstance(value, dict):
            total += len(value)
    return total


def find_banks(app_dir=None):
    """كل ملفات qureo_answers.json المحتملة: جنب الكود وفي مجلد البيانات."""
    app_dir = app_dir or APP_DIR
    out = [os.path.join(app_dir, "qureo_answers.json")]
    try:
        import bot_store
        root = bot_store.DATA_ROOT
        if os.path.abspath(root) != os.path.abspath(app_dir):
            out.append(os.path.join(root, "qureo_answers.json"))
    except Exception:
        pass
    return [p for p in out if os.path.exists(p)]


def restore(app_dir=None, force=False, log=None):
    """(نجح؟, الرسالة) — بيرجع البنك من .bak لو فيه إجابات أكتر."""
    log = log or (lambda *a, **k: None)
    app_dir = app_dir or APP_DIR
    banks = find_banks(app_dir)
    if not banks:
        return False, "مفيش بنك إجابات موجود في المجلد ده."
    done = []
    for bank in banks:
        bak = bank + ".bak"
        if not os.path.exists(bak):
            log("ℹ️ مفيش نسخة احتياطية جنب %s" % os.path.basename(bank))
            continue
        have = count_answers(bank)
        bak_n = count_answers(bak)
        if bak_n is None:
            log("⚠️ النسخة الاحتياطية تالفة — مش هتستخدم.")
            continue
        if not force and (have is None or bak_n <= have):
            log("ℹ️ النسخة الاحتياطية مش أكتر من الحالي (%s مقابل %s) — مفيش حاجة ترجع."
                % (bak_n, have))
            continue
        keep = bank + ".before-restore-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            shutil.copy2(bank, keep)
            shutil.copy2(bak, bank)
        except OSError as e:
            log("⚠️ الاسترجاع فشل: %s" % str(e)[:120])
            continue
        done.append((os.path.basename(bank), have, bak_n))
        log("♻️ %s رجع من النسخة الاحتياطية: %s إجابة بدل %s (القديم اتحفظ في %s)"
            % (os.path.basename(bank), bak_n, have, os.path.basename(keep)))
    if not done:
        return False, "مفيش حاجة اترجعت."
    return True, "تم استرجاع %d بنك." % len(done)


def main(argv=None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    force = "--force" in argv or "-f" in argv
    ok, msg = restore(force=force, log=print)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
