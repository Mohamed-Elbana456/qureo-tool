# -*- coding: utf-8 -*-
"""قراءة فقط: أنهي عنوان بيرد JSON فعلًا — me-portal ولا me-tp؟

لكل عنوان من الاتنين، بجلسة كوكيز منفصلة:
  • POST /oauth2/password-login بنفس بيانات الحساب (نفس اللي التطبيق بيعمله).
  • GET /api/study/students/courses بالكوكيز اللي الدخول على العنوان ده أنتجها.

بيطبع لكل واحدة: الحالة، نوع المحتوى، JSON ولا HTML، أول 120 حرف، وأسماء الكوكيز.
وفي الآخر جدول صغير بالنتايج الأربعة.

مش بيكتب أي حاجة، ومش بيحل أي فصل.
التشغيل:
    cd ~/tool && python probe_host.py
"""
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store

HOSTS = ["https://me-portal.qureo.education", "https://me-tp.qureo.education"]
LOGIN_PATH = "/oauth2/password-login"
COURSES = "/api/study/students/courses"
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Mobile Safari/537.36")
TOKEN_HINTS = ("token", "access", "id", "refresh", "session")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def mask(v):
    v = str(v or "")
    if len(v) <= 6:
        return "*" * len(v)
    return v[:3] + "*" * (len(v) - 6) + v[-3:]


def kind(ct, body):
    head = (body or "").strip()[:1]
    if head in ("{", "["):
        return "JSON"
    if "html" in (ct or "").lower() or "<!doctype" in (body or "")[:300].lower():
        return "HTML"
    return "?"


def req(opener, url, method="GET", body=None, headers=None):
    data = body.encode("utf-8") if isinstance(body, str) else body
    r = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with opener.open(r, timeout=30) as resp:
            return (resp.status, resp.headers.get("Content-Type", ""),
                    resp.read().decode("utf-8", "replace"),
                    resp.headers.get("Location", "") or "")
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        return (e.code, (e.headers.get("Content-Type", "") if e.headers else ""), raw,
                (e.headers.get("Location", "") if e.headers else "") or "")
    except Exception as e:
        return 0, "", "فشل: %s: %s" % (type(e).__name__, e), ""


def scrub(o):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if isinstance(v, (dict, list)):
                out[k] = "(كائن)"
            elif isinstance(v, str):
                out[k] = mask(v) if (len(v) > 12 or any(h in str(k).lower() for h in TOKEN_HINTS)) else v
            else:
                out[k] = v
        return out
    return o


def preview(ct, body):
    """أول 120 حرف — لو الرد فيه حقول توكن بنشيل قيمها قبل العرض."""
    try:
        j = json.loads(body)
    except Exception:
        return (body or "")[:120].replace("\n", " ")
    if isinstance(j, dict) and any(any(h in str(k).lower() for h in TOKEN_HINTS) for k in j):
        return json.dumps(scrub(j), ensure_ascii=False)[:120]
    return (body or "")[:120].replace("\n", " ")


def names(jar):
    return [c.name for c in jar]


def show(title, text=""):
    print("\n" + "=" * 62)
    print(title)
    print("=" * 62)
    if text:
        print(text)


def pick_user():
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
        print("مفيش حساب محفوظ في البوت.")
        return 2
    code, password = rec.get("code"), rec.get("password")
    print("الحساب: %s (uid %s)" % (mask(code), uid))

    rows = []
    for host in HOSTS:
        show(host)
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar), NoRedirect())
        opener.addheaders = [("User-Agent", UA),
                             ("Origin", host),
                             ("Referer", host + "/")]
        before = set(names(jar))
        st, ct, body, loc = req(opener, host + LOGIN_PATH, "POST",
                                json.dumps({"student_id": code, "password": password}),
                                {"Content-Type": "application/json",
                                 "Accept": "application/json"})
        new = [n for n in names(jar) if n not in before]
        print("POST %-28s HTTP %-4s %-22s %-5s" % (LOGIN_PATH, st, (ct or "")[:22], kind(ct, body)))
        if loc:
            print("   إعادة توجيه إلى: %s" % loc.split("?")[0])
        print("   كوكيز الدخول: %s" % (", ".join(new) or "مفيش"))
        print("   أول 120 حرف: %s" % preview(ct, body))
        j = None
        try:
            j = json.loads(body)
        except Exception:
            j = None
        if isinstance(j, dict):
            print("   حقول الرد: %s" % json.dumps(scrub(j), ensure_ascii=False))
        # لو الدخول عمل redirect، نتبعه مرة واحدة (زي المتصفح) ونشوف الكوكيز
        if loc and 300 <= int(st or 0) < 400:
            target = loc if loc.startswith("http") else host + loc
            st2, ct2, body2, _ = req(opener, target, "GET", None, {"Accept": "text/html"})
            newer = [n for n in names(jar) if n not in before]
            print("   تبعنا التحويل: HTTP %s · %s · كوكيز: %s"
                  % (st2, (ct2 or "")[:20], ", ".join(newer) or "مفيش"))

        # قراءة المسار بكوكيز الدخول على نفس العنوان
        stc, ctc, bc, _ = req(opener, host + COURSES, "GET", None,
                              {"Accept": "application/json"})
        print("GET  %-28s HTTP %-4s %-22s %-5s" % (COURSES, stc, (ctc or "")[:22], kind(ctc, bc)))
        print("   أول 120 حرف: %s" % preview(ctc, bc))
        rows.append((host, "%s %s" % (st, kind(ct, body)), ", ".join(new) or "مفيش",
                     "%s %s" % (stc, kind(ctc, bc))))

    print("\n" + "=" * 62)
    print("الجدول")
    print("=" * 62)
    print("%-38s %-12s %-34s %s" % ("العنوان", "الدخول", "كوكيز", "المسار"))
    for host, login, cookies, courses in rows:
        print("%-38s %-12s %-34s %s" % (host.replace("https://", ""), login, cookies[:34], courses))
    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
