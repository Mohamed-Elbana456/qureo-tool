# -*- coding: utf-8 -*-
"""قراءة فقط: بيحمّل كل ملفات JS بتاعة تطبيق Qureo ويطبع كل العنوانين والمسارات جواها.

لكل ملف:
  • كل عنوان http(s) فيه — من غير تكرار، بترتيب ظهوره.
  • كل مرة يظهر فيها "/api" و "/oauth2" — مع 120 حرف حوالين كل واحدة.
  • كل مرة يظهر فيها "qureo.education" و "qureo.jp" و "baseURL" و "apiUrl" و "origin".
  • عدد كل نمط بالكامل — عشان نعرف إذا كان فيه أكتر من اللي اتطبع.

مفيش تسجيل دخول ومفيش أي بيانات حساب: بيطلب صفحة التطبيق وملفات الـ JS بس (GET).
التشغيل:
    cd ~/tool && python probe_dump.py
"""
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qureo_solver

BASE = qureo_solver.BASE
UA = ("Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Mobile Safari/537.36")
PAD = 120
MAX_PER_PATTERN = 40
TOTAL_BUDGET = 15000          # حد طول الناتج كله (حروف)
PATTERNS = ["/api", "/oauth2", "qureo.education", "qureo.jp", "baseURL", "apiUrl", "origin"]
FILE_BUDGET = 3400


def get(url, accept="*/*"):
    r = urllib.request.Request(url, method="GET")
    r.add_header("User-Agent", UA)
    r.add_header("Accept", accept)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, (e.headers.get("Content-Type", "") if e.headers else ""), body
    except Exception as e:
        return 0, "", "فشل: %s: %s" % (type(e).__name__, e)


def urls_in(text):
    out, seen = [], set()
    for m in re.finditer(r"https?://[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", text or ""):
        u = m.group(0).rstrip(".,;\"')]")
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def contexts(text, needle, limit=MAX_PER_PATTERN, pad=PAD):
    out, low, nd, start = [], (text or "").lower(), needle.lower(), 0
    while len(out) < limit:
        i = low.find(nd, start)
        if i < 0:
            break
        out.append("…" + text[max(0, i - pad):i + pad].replace("\n", " ").replace("\t", " ") + "…")
        start = i + len(nd)
    return out


def count(text, needle):
    return (text or "").lower().count(needle.lower())


CAPS = {"/api": 6, "/oauth2": 6, "qureo.education": 2, "qureo.jp": 2,
        "baseURL": 2, "apiUrl": 2, "origin": 2}
TOTAL_BUDGET = 11000
FILE_BUDGET = 3000


def main():
    st, ct, shell = get(BASE + "/", "text/html")
    print("صفحة التطبيق: HTTP %s · %s · %d حرف" % (st, ct, len(shell or "")))
    if st != 200 or not shell:
        print("مقدرتش أقرا صفحة التطبيق — مش هينفع أكمل.")
        return 2
    scripts = re.findall(r'src="([^"]+\.js)"', shell)
    if not scripts:
        print("مفيش ملفات JS في الصفحة.")
        return 2
    print("ملفات التطبيق: %d" % len(scripts))

    loaded = []
    for src in scripts:
        url = src if src.startswith("http") else BASE + src
        stx, ctx, js = get(url)
        loaded.append((src, stx, ctx, js or ""))
    # الأهم الأول: app ثم vendor ثم الباقي — عشان لو الناتج طال، المهم يبان
    def rank(item):
        src = item[0]
        return (0 if "/app." in src else 1 if "/vendor." in src else 2, src)
    loaded.sort(key=rank)

    union, seen = [], set()
    for src, stx, ctx, js in loaded:
        for u in urls_in(js):
            if u not in seen:
                seen.add(u)
                union.append(u)
    print("\n" + "=" * 62)
    print("كل العنوانين المطلقة في كل الملفات (%d)" % len(union))
    print("=" * 62)
    for x in union[:MAX_PER_PATTERN]:
        print("  " + x)
    if len(union) > MAX_PER_PATTERN:
        print("  … و %d عنوان كمان (مطبعناش)" % (len(union) - MAX_PER_PATTERN))
    print("(المقتطفات محدودة العدد عشان الرسالة تعدّي — الأعداد الكاملة في الملخص في الآخر)")

    spent = 0
    summary = []
    for src, stx, ctx, js in loaded:
        head = "\n" + "=" * 62 + "\n%s\nHTTP %s · %s · %d حرف\n" % (src, stx, ctx, len(js)) + "=" * 62
        print(head)
        spent += len(head)
        if stx != 200 or not js:
            print("(مقدرتش أحمّل الملف)")
            continue

        file_spent = 0
        print("\n— عنوانين الملف: %d (كلها فوق في القايمة المجمّعة) —" % len(urls_in(js)))

        counts = {}
        for pat in PATTERNS:
            n = count(js, pat)
            counts[pat] = n
            if n == 0:
                print("\n— %s: 0 —" % pat)
                continue
            cap = CAPS.get(pat, 6)
            if spent + file_spent >= TOTAL_BUDGET or file_spent >= FILE_BUDGET:
                print("\n— %s: %d مرة (المقتطفات اتقصّت عشان الطول) —" % (pat, n))
                continue
            hits = contexts(js, pat, limit=cap)
            print("\n— %s: %d مرة —" % (pat, n))
            for h in hits:
                print("  " + h)
                file_spent += len(h) + 3
            if n > len(hits):
                print("  … و %d مرة كمان (مطبعناش)" % (n - len(hits)))
        spent += file_spent
        summary.append((src, counts, len(js)))

    print("\n" + "=" * 62)
    print("ملخص الأعداد لكل ملف")
    print("=" * 62)
    for src, counts, n in summary:
        print("%-52s %7d حرف" % (src, n))
        print("   " + " · ".join("%s=%d" % (p, counts.get(p, 0)) for p in PATTERNS))
    print("\nخلص. ابعت الناتج كله زي ما هو.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
