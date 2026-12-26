# -*- coding: utf-8 -*-
"""قراءة فقط: بيقرا كود تطبيق المنصة نفسه (اللي بيتنزّل على الموبايل) ويطبع
مسارات الـ API اللي بيستخدمها — عشان نعرف المسارات الحقيقية بدل التخمين.

مش بيكتب أي حاجة، ومش بيحل أي فصل، ومش بيطبع كود الطالب ولا كلمة المرور.
التشغيل:
    cd ~/tool && python probe_app.py
"""
import json
import os
import re
import sys
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store
import qureo_solver

MAX_FILES = 15
MAX_BYTES = 8_000_000
MAX_HITS = 8


def mask(v):
    v = str(v or "")
    if len(v) <= 2:
        return "*" * len(v)
    return v[0] + "*" * (len(v) - 2) + v[-1]


def raw_get(s, url, limit=4_000_000):
    if not str(url).startswith("http"):
        url = qureo_solver.BASE + url
    opener = getattr(getattr(s, "context", None), "opener", None)
    try:
        if opener is not None:
            with opener.open(url, timeout=30) as r:
                body = r.read(limit).decode("utf-8", "replace")
                return r.status, r.headers.get("Content-Type", ""), body
        req = s.context.request.get(url)
        return getattr(req, "status", 0), "", str(getattr(req, "text", lambda: "")())[:limit]
    except urllib.error.HTTPError as e:
        try:
            body = e.read(limit).decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, (e.headers.get("Content-Type", "") if e.headers else ""), body
    except Exception as e:
        return 0, "", "فشل: %s: %s" % (type(e).__name__, e)


def show(title, text):
    print("\n" + "=" * 62)
    print(title)
    print("=" * 62)
    print(text)


def hits(text, needle, n=MAX_HITS, width=90):
    out, i = [], 0
    while len(out) < n:
        j = text.find(needle, i)
        if j < 0:
            break
        snippet = " ".join(text[max(0, j - width):j + width].split())
        if snippet not in out:
            out.append(snippet)
        i = j + 1
    return out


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
    lang = rec.get("lang") or "ar"
    print("الحساب: %s (uid %s)" % (mask(rec.get("code")), uid))

    s = qureo_solver.QureoSolver(turbo=True, lang=lang)
    try:
        s.start()
        s.login(rec.get("code"), rec.get("password"))
    except Exception as e:
        print("الدخول فشل: %s: %s" % (type(e).__name__, e))
        return 2

    # 1) صفحة التطبيق نفسها (اللي بترجع بدل الـ JSON)
    st, ct, html = raw_get(s, "/api/study/students/me", 500_000)
    show("1) اللي بيرجع على /api/study/students/me — HTTP %s · %s · %d حرف"
         % (st, ct, len(html)), html[:600])

    srcs = re.findall(r'(?:src|href)="([^"]+\.js)"', html)
    srcs = [u for u in dict.fromkeys(srcs)]
    if not srcs:
        srcs = re.findall(r'"(/assets/[^"]+\.js)"', html)
        srcs = [u for u in dict.fromkeys(srcs)]
    show("2) ملفات الجافاسكربت اللي التطبيق بيحمّلها (%d)" % len(srcs), "\n".join(srcs) or "(مفيش)")

    # 3) ننزّل الملفات ونطبع مسارات الـ API اللي جواها
    total, loaded = 0, []
    for u in srcs[:MAX_FILES]:
        st2, ct2, js = raw_get(s, u, 2_000_000)
        if st2 != 200 or "javascript" not in (ct2 or "").lower():
            loaded.append("%s → HTTP %s · %s (اتخطى)" % (u, st2, ct2))
            continue
        total += len(js)
        if total > MAX_BYTES:
            loaded.append("%s → الحجم كبر، وقفنا" % u)
            break
        loaded.append("%s → %d حرف" % (u, len(js)))
        joined_js = js
        found = {}
        for needle in ("/api/", "study", "sections", "chapters", "students",
                       "Authorization", "Bearer", "withCredentials", "baseURL"):
            h = hits(joined_js, needle, 4)
            if h:
                found[needle] = h
        if found:
            print("\n" + "=" * 62)
            print("3) مسارات من %s" % u)
            print("=" * 62)
            for k, v in found.items():
                print("\n[%s]" % k)
                for line in v:
                    print("  …" + line + "…")
    if loaded:
        show("ملفات اتقرت", "\n".join(loaded))

    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
