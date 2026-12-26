# -*- coding: utf-8 -*-
"""قراءة فقط: بيطبع شكل رد /api/study/students/courses بالحرف (بعد إخفاء بياناتك).

مش بيكتب أي حاجة، ومش بيحل أي فصل، ومش بيطبع كود الطالب ولا كلمة المرور.
بيطبع كمان: قايمة المسارات اللي جوه توكن الحساب، وإيه اللي الأداة فهمته من الرد.

التشغيل:
    cd ~/tool && python dump_courses.py
"""
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store
import qureo_solver

SECRET_HINTS = ("token", "password", "passwd", "secret", "auth", "cookie",
                "email", "phone", "mobile", "address", "birth", "national",
                "username", "session", "student_id", "student_code")
MAX_TEXT = 9000


def mask(v, n=6):
    v = str(v or "")
    if not v:
        return ""
    if len(v) <= 2:
        return "*" * len(v)
    return v[0] + "*" * (len(v) - 2) + v[-1]


def scrub(obj, secrets=(), depth=0, personal=False):
    """يشيل الأسرار وبياناتك الشخصية من الرد، ويسيب الشكل والحقول زي ما هي.

    personal=True جوه كائن الطالب: اسمه وكوده بيتشالوا. أكواد المسارات وأسماءها
    بتفضل زي ما هي — هي اللي محتاجينها.
    """
    if depth > 8:
        return "…"
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if any(h in lk for h in SECRET_HINTS):
                out[k] = "(متشال)"
                continue
            child_personal = personal or lk in ("student", "student_info", "user", "account")
            if child_personal and lk in ("name", "code", "full_name", "first_name", "last_name"):
                out[k] = "(متشال)"
                continue
            out[k] = scrub(v, secrets, depth + 1, child_personal)
        return out
    if isinstance(obj, list):
        items = [scrub(x, secrets, depth + 1, personal) for x in obj[:4]]
        if len(obj) > 4:
            items.append("… (+%d عنصر)" % (len(obj) - 4))
        return items
    if isinstance(obj, str):
        t = str(obj)
        for sec in secrets:
            if sec and len(str(sec)) >= 3 and str(sec) in t:
                t = t.replace(str(sec), "(كودك متشال)")
        return t if len(t) <= 400 else t[:400] + " …"
    return obj


def cut(s, n=MAX_TEXT):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "\n…(اتقص عند %d حرف)" % n


def raw_get(s, path, limit=MAX_TEXT):
    url = path if str(path).startswith("http") else qureo_solver.BASE + path
    opener = getattr(getattr(s, "context", None), "opener", None)
    try:
        if opener is not None:
            with opener.open(url, timeout=25) as r:
                return r.status, r.headers.get("Content-Type", ""), cut(
                    r.read().decode("utf-8", "replace"), limit)
        req = s.context.request.get(url)
        return getattr(req, "status", 0), "", cut(getattr(req, "text", lambda: "")(), limit)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, e.headers.get("Content-Type", "") if e.headers else "", cut(body, limit)
    except Exception as e:
        return 0, "", "فشل: %s: %s" % (type(e).__name__, e)


def show(title, text):
    print("\n" + "=" * 62)
    print(title)
    print("=" * 62)
    print(text)


def id_paths(entry, secrets=(), depth=0, path=""):
    """كل مكان جوه العنصر فيه حقل يشبه المعرّف — عشان نعرف الكود مدفون فين."""
    hits = []
    if depth > 3:
        return hits
    if isinstance(entry, dict):
        for k, v in entry.items():
            p = (path + "." + str(k)) if path else str(k)
            lk = str(k).lower()
            if lk in ("course_code", "content_id", "code", "slug", "id",
                      "section", "section_id", "basic_section", "basic_section_id") \
                    and isinstance(v, (str, int, float, bool)):
                val = str(v)
                for sec in secrets:
                    if sec and len(str(sec)) >= 3 and str(sec) in val:
                        val = "(كودك متشال)"
                hits.append("%s = %s" % (p, val))
            elif isinstance(v, (dict, list)):
                hits += id_paths(v, secrets, depth + 1, p)
    elif isinstance(entry, list):
        for i, v in enumerate(entry[:2]):
            hits += id_paths(v, secrets, depth + 1, "%s[%d]" % (path, i))
    return hits


def pick_user():
    """حساب المالك الأول، وبعده أي حساب محفوظ. تقدر تحدد واحد: python dump_courses.py <id>."""
    users = bot_store.all_users() or {}
    want = None
    if len(sys.argv) > 1 and str(sys.argv[1]).strip().lstrip("-").isdigit():
        want = str(sys.argv[1]).strip()
    if want is None:
        try:
            owner = bot_store.admin_id()
        except Exception:
            owner = 0
        if not owner:
            try:
                owner = int((bot_store.load_allow() or {}).get("owner") or 0)
            except Exception:
                owner = 0
        if owner:
            want = str(owner)
    if want is not None:
        rec = users.get(want)
        if isinstance(rec, dict) and rec.get("code") and rec.get("password"):
            return rec, want
    for k, v in users.items():
        if isinstance(v, dict) and v.get("code") and v.get("password"):
            return v, k
    return None, None


def main():
    rec, uid = pick_user()
    if not rec:
        print("مفيش حساب محفوظ في البوت — ابعت الكود وكلمة المرور للبوت الأول.")
        return 2
    code, password = rec.get("code"), rec.get("password")
    secrets = [code, password]
    lang = rec.get("lang") or "ar"
    print("الحساب: %s (uid %s) — اللغة %s" % (mask(code), uid, lang))

    s = qureo_solver.QureoSolver(turbo=True, lang=lang)
    try:
        s.start()
        s.login(code, password)
    except Exception as e:
        print("الدخول فشل: %s: %s" % (type(e).__name__, e))
        return 2
    print("الدخول نجح.")

    # 1) الرد الخام للمسار اللي التطبيق بيستخدمه
    st, ct, body = raw_get(s, "/api/study/students/courses")
    show("1) /api/study/students/courses — HTTP %s · %s" % (st, ct), body)
    data = None
    try:
        data = json.loads(body)
    except Exception:
        print("(الرد مش JSON سليم — الشكل فوق زي ما هو)")

    # 2) الرد بعد إخفاء بياناتك — الشكل الكامل
    if data is not None:
        show("2) نفس الرد بعد إخفاء بياناتك (الشكل الكامل)",
             cut(json.dumps(scrub(data, secrets), ensure_ascii=False, indent=1), MAX_TEXT))

    # 3) الأداة فهمت إيه
    entries = qureo_solver.QureoSolver._course_entries_from(data or {})
    lines = ["عدد العناصر اللي الأداة لقتها: %d" % len(entries)]
    for i, e in enumerate(entries[:6]):
        lines.append("\n— عنصر %d — مفاتيحه: %s" % (i + 1, ", ".join(list(e.keys())[:20])))
        for h in id_paths(e, secrets):
            lines.append("   " + h)
    show("3) اللي الأداة استخرجته من الرد", "\n".join(lines))

    # 4) المسارات اللي جوه توكن الحساب (الاختيار بيبدأ منها)
    payload = s._id_token() or {}
    courses = payload.get("available_courses") or []
    show("4) توكن الحساب: available_courses (%d)" % len(courses),
         cut(json.dumps(scrub(courses, secrets), ensure_ascii=False, indent=1), 3000))

    # 5) الأداة هتختار أنهي عنصر فعليًا
    try:
        opened = s._opened_course_entry(None)
    except Exception as e:
        opened = {"error": "%s: %s" % (type(e).__name__, e)}
    show("5) العنصر اللي الأداة هتعتبره المفتوح",
         cut(json.dumps(scrub(opened, secrets), ensure_ascii=False, indent=1), 2500))

    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
