# -*- coding: utf-8 -*-
"""قراءة فقط: بيجرّب كل أشكال الطلب على me-tp ويقول شكل واحد بس — أنهي واحد بيرد JSON.

المخرجات: سطر لكل شكل (الحالة + JSON/HTML)، وبعده «الخلاصة»: الشكل اللي نجح،
أو سطر واحد بيقول إيه الناقص لو مفيش حاجة نجحت.

مش بيكتب أي حاجة، ومش بيحل أي فصل. تسجيل دخول واحد أو اتنين، والباقي GET.
التشغيل:
    cd ~/tool && python probe_auth.py
"""
import copy
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store

HOST = "https://me-tp.qureo.education"
LOGIN_PATH = "/oauth2/password-login"
COURSES = "/api/study/students/courses"
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Mobile Safari/537.36")
ACCESS_COOKIE = "egy_student_access_token"
ID_COOKIE = "egy_student_id_token"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def mask(v):
    v = str(v or "")
    if len(v) <= 8:
        return "*" * len(v)
    return v[:4] + "*" * (len(v) - 8) + v[-4:]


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
            return {"status": resp.status, "ct": resp.headers.get("Content-Type", ""),
                    "body": resp.read().decode("utf-8", "replace"),
                    "loc": resp.headers.get("Location", "") or ""}
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        return {"status": e.code, "ct": (e.headers.get("Content-Type", "") if e.headers else ""),
                "body": raw, "loc": (e.headers.get("Location", "") if e.headers else "") or ""}
    except Exception as e:
        return {"status": 0, "ct": "", "body": "فشل: %s: %s" % (type(e).__name__, e), "loc": ""}


def opener_for(jar):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect())
    op.addheaders = [("User-Agent", UA), ("Origin", HOST), ("Referer", HOST + "/")]
    return op


def copy_jar(src):
    jar = http.cookiejar.CookieJar()
    for c in src:
        jar.set_cookie(copy.copy(c))
    return jar


def cookie_val(jar, name):
    for c in jar:
        if c.name == name:
            return c.value
    return ""


def cookie_header(jar, url):
    r = urllib.request.Request(url)
    jar.add_cookie_header(r)
    return r.get_header("Cookie") or ""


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


def login(op, code, password):
    return req(op, HOST + LOGIN_PATH, "POST",
               json.dumps({"student_id": code, "password": password}),
               {"Content-Type": "application/json", "Accept": "application/json"})


def main():
    rec, uid = pick_user()
    if not rec:
        print("مفيش حساب محفوظ في البوت.")
        return 2
    code, password = rec.get("code"), rec.get("password")
    print("الحساب: %s — %s" % (mask(code), HOST))

    base = http.cookiejar.CookieJar()
    op = opener_for(base)
    lg = login(op, code, password)
    print("الدخول: HTTP %s%s · كوكيز: %s"
          % (lg["status"], (" → " + lg["loc"]) if lg["loc"] else "",
             ", ".join(c.name for c in base) or "مفيش"))
    if not len(list(base)):
        print("\nالخلاصة: الدخول نفسه مش بيحط أي كوكي — مفيش جلسة تتجرب أصلًا.")
        return 1

    access = cookie_val(base, ACCESS_COOKIE)
    idtok = cookie_val(base, ID_COOKIE)
    api_url = HOST + COURSES
    results = []

    def run(label, jar, headers=None, pre=None):
        opx = opener_for(jar)
        if pre:
            pre(opx)
        r = req(opx, api_url, headers=headers or {})
        results.append((label, r))
        return r

    run("1) كوكيز بس", copy_jar(base))
    run("2) + Accept: json", copy_jar(base), {"Accept": "application/json"})
    run("3) + X-Requested-With", copy_jar(base),
        {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
    run("4) + Referer/Origin", copy_jar(base),
        {"Referer": HOST + "/", "Origin": HOST, "Accept": "application/json"})
    if access:
        run("5) Bearer access_token", copy_jar(base),
            {"Authorization": "Bearer " + access, "Accept": "application/json"})
    if idtok:
        run("6) Bearer id_token", copy_jar(base),
            {"Authorization": "Bearer " + idtok, "Accept": "application/json"})

    def visit_shell(opx):
        req(opx, HOST + "/", headers={"Accept": "text/html"})

    run("7) بعد زيارة الصفحة", copy_jar(base), {"Accept": "application/json"}, pre=visit_shell)

    first = results[0][1] if results else {"loc": ""}
    if first.get("loc"):
        target = urllib.parse.urljoin(api_url, first["loc"])

        def visit_loc(opx):
            req(opx, target, headers={"Accept": "text/html"})
        run("8) بعد زيارة التحويل", copy_jar(base), {"Accept": "application/json"}, pre=visit_loc)

    # 9) زي المتصفح: دخول → تتبع التحويل → المسار
    jar9 = http.cookiejar.CookieJar()
    op9 = opener_for(jar9)
    lg9 = login(op9, code, password)
    if lg9["loc"]:
        req(op9, urllib.parse.urljoin(HOST + "/", lg9["loc"]), headers={"Accept": "text/html"})
    r9 = req(op9, api_url, headers={"Accept": "application/json"})
    results.append(("9) زي المتصفح (تبعنا التحويل)", r9))

    print("\n" + "-" * 62)
    for label, r in results:
        print("%-32s HTTP %-4s %-5s %s" % (label, r["status"], kind(r["ct"], r["body"]),
                                           ("→ " + r["loc"]) if r["loc"] else ""))
    print("-" * 62)

    winner = None
    for label, r in results:
        if kind(r["ct"], r["body"]) == "JSON":
            winner = (label, r)
            break

    print("\nالخلاصة:")
    if winner:
        label, r = winner
        print("  الشكل اللي بيرد JSON: %s — HTTP %s" % (label, r["status"]))
        print("  أول 160 حرف: %s" % (r["body"] or "")[:160].replace("\n", " "))
    else:
        sent = cookie_header(base, api_url)
        statuses = [r["status"] for _l, r in results]
        if not sent:
            print("  مفيش أي شكل رجّع JSON — والكوكيز نفسها مش بتتبعت للمسار "
                  "(الدومين/المسار/secure في الجرة مش مطابقين).")
        elif all(s in (301, 302, 303, 307, 308) for s in statuses):
            loc = results[0][1].get("loc") or "(مفيش مكان تحويل)"
            print("  مفيش أي شكل رجّع JSON — كلها تحويل (%s) وكل مرة لنفس المكان. "
                  "يعني السيرفر مش قابض الجلسة: التوكن اللي في الكوكيز مرفوض." % loc)
        elif any(s in (401, 403) for s in statuses):
            print("  مفيش أي شكل رجّع JSON — السيرفر بيرد رفض (401/403): الجلسة مرفوضة.")
        else:
            print("  مفيش أي شكل رجّع JSON — الحالات: %s. المسار مش بيرد بيانات بأي شكل من دول."
                  % ", ".join(str(s) for s in statuses))
    print("\n(النتايج فوق كلها من نفس الحساب؛ مفيش أي كتابة ولا حل.)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
