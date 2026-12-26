# -*- coding: utf-8 -*-
"""تحديث آمن: بيحدّث الكود بس، وعمره ما يكتب فوق بنك إجابات موجود.

    bash update.sh /sdcard/Download/qureo_tool_fixed.zip

الخطوات: نسخة أمان من ملفات البيانات الحالية → استخراج الزيب في مجلد مؤقت →
نسخ ملفات الكود → أي ملف بيانات موجود عندك بيتساب زي ما هو (ويتقال عليه).
"""
import os
import shutil
import tempfile
import time
import zipfile

import backup
import bot_store
import datastore

APP_DIR = os.path.dirname(os.path.abspath(__file__))

# ملفات بيانات — عمرها ما تتكتب فوق اللي موجود
DATA_NAMES = {
    "qureo_answers.json", "spx_api_bank.json", "spx_api_bank_subject3.json",
    "spx_game_results.json", "answers_archive.json", "answers_archive_subject3.json",
    "bot_settings.json", "bot_stats.json", "bot_state.json", "bot_allow.json",
    "bot_token.txt", "bot_admin.txt", "problems.json", "api_baseline.json",
}
DATA_PREFIXES = ("users/", "backups/", "builds/")


def is_data(name):
    name = str(name or "").replace("\\", "/").lstrip("./")
    if not name:
        return False
    if name.endswith(".bak") or name.endswith(".lock"):
        return True
    base = os.path.basename(name)
    if base in DATA_NAMES:
        return True
    return name.startswith(DATA_PREFIXES) or "/users/" in name


def _app_data_files(app_dir):
    """ملفات بيانات موجودة جنب الكود (زي qureo_answers.json في مجلد التطبيق)."""
    out = []
    try:
        names = sorted(os.listdir(app_dir))
    except OSError:
        return out
    for name in names:
        if is_data(name) and os.path.isfile(os.path.join(app_dir, name)):
            out.append(name)
    return out


def _safety_backup(app_dir, log=None):
    """نسخة أمان قبل التحديث: بيانات البوت + ملفات البيانات اللي جنب الكود."""
    folder = None
    try:
        folder = backup.make(tag="before-update", log=log)
    except Exception:
        folder = None
    if folder:
        for name in _app_data_files(app_dir):
            try:
                data = datastore.read_json(os.path.join(app_dir, name), {})
                datastore.write_json(os.path.join(folder, "app__" + name), data)
            except Exception:
                pass
    return folder


def apply(zip_path, app_dir=None, log=None):
    """تحديث من زيب: (نجح؟, الرسالة, التفاصيل)."""
    app_dir = app_dir or APP_DIR
    log = log or (lambda *a, **k: None)
    zip_path = os.path.abspath(zip_path)
    if not os.path.exists(zip_path):
        return False, "مفيش ملف بالمسار ده: %s" % zip_path, {}
    if not zipfile.is_zipfile(zip_path):
        return False, "الملف مش زيب سليم: %s" % os.path.basename(zip_path), {}
    folder = _safety_backup(app_dir, log=log)
    updated, skipped = [], []
    tmp = tempfile.mkdtemp(prefix="update_")
    try:
        with zipfile.ZipFile(zip_path) as z:
            for info in z.infolist():
                name = info.filename
                if name.endswith("/") or name.startswith("__MACOSX") or name.startswith("."):
                    continue
                flat = os.path.basename(name)
                if not flat:
                    continue
                target = os.path.join(app_dir, flat)
                if is_data(flat):
                    if os.path.exists(target):
                        skipped.append(flat)
                        continue          # بنك موجود — ما بنلمسوش
                    z.extract(info, tmp)
                    shutil.copy2(os.path.join(tmp, name), target)
                    updated.append(flat)
                    continue
                z.extract(info, tmp)
                src = os.path.join(tmp, name)
                tmp_target = target + ".update.tmp"
                shutil.copy2(src, tmp_target)
                os.replace(tmp_target, target)
                if flat.endswith(".sh"):
                    try:
                        os.chmod(target, 0o755)
                    except OSError:
                        pass
                updated.append(flat)
    except Exception as e:
        return False, "التحديث وقف: %s" % str(e)[:160], {"updated": updated}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    msg = "✅ اتحدّث %d ملف" % len(updated)
    if skipped:
        msg += " · سبت %d ملف بيانات زي ما هو (%s)" % (len(skipped), "، ".join(skipped[:5]))
    if folder:
        msg += " · نسخة أمان: %s" % os.path.basename(folder)
    if log:
        log(msg)
    return True, msg, {"updated": updated, "skipped": skipped, "backup": folder}


def main(argv=None):
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(__doc__)
        return 2
    bot_store.ensure_dirs()
    ok, msg, _ = apply(argv[0], log=print)
    if ok:
        print("شغّل البوت تاني: bash stop_bot.sh && bash start_bot.sh")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
