# -*- coding: utf-8 -*-
"""إصلاح تالت لأداة Qureo: اسم المسار بقى اختياري، والقسم بيتقرا من رد المنصة.

المشكلتين اللي بيصلّحها:

1) اسم المسار (شكله بس):
   المنصة بترجّع صفحة HTML بدل JSON على /api/study/courses/<code>، فكان
   بيطلع في اللوج: "⚠️ رد غير مفهوم (مش JSON) من ..." مع إن ده مش خطأ —
   الاسم مجرد شكل، والكود بيشتغل مكانه. دلوقتي نداء الاسم بس بيعتبر
   200 مش JSON = "مفيش اسم" بهدوء: مفيش تحذير ومفيش إعادة محاولة.
   باقي النداءات زي ما هي — أي فشل حقيقي عليها لسه بيظهر في اللوج.

2) القسم (ده اللي كان بيوقف الحل):
   "تعذّر تحديد القسم الحالي" كان بيحصل لأن الكود كان بياخد القسم من
   /api/study/courses/<code> بس. دلوقتي بيدوّر على القسم في كل اللي المنصة
   بترجّعه فعلًا: بيانات الحساب (/api/study/students/me) الأول، وبعدها
   بيانات المسار — بالمعرّف الصريح (basic_section / section / section_id)،
   أو قسم واحد بس في القايمة، أو قسم متعلّم كالحالي.
   مش بيخمّن: لو مفيش قسم واضح، الحل لسه بيوقف برسالة صريحة.

التشغيل:
    cd ~/tool && python patch_course_sections.py
"""
import os
import re
import shutil
import sys
import time

TARGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qureo_solver.py")

MARK = "_section_candidates("
SIG_OLD = "    def api_get_json(self, path, default=None, retries=2, quiet=None):"
SIG_NEW = "    def api_get_json(self, path, default=None, retries=2, quiet=None,\n                     quiet_nonjson=False):"
NONJSON_OLD = '''                    try:
                        return r.json()
                    except Exception as e:
                        _log(f"⚠️ رد غير مفهوم (مش JSON) من {path}: {e}")
                        return default'''
NONJSON_NEW = '''                    try:
                        return r.json()
                    except Exception as e:
                        # نداء اسم المسار: 200 مش JSON = مفيش اسم، مش خطأ
                        if quiet_nonjson:
                            return default
                        _log(f"⚠️ رد غير مفهوم (مش JSON) من {path}: {e}")
                        return default'''
NAME_CALL_OLD = "                                           quiet={400, 403, 404, 405, 500, 502, 503})"
NAME_CALL_NEW = "                                           quiet_nonjson=True,\n                                           quiet={400, 403, 404, 405, 500, 502, 503})"
META_CALL_OLD = '            course = self.api_get_json(f"/api/study/courses/{code}", {}) or {}'
META_CALL_NEW = '            course = self.api_get_json(f"/api/study/courses/{code}", {},\n                                       quiet_nonjson=True) or {}'
RAISE_OLD = '        raise RuntimeError("تعذّر تحديد القسم الحالي.")'
RAISE_NEW = ('        raise RuntimeError("تعذّر تحديد القسم الحالي — المنصة مارجّعتش أي قسم '
             'في بيانات الحساب ولا في بيانات المسار.")')

NEW_METHODS = '''    @staticmethod
    def _as_section_id(v):
        """معرّف قسم من قيمة ممكن تكون رقم أو نص رقمي أو قاموس فيه id."""
        if isinstance(v, dict):
            for k in ("id", "section_id", "basic_section_id"):
                if v.get(k) not in (None, ""):
                    return QureoSolver._as_section_id(v.get(k))
            return None
        if isinstance(v, bool):
            return None
        if isinstance(v, int):
            return v if v > 0 else None
        if isinstance(v, str) and v.strip().isdigit():
            n = int(v.strip())
            return n if n > 0 else None
        return None

    def _section_candidates(self, me, course):
        """كل مكان في رد المنصة ممكن يكون فيه القسم الحالي — مرتب بالأولوية.

        مش بنخمّن: بناخد القسم لو المنصة قالته صريح (basic_section / section /
        section_id)، أو لو فيه قسم واحد بس في القايمة، أو لو فيه واحد متعلّم
        كالحالي. غير كده مفيش قسم.
        """
        found = []
        for label, src in (("بيانات الحساب", me), ("بيانات المسار", course)):
            if not isinstance(src, dict):
                continue
            for key in ("basic_section", "current_section", "section",
                        "basic_section_id", "current_section_id", "section_id"):
                if key in src:
                    sid = self._as_section_id(src.get(key))
                    if sid:
                        found.append(("%s · %s" % (label, key), sid))
            for key in ("sections", "student_sections", "basic_sections"):
                lst = src.get(key)
                if not isinstance(lst, list) or not lst:
                    continue
                marked = [x for x in lst if isinstance(x, dict)
                          and any(x.get(f) for f in ("current", "is_current", "active",
                                                     "selected", "is_active"))]
                if len(marked) == 1:
                    sid = self._as_section_id(marked[0])
                    if sid:
                        found.append(("%s · %s (الحالي)" % (label, key), sid))
                elif len(lst) == 1:
                    sid = self._as_section_id(lst[0])
                    if sid:
                        found.append(("%s · %s (الوحيد)" % (label, key), sid))
        seen, out = set(), []
        for label, sid in found:
            if sid in seen:
                continue
            seen.add(sid)
            out.append((label, sid))
        return out

    def _section_from_course(self):
        """القسم الحالي من رد المنصة: بيانات الحساب الأول، وبعدها بيانات المسار.

        المنصة بترجّع أحيانًا صفحة HTML بدل JSON على مسار المسارات، فبنقراه
        بهدوء وبندوّر على القسم في اللي رجع فعلاً. لو مفيش قسم واضح بنرجّع
        None — والحل بيوقف برسالة صريحة بدل ما يحل قسم غلط.
        """
        me = self.api_get_json("/api/study/students/me", {}) or {}
        if not isinstance(me, dict):
            me = {}
        code = me.get("course_code")
        if hasattr(self, "_real_code"):
            code = self._real_code(code)
        course = {}
        if code:
            course = self.api_get_json(f"/api/study/courses/{code}", {},
                                       quiet_nonjson=True) or {}
            if not isinstance(course, dict):
                course = {}
        for label, sid in self._section_candidates(me, course):
            print("📍 القسم الحالي: %s — من %s" % (sid, label), flush=True)
            return sid
        return None

'''


def _replace_method(src, name, new_block):
    """يبدّل دالة كاملة (من سطر def لحد أول def بعده بنفس المسافة)."""
    head = "    def %s(self" % name
    i = src.find(head)
    if i < 0:
        return None
    j = src.find("\n    def ", i + 1)
    if j < 0:
        return None
    return src[:i] + new_block + src[j + 1:]


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else TARGET
    if not os.path.exists(path):
        print("مفيش ملف بالمسار ده: %s" % path)
        return 2
    src = open(path, encoding="utf-8").read()
    if MARK in src:
        print("الملف متصلّح قبل كده — مفيش حاجة أعملها.")
        return 0

    missing = [n for n, cond in (
        ("api_get_json", SIG_OLD in src),
        ("رسالة non-JSON", NONJSON_OLD in src),
        ("نداء اسم المسار", NAME_CALL_OLD in src),
        ("نداء اسم المسار في بيانات الحساب", META_CALL_OLD in src),
        ("رسالة القسم", RAISE_OLD in src),
        ("_section_from_course", "    def _section_from_course(self" in src),
    ) if not cond]
    if missing:
        print("مش لاقي أماكن التعديل دي في %s: %s" % (os.path.basename(path), "، ".join(missing)))
        print("مش هكتب حاجة. ابعتلي ناتج: grep -n 'api_get_json\\|_section_from_course' ~/tool/qureo_solver.py")
        return 2

    new = src.replace(SIG_OLD, SIG_NEW, 1)
    new = new.replace(NONJSON_OLD, NONJSON_NEW, 1)
    new = new.replace(NAME_CALL_OLD, NAME_CALL_NEW, 1)
    new = new.replace(META_CALL_OLD, META_CALL_NEW, 1)
    new = new.replace(RAISE_OLD, RAISE_NEW, 1)
    swapped = _replace_method(new, "_section_from_course", NEW_METHODS)
    if not swapped:
        print("مش عارف أستبدل _section_from_course — مش هكتب حاجة.")
        return 2
    new = swapped

    backup = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(path, backup)
    tmp = path + ".patch3.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
        f.flush()
        os.fsync(f.fileno())

    try:
        compile(new, path, "exec")
    except SyntaxError as e:
        os.remove(tmp)
        print("التعديل مش سليم (%s) — مفيش حاجة اتغيرت." % e)
        return 2

    os.replace(tmp, path)
    print("✅ اتصلّح: %s" % path)
    print("   ١) اسم المسار: 200 مش JSON بقى معناه «مفيش اسم» — مفيش تحذير ومفيش إعادة محاولة.")
    print("   ٢) القسم: بيتقرا من بيانات الحساب الأول وبعدها من بيانات المسار.")
    print("      مش بيخمّن — لو مفيش قسم واضح الحل بيوقف برسالة صريحة.")
    print("   ٣) باقي النداءات زي ما هي: أي فشل حقيقي عليها لسه بيظهر في اللوج.")
    print("   نسخة احتياطية: %s" % os.path.basename(backup))
    print("   شغّل البوت تاني: bash stop_bot.sh && bash start_bot.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
