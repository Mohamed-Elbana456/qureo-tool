# -*- coding: utf-8 -*-
"""قراءة فقط: بيطبع شكل ردود المنصة اللي أداة Qureo بتشوفها — عشان نعرف القسم بيجي منين.

مش بيكتب أي حاجة، ومش بيحل أي فصل، ومش بيطبع كود الطالب ولا كلمة المرور.
التشغيل:
    cd ~/tool && python dump_account.py
"""
import json
import os
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store
import qureo_solver


def cut(s, n=2000):
    s = str(s or "")
    return s if len(s) <= n else s[:n] + " …(اتقص)"


def mask(v):
    v = str(v or "")
    if len(v) <= 2:
        return "*" * len(v)
    return v[0] + "*" * (len(v) - 2) + v[-1]


def raw_get(s, path, limit=2000):
    """رد المنصة بالحرف — بنفس جلسة الأداة وكعكاتها (قراءة بس)."""
    url = path if str(path).startswith("http") else qureo_solver.BASE + path
    opener = getattr(getattr(s, "context", None), "opener", None)
    try:
        if opener is not None:
            with opener.open(url, timeout=25) as r:
                body = r.read().decode("utf-8", "replace")
                return r.status, r.headers.get("Content-Type", ""), cut(body, limit)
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


def main():
    users = bot_store.all_users() or {}
    rec, uid = None, None
    for k, v in users.items():
        if isinstance(v, dict) and v.get("code") and v.get("password"):
            rec, uid = v, k
            break
    if not rec:
        print("مفيش حساب محفوظ في البوت — ابعت الكود وكلمة المرور للبوت الأول.")
        return 2
    code, password = rec.get("code"), rec.get("password")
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

    # 1) اللي جوه توكن الحساب — فيه قايمة المسارات بحقولها كلها
    payload = s._id_token() or {}
    courses = payload.get("available_courses") or []
    show("1) توكن الحساب: المسارات المتاحة بحقولها كلها (%d)" % len(courses),
         json.dumps(courses, ensure_ascii=False, indent=2))
    other = {k: v for k, v in payload.items() if k != "available_courses"}
    show("1ب) باقي حقول التوكن", cut(json.dumps(other, ensure_ascii=False, indent=2), 1500))

    # 2) /api/study/students/me زي ما رجع بالحرف
    st, ct, body = raw_get(s, "/api/study/students/me", 2500)
    show("2) /api/study/students/me — HTTP %s · %s" % (st, ct), body)

    # 3) مسار المسارات: هل بيرجّع JSON ولا صفحة؟
    code2 = ""
    try:
        me = json.loads(body) if st == 200 else {}
        code2 = str((me or {}).get("course_code") or "")
    except Exception:
        code2 = ""
    if code2:
        st3, ct3, body3 = raw_get(s, "/api/study/courses/%s" % code2, 800)
        show("3) /api/study/courses/%s — HTTP %s · %s" % (code2, st3, ct3), body3)

    # 4) صفحة المسار: أي أثر لرقم قسم جوه الـ HTML
    cid = str(rec.get("course_id") or "")
    if cid:
        st4, ct4, html = raw_get(s, "/?content_id=%s" % cid, 400000)
        hits = []
        for line in str(html).splitlines():
            if "section" in line.lower():
                hits.append(line.strip()[:300])
            if len(hits) >= 6:
                break
        show("4) صفحة المسار /?content_id=%s — HTTP %s · %s — سطور فيها section (%d)"
             % (cid, st4, ct4, len(hits)),
             "\n".join(hits) or "(مفيش أي سطر فيه section)")

    # 5) مسارات قراءة بس، عشان نشوف هل فيه قايمة أقسام في المنصة
    probes = ["/api/study/students/sections", "/api/study/sections"]
    if code2:
        probes.append("/api/study/courses/%s/sections" % code2)
    probes += ["/api/study/students/me/sections", "/api/study/students/me/courses"]
    out = []
    for p in probes:
        stp, ctp, bodyp = raw_get(s, p, 300)
        head = str(bodyp or "").strip()
        kind = "JSON" if head[:1] in ("{", "[") else "مش JSON"
        out.append("%-42s HTTP %-4s %-14s %-7s %s"
                   % (p, stp, (ctp or "")[:14], kind, head[:110].replace("\n", " ")))
    show("5) قراءة بس: هل فيه مسار بيرجّع قايمة أقسام؟", "\n".join(out))

    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
