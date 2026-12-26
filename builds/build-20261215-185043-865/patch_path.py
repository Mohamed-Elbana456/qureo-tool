# -*- coding: utf-8 -*-
"""يصلّح المسار المكسور اللي بيطلع api/study//courses/... في qureo_solver.py

بيعدّل ملف واحد بس (qureo_solver.py)، بيسيب نسخة احتياطية جنبه، ولو الملف
متصلّح قبل كده بيقولك ومش بيكرّر. الطريقة: أي رابط قبل ما يتبعت بيتنضّف
(شرطة واحدة بين الأجزاء، ومفيش جزء فاضي) — فالطلب بيمشي على المسار الصح
مهما كان السطر اللي بنى المسار الغلط.

    cd ~/tool && python patch_path.py
"""
import os
import re
import shutil
import sys
import time

TARGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qureo_solver.py")

HELPER = '''
def _clean_url(url):
    """رابط نضيف قبل ما يتبعت: // جوه المسار بتتحوّل لشرطة واحدة.

    مثال: https://me-tp.qureo.education/api/study//courses/javascript
        →  https://me-tp.qureo.education/api/study/courses/javascript
    """
    u = str(url or "")
    m = re.match(r"^(https?://)(.*)$", u, re.I)
    if not m:
        return u
    return m.group(1) + re.sub(r"/{2,}", "/", m.group(2))


'''


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else TARGET
    if not os.path.exists(path):
        print("مفيش ملف بالمسار ده: %s" % path)
        return 2
    src = open(path, encoding="utf-8").read()
    if "_clean_url(" in src:
        print("الملف متصلّح قبل كده — مفيش حاجة أعملها.")
        return 0
    if "class LoginError" not in src:
        print("الملف مش شبه qureo_solver.py — مش هلمسه.")
        return 2

    new = src.replace("class LoginError(RuntimeError):",
                      HELPER.lstrip("\n") + "class LoginError(RuntimeError):", 1)
    new, n1 = re.subn(r"url = BASE \+ path\b", "url = _clean_url(BASE + path)", new)
    new, n2 = re.subn(r'url = BASE \+ str\(item\.get\("path", ""\)\)',
                      'url = _clean_url(BASE + str(item.get("path", "")))', new)
    if (n1, n2) != (2, 1):
        print("مش لاقي أماكن التعديل زي ما توقعت (لقيت %d و%d) — مش هكتب حاجة." % (n1, n2))
        return 2

    backup = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, backup)
    tmp = path + ".patch.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    print("✅ اتصلّح: %s" % path)
    print("   نسخة احتياطية: %s" % os.path.basename(backup))
    print("   شغّل البوت تاني: bash stop_bot.sh && bash start_bot.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
