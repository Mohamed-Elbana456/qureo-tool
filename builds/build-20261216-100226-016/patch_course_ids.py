# -*- coding: utf-8 -*-
"""إصلاح تاني لأداة Qureo: مقارنة المسار بقت ببيانات المسار نفسه، مش بنصين خام.

المشكلة اللي بيصلّحها:
  المنصة بترجّع أحيانًا content_id في مكان course_code، زي:
      المنصة فتحت: python_short_ar     انت اخترت: python_short
  والاتنين مسار واحد في حسابك. المقارنة الحرفية كانت بتوقف الحل بخطأ
  CourseMismatch: "المنصة فتحت مسار ؟ (python_short_ar) — انت اخترت python_short".

اللي بيتغيّر:
  1) دالة جديدة _real_code: بتقابل الكود على مسارات حسابك (course_code أو
     content_id) وترجّع الـ course_code الحقيقي لنفس المسار. فلو المنصة رجّعت
     content_id، الكود بيكمّل بالكود الصح بدل ما يدوّر على مسار مش موجود.
  2) حماية المسار بقت تقارن المسار ببياناته (نفس المسار = نفس المدخل)،
     مش نصين خام.
  3) مسار مختلف فعلًا (مثلًا javascript والاختيار python_short) لسه بيوقف
     الحل زي الأول — الحماية شغالة.

التشغيل:
    cd ~/tool && python patch_course_ids.py
"""
import os
import re
import shutil
import sys
import time

TARGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qureo_solver.py")

MARK = "_real_code("
START = "        def _same_course(a, b):"
END = "        if expected_code and not _same_course(code, expected_code):"
METHOD_ANCHOR = "    def _section_from_course(self):"

REAL_CODE = '''    def _real_code(self, code):
        """كود المسار الحقيقي: المنصة ساعات بترجّع content_id مكان course_code.

        بنقابل الكود على مسارات حسابك مرة واحدة: لو ده content_id بنرجّع
        الـ course_code بتاعه (نفس المسار، اسم تاني)، وإلا بنرجّع زي ما هو.
        """
        raw = str(code or "")
        n = re.sub(r"[^a-z0-9]", "", raw.lower())
        if not n:
            return code
        entries = getattr(self, "_courses_cache", None)
        if entries is None:
            try:
                entries = self.available_courses()
            except Exception:
                entries = []
            self._courses_cache = entries
        for _e in entries or []:
            if not isinstance(_e, dict):
                continue
            ids = set()
            for _k in ("course_code", "content_id"):
                _v = re.sub(r"[^a-z0-9]", "", str(_e.get(_k) or "").lower())
                if _v:
                    ids.add(_v)
            if n in ids:
                return str(_e.get("course_code") or raw)
        return code

'''

NEW_BLOCK = '''        # مسارات حسابك مرة واحدة — كل مسار بكوده وبـ content_id
        _course_entries = self.available_courses()

        def _norm_id(v):
            return re.sub(r"[^a-z0-9]", "", str(v or "").lower())

        def _ids_of(entry):
            ids = set()
            if isinstance(entry, dict):
                for _k in ("course_code", "content_id"):
                    _v = _norm_id(entry.get(_k))
                    if _v:
                        ids.add(_v)
            return ids

        def _entry_for(value):
            """المسار في حسابك اللي الكود ده بتاعه (course_code أو content_id)."""
            n = _norm_id(value)
            if not n:
                return None
            for _e in _course_entries:
                if n in _ids_of(_e):
                    return _e
            return None

        def _same_course(a, b):
            """نفس المسار؟ بنقارن بيانات المسار نفسه، مش نصين خام.

            المنصة بترجّع أحيانًا content_id في مكان course_code
            (زي python_short_ar بدل python_short) والاتنين لنفس المسار،
            فالمقارنة الحرفية كانت بتوقف الحل من غير سبب.
            """
            ea, eb = _entry_for(a), _entry_for(b) or chosen_entry
            if ea is not None and eb is not None:
                if _ids_of(ea) & _ids_of(eb):
                    return True
            na, nb = _norm_id(a), _norm_id(b)
            if na and nb and na == nb:
                return True
            return self._courses_match(actual, (chosen_entry or {}).get("name") or "")

        # لو المنصة رجّعت content_id مكان course_code، نكمّل بالكود الحقيقي
        _real = self._real_code(code)
        if _real:
            code = str(_real)
            self._course_code = code

'''


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else TARGET
    if not os.path.exists(path):
        print("مفيش ملف بالمسار ده: %s" % path)
        return 2
    src = open(path, encoding="utf-8").read()
    if MARK in src:
        print("الملف متصلّح قبل كده — مفيش حاجة أعملها.")
        return 0

    i = src.find(START)
    j = src.find(END, i + 1) if i >= 0 else -1
    if i < 0 or j < 0 or METHOD_ANCHOR not in src:
        print("مش لاقي المكان اللي بيتصلّح في %s — مش هكتب حاجة." % os.path.basename(path))
        print("ابعتلي ناتج: grep -n '_same_course\\|_section_from_course' ~/tool/qureo_solver.py")
        return 2

    new = src[:i] + NEW_BLOCK + src[j:]
    new = new.replace(METHOD_ANCHOR, REAL_CODE + METHOD_ANCHOR, 1)

    # كل قراءة لكود المسار من رد المنصة تعدّي على _real_code
    new, n1 = re.subn(r'code = me\.get\("course_code"\)',
                      'code = self._real_code(me.get("course_code"))', new)
    new, n2 = re.subn(r'code = me2\.get\("course_code"\) or code',
                      'code = self._real_code(me2.get("course_code") or code)', new)
    if (n1, n2) != (3, 1):
        print("عدد الأماكن مش زي المتوقع (%d و%d) — مش هكتب حاجة." % (n1, n2))
        return 2

    backup = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, backup)
    tmp = path + ".patch2.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())

    try:
        compile(new, path, "exec")
    except SyntaxError as e:
        os.remove(tmp)
        print("التعديل مش سليم (%s) — رجعت الملف زي ما كان، مفيش حاجة اتغيرت." % e)
        return 2

    os.replace(tmp, path)
    print("✅ اتصلّح: %s" % path)
    print("   المسار بقى بيتقارن ببياناته: content_id و course_code لنفس المسار = مسار واحد.")
    print("   ولو المنصة رجّعت content_id مكان course_code، بيكمّل بالكود الحقيقي.")
    print("   مسار مختلف فعلًا لسه بيوقف الحل زي الأول.")
    print("   نسخة احتياطية: %s" % os.path.basename(backup))
    print("   شغّل البوت تاني: bash stop_bot.sh && bash start_bot.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
