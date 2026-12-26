# -*- coding: utf-8 -*-
"""قراءة فقط: بيجاوب على سؤال واحد — إزاي تطبيق Qureo نفسه بينادي /api/study؟

بيطبع:
  1) رد تسجيل الدخول: الحالة والحقول اللي راجعة (القيم متشالة) — هل فيه access_token؟
  2) أسماء الكوكيز اللي الدخول بيحطها (القيم متشالة).
  3) محاولات GET على /api/study/students/courses بترويسات مختلفة — أنهي واحدة بترجّع JSON.
  4) مقتطفات من كود التطبيق نفسه (app.*.js) حوالين Authorization / Bearer / credentials /
     X-Requested-With / /api/study — عشان نشوف الطلب الحقيقي.

مش بيكتب أي حاجة، ومش بيحل أي فصل، وكل الطلبات GET أو تسجيل دخول عادي.
التشغيل:
    cd ~/tool && python probe_api.py
"""
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bot_store
import qureo_solver

BASE = qureo_solver.BASE
LOGIN = qureo_solver.TP_LOGIN
COURSES = "/api/study/students/courses"
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Mobile Safari/537.36")
TOKEN_HINTS = ("token", "access", "bearer", "jwt", "session")


def mask(v):
    v = str(v or "")
    if len(v) <= 6:
        return "*" * len(v)
    return v[:3] + "*" * (len(v) - 6) + v[-3:]


def show(title, text=""):
    print("\n" + "=" * 62)
    print(title)
    print("=" * 62)
    if text:
        print(text)


def req(opener, url, method="GET", body=None, headers=None):
    data = None
    if body is not None:
        data = body.encode("utf-8") if isinstance(body, str) else body
    r = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    try:
        with opener.open(r, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, resp.headers.get("Content-Type", ""), raw
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            raw = ""
        return e.code, (e.headers.get("Content-Type", "") if e.headers else ""), raw
    except Exception as e:
        return 0, "", "فشل: %s: %s" % (type(e).__name__, e)


def kind(ct, body):
    head = (body or "").strip()[:1]
    if head in ("{", "["):
        return "JSON"
    if "html" in (ct or "").lower() or "<!doctype" in (body or "")[:200].lower():
        return "HTML (صفحة التطبيق)"
    return "غير معروف"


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


def scrub_body(obj, secrets):
    """يشيل القيم الطويلة/السرية، ويسيب أسماء الحقول."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                out[k] = scrub_body(v, secrets)
            elif isinstance(v, str):
                out[k] = (mask(v) if len(v) > 12 or any(h in str(k).lower() for h in TOKEN_HINTS)
                          else v)
            else:
                out[k] = v
        return out
    if isinstance(obj, list):
        return [scrub_body(x, secrets) for x in obj[:3]]
    return obj


def windows(text, needle, n=2, pad=300):
    out = []
    low = text.lower()
    nd = needle.lower()
    start = 0
    while len(out) < n:
        i = low.find(nd, start)
        if i < 0:
            break
        a = max(0, i - pad)
        b = min(len(text), i + pad)
        out.append("…" + text[a:b].replace("\n", " ") + "…")
        start = i + len(nd)
    return out


def main():
    rec, uid = pick_user()
    if not rec:
        print("مفيش حساب محفوظ في البوت.")
        return 2
    code, password = rec.get("code"), rec.get("password")
    secrets = [code, password]
    print("الحساب: %s (uid %s)" % (mask(code), uid))

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", UA)]

    # 1) نفس نداء الدخول اللي الأداة بتعمله — عشان نشوف الرد نفسه
    st, ct, body = req(opener, LOGIN, "POST",
                       json.dumps({"student_id": code, "password": password}),
                       {"Content-Type": "application/json", "Accept": "application/json"})
    tok = {}
    try:
        j = json.loads(body)
    except Exception:
        j = None
    if isinstance(j, dict):
        show("1) رد تسجيل الدخول — HTTP %s · %s — الحقول (القيم متشالة)" % (st, ct),
             json.dumps(scrub_body(j, secrets), ensure_ascii=False, indent=1)[:1500])
        for k, v in j.items():
            if isinstance(v, str) and any(h in str(k).lower() for h in TOKEN_HINTS):
                tok[k] = v
        print("\nحقول بتشبه التوكن: %s" % (", ".join(tok.keys()) or "(مفيش)"))
    else:
        raw = re.sub(r"[A-Za-z0-9_\-\.]{40,}", lambda m: mask(m.group(0)), body or "")
        show("1) رد تسجيل الدخول — HTTP %s · %s (مش JSON)" % (st, ct), raw[:1200])

    # 2) أسماء الكوكيز بعد الدخول
    names = []
    for c in jar:
        names.append(c.name + (" (بتشبه توكن)" if any(h in c.name.lower() for h in TOKEN_HINTS) else ""))
    show("2) الكوكيز اللي الدخول حطها (الأسماء بس)", "\n".join(names) or "(مفيش)")

    # 3) نفس المسار بترويسات مختلفة — مين اللي بيرجّع JSON؟
    idtok = ""
    for c in jar:
        if c.name == "egy_student_id_token":
            idtok = c.value
    access = ""
    for k in ("access_token", "accessToken", "token", "id_token"):
        if isinstance(tok.get(k), str):
            access = tok[k]
            break
    variants = [
        ("زي ما الأداة بتعمل دلوقتي", {}),
        ("Accept: application/json", {"Accept": "application/json"}),
        ("X-Requested-With", {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}),
    ]
    if access:
        variants.append(("Authorization: Bearer <توكن الدخول>",
                         {"Authorization": "Bearer " + access, "Accept": "application/json"}))
    if idtok:
        variants.append(("Authorization: Bearer <كوكي الهوية>",
                         {"Authorization": "Bearer " + idtok, "Accept": "application/json"}))
    lines = []
    for label, hdrs in variants:
        st, ct, body = req(opener, BASE + COURSES, "GET", None, hdrs)
        lines.append("%-38s HTTP %-4s %-22s %-8s %s"
                     % (label, st, (ct or "")[:22], kind(ct, body), (body or "")[:100].replace("\n", " ")))
    show("3) GET %s بترويسات مختلفة" % COURSES, "\n".join(lines))

    # 4) كود التطبيق نفسه
    st, ct, shell = req(opener, BASE + "/", "GET", None, {"Accept": "text/html"})
    scripts = []
    low = shell or ""
    pos = 0
    while True:
        i = low.find('src="', pos)
        if i < 0:
            break
        j = low.find('"', i + 5)
        src = low[i + 5:j]
        if src.endswith(".js"):
            scripts.append(src)
        pos = j + 1
    show("4) ملفات التطبيق (%d)" % len(scripts), "\n".join(scripts) or "(مفيش)")

    app_js = [s for s in scripts if "/app." in s]
    targets = app_js or scripts
    for src in targets[:1]:
        url = src if src.startswith("http") else BASE + src
        st, ct, js = req(opener, url, "GET", None, {"Accept": "*/*"})
        show("4ب) %s — HTTP %s · %d حرف" % (src, st, len(js or "")))
        if st != 200 or not js:
            continue
        for needle in ("Authorization", "Bearer", "credentials", "X-Requested-With", "/api/study"):
            hits = windows(js, needle, n=2, pad=280)
            print("\n--- %s (%d) ---" % (needle, len(hits)))
            for h in hits:
                print(h)
    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
