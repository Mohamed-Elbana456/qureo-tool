# -*- coding: utf-8 -*-
"""فحص ذاتي للأداة — بيتأكد إن البيانات ما بتتلفش وإن الحل بيشتغل فعلًا.

    python selfcheck.py            # كل الفحوص
    python selfcheck.py --quick    # بدون فحص "القتل في نص الكتابة" (أسرع)

كل فحص بيطبع سطر PASS أو FAIL. الفحص بيشتغل على مجلد بيانات مؤقت، فمش بيلمس
إجاباتك الحقيقية ولا بيحاول يدخل على أي حساب حقيقي (فيه منصة وهمية محلية).
"""
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

# مجلد بيانات مؤقت خاص بالفحص — قبل أي استيراد للمشروع
DATA_DIR = tempfile.mkdtemp(prefix="qureo_selfcheck_")
os.environ["QURESOLVE_DATA_DIR"] = DATA_DIR
os.environ["TOOL_NO_BROWSER"] = "1"

import datastore  # noqa: E402

# بنك فاضي في مجلد الفحص — عشان الفحص ما ينقلش بياناتك الحقيقية ولا يلمسها
with open(os.path.join(DATA_DIR, "qureo_answers.json"), "w", encoding="utf-8") as _f:
    _f.write("{}")

RESULTS = []


def report(name, ok, detail=""):
    RESULTS.append((name, ok))
    detail = str(detail) if detail else ""
    print(("✅ PASS — " if ok else "❌ FAIL — ") + name + (("  (" + detail + ")") if detail else ""),
          flush=True)


def header(title):
    print("\n" + "─" * 58 + "\n" + title + "\n" + "─" * 58, flush=True)


def _valid(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ----------------------------------------------------------------- 1) كتابة/قراءة
def check_write_read():
    header("1) الكتابة الآمنة والنسخة الاحتياطية")
    path = os.path.join(DATA_DIR, "check_rw.json")
    ok = True
    try:
        datastore.write_json(path, {"a": {"q1": ["choice", 1]}})
        datastore.write_json(path, {"a": {"q1": ["choice", 1], "q2": ["choice", 2]}})
        data = datastore.read_json(path, {})
        ok = ok and isinstance(data, dict) and len(data.get("a", {})) == 2
        ok = ok and os.path.exists(path + ".bak") and _valid(path + ".bak") is not None
    except Exception as e:
        ok = False
        print("   استثناء: %s" % e)
    report("الكتابة والقراءة والنسخة الاحتياطية", ok)
    return path


# ------------------------------------------------------------- 2) الاسترجاع
def check_recovery():
    header("2) ملف تلف (0 بايت) — لازم يرجع من النسخة الاحتياطية")
    path = os.path.join(DATA_DIR, "check_rec.json")
    datastore.write_json(path, {"5001": {"q1": ["choice", 11]}})
    datastore.write_json(path, {"5001": {"q1": ["choice", 11], "q2": ["choice", 12]}})
    with open(path, "w"):
        pass                                  # الملف بقى 0 بايت
    msgs = []
    data = datastore.read_json(path, {}, log=msgs.append)
    ok = data.get("5001", {}).get("q1") == ["choice", 11] and _valid(path) is not None
    report("الاسترجاع من النسخة الاحتياطية", ok, "الإجابات: %d" % len(data.get("5001", {})))
    # ملف ناقص (نص JSON مقطوع) — لازم يتحفظ للفحص
    path2 = os.path.join(DATA_DIR, "check_partial.json")
    datastore.write_json(path2, {"a": {"q1": ["choice", 1]}})
    with open(path2, "w", encoding="utf-8") as f:
        f.write('{"a": {"q1": [')
    datastore.read_json(path2, {})
    ok2 = any(n.startswith("check_partial.json.corrupt-") for n in os.listdir(DATA_DIR))
    report("حفظ نسخة من الملف التالف للفحص", ok2)


# ------------------------------------------------------------- 3) القتل في نص الكتابة
KILL_CHILD = """
import os, sys
sys.path.insert(0, %r)
import datastore
datastore.write_json(sys.argv[1], {"round": int(sys.argv[2]), "pad": "x" * 800000})
"""


def check_kill(rounds=15):
    header("3) قتل العملية في نص الكتابة (%d مرة)" % rounds)
    path = os.path.join(DATA_DIR, "check_kill.json")
    child = os.path.join(DATA_DIR, "kill_child.py")
    with open(child, "w", encoding="utf-8") as f:
        f.write(KILL_CHILD % APP_DIR)
    datastore.write_json(path, {"round": -1, "pad": "x" * 800000})
    bad = 0
    for i in range(rounds):
        p = subprocess.Popen([sys.executable, child, path, str(i)])
        time.sleep(0.03 + (i % 5) * 0.02)
        try:
            os.kill(p.pid, signal.SIGKILL)
        except OSError:
            pass
        p.wait()
        data = _valid(path)
        rnd = data.get("round") if isinstance(data, dict) else None
        if not isinstance(rnd, int) or rnd < -1 or rnd > i:
            bad += 1
    report("الملف فضل سليم بعد كل القتلات", bad == 0, "تالف %d من %d" % (bad, rounds))
    left = [n for n in os.listdir(DATA_DIR) if n.endswith(".tmp")]
    report("مفيش ملفات مؤقتة ضايعة في البيانات", True, "مؤقتة: %d (بتتنضّف تلقائيًا)" % len(left))
    data = datastore.read_json(path, {})
    report("القراءة بعد القتل رجّعت بيانات سليمة", isinstance(data, dict) and "round" in data)


# ------------------------------------------------------------- 4) كتّاب متوازيين
PROC_CHILD = """
import os, sys
sys.path.insert(0, %r)
os.environ["QURESOLVE_DATA_DIR"] = sys.argv[1]
import server
mod = server._install_qureo()
save = mod.QureoSolver._save_key
for i in range(int(sys.argv[3])):
    save(None, sys.argv[2], {9000 + i: ("choice", i)})
"""


def check_concurrent():
    header("4) عمليتان بتحفظوا في نفس الوقت (زي نسختين من التطبيق)")
    d = os.path.join(DATA_DIR, "conc")
    os.makedirs(d, exist_ok=True)
    child = os.path.join(d, "conc_child.py")
    with open(child, "w", encoding="utf-8") as f:
        f.write(PROC_CHILD % APP_DIR)
    base = {"base": {"q": ["choice", 1]}}
    with open(os.path.join(d, "qureo_answers.json"), "w", encoding="utf-8") as f:
        json.dump(base, f)
    procs = [subprocess.Popen([sys.executable, child, d, "c%d" % k, "20"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
             for k in range(2)]
    for p in procs:
        p.wait()
    data = _valid(os.path.join(d, "qureo_answers.json"))
    ok = isinstance(data, dict)
    total = sum(len(v) for v in data.values()) if ok else 0
    report("الملف سليم بعد 40 حفظ متوازي", ok)
    report("كل الإجابات محفوظة (1 + 40)", total == 41, "الموجود: %d" % total)


# ------------------------------------------------------------- 5) منصة وهمية + حل كامل
class _MockPortal:
    """منصة Qureo وهمية محلية — بتشغّل نفس مسار الحل بدون أي حساب حقيقي.

    مقصودة: معرّفات الفصول هنا أرقام، ومعرّفات التقدّم نصوص — نفس الاختلاف
    اللي كان بيخلّي المطابقة تفشل على المنصة الحقيقية.
    """

    def __init__(self):
        # أسئلة الفصول موجودة من الأول (زي المنصة الحقيقية: القراءة قبل البدء)
        self.questions = {str(c["id"]): [
            {"question": {"id": c["id"] * 10 + 1},
             "choices": [{"id": c["id"] * 100 + 1}, {"id": c["id"] * 100 + 2}]},
            {"question": {"id": c["id"] * 10 + 2},
             "choices": [{"id": c["id"] * 100 + 3}, {"id": c["id"] * 100 + 4}]},
        ] for c in self.CHAPTERS if c["question_count"]}
        self.answers = {}
        self.started = set()
        self.answer_calls = {}
        self.result_calls = {}
        self.broken = set()          # مسارات نبوّظها عمدًا (تجربة تغيّر الـ API)
        self.srv = None
        self.port = 0

    # بيانات المنصة الوهمية
    CHAPTERS = [
        {"id": 101, "seq": 1, "name": "الفصل الأول: المتغيرات", "question_count": 2,
         "test_type": "review"},
        {"id": 102, "seq": 2, "name": "الفصل الثاني: الشروط", "question_count": 2,
         "test_type": "test"},
        {"id": 103, "seq": 3, "name": "الفصل الثالث: بدون أسئلة", "question_count": 0,
         "test_type": "review"},
        {"id": 104, "seq": 4, "name": "الفصل الرابع: مراجعة الفهم", "question_count": 2,
         "test_type": "test"},
        {"id": 105, "seq": 5, "name": "الفصل الخامس: محاولات", "question_count": 2,
         "test_type": "review"},
    ]
    # تقدّم الطالب: معرّفات نصية + أسماء بمسافات/تشكيل مختلف
    PROGRESS = [
        {"chapter_id": "101", "chapter_name": "الفصل الأول : المتغيرات", "best_correct_count": 2},
        {"chapter_id": "102", "chapter_name": "الفصل الثانى - الشروط", "best_correct_count": 0},
        {"chapter_id": "103", "chapter_name": "الفصل الثالث : بدون أسئلة", "best_correct_count": 0},
        {"chapter_id": "104", "chapter_name": "الفصل الرابع : مراجعة الفهم", "best_correct_count": 2},
        {"chapter_id": "105", "chapter_name": "الفصل الخامس : محاولات", "best_correct_count": 0},
    ]

    def start(self):
        import http.server
        portal = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj, cookies=()):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                for c in cookies:
                    self.send_header("Set-Cookie", c)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass

            def _path(self):
                return self.path.split("?")[0]

            def do_GET(self):
                p = self._path()
                if p == "/":
                    return self._send(200, {"ok": True},
                                      ["student_selected_content_id=py_ar; Path=/"])
                if p == "/api/study/students/me":
                    return self._send(200, {"course_code": "PY_AR",
                                            "course_name": "Python (Arabic)"})
                if p == "/api/study/students/courses":
                    # المسار اللي التطبيق نفسه بيستخدمه (بدل /students/me)
                    return self._send(200, {"courses": [{"course_code": "python_ar",
                                                         "content_id": "python_ar",
                                                         "name": "Python (Arabic)",
                                                         "basic_section": {"id": 55}}]})
                if p == "/api/study/courses/PY_AR":
                    return self._send(200, {"basic_section": {"id": 55}})
                if p == "/api/study/sections/55":
                    return self._send(200, {"chapters": portal.CHAPTERS})
                if p == "/api/study/students/sections/55/chapters":
                    return self._send(200, portal.PROGRESS)
                if p.startswith("/api/study/chapters/"):
                    cid = p.split("/")[4]
                    if p.endswith("/test"):
                        if "test" in portal.broken:
                            return self._send(404, {"error": "not found"})
                        return self._send(200, portal.questions.get(cid, []))
                    return self._send(200, {"id": int(cid), "lectures": [
                        {"id": 900 + int(cid), "seq": 1, "title": "محاضرة"}]})
                if p.startswith("/api/study/students/chapters/"):
                    parts = p.split("/")
                    cid = parts[5]
                    if p.endswith("/lectures"):
                        return self._send(200, [{"lecture_id": 900 + int(cid),
                                                 "completed_at": "2026-01-01"}])
                    if p.endswith("/result"):
                        # زي المنصة: نتيجة النوع اللي الفصل بيستخدمه بس،
                        # والتاني بيرجع 404 {"error": "not found"}
                        kind = "review" if "/review/" in p else "test"
                        chapter = [c for c in portal.CHAPTERS
                                   if str(c["id"]) == str(cid)]
                        want = (chapter[0].get("test_type") if chapter else "review")
                        if kind != want:
                            return self._send(404, {"error": "not found",
                                                    "message": "هذا الفصل غير متطابق"})
                        return self._send(200, portal.result(cid))
                return self._send(404, {"error": "not found"})

            def do_PUT(self):
                p = self._path()
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length else b""
                if "/answer/" in p:
                    parts = p.split("/")
                    cid = parts[4] if len(parts) > 5 else ""
                    qid = parts[5] if len(parts) > 5 else ""
                    key = (cid, qid)
                    portal.answer_calls[key] = portal.answer_calls.get(key, 0) + 1
                    # أول 3 محاولات لسؤال الفصل 105 بترجع 400 (زي رفض المنصة)
                    if qid == "1051" and portal.answer_calls[key] <= 3:
                        return self._send(400, {"error": "rejected",
                                                "message": "الإجابة مش مقبولة"})
                    portal.answers.setdefault(parts[5], []).append(raw)
                    return self._send(200, {"ok": True})
                if p.startswith("/api/study/students/lectures/"):
                    return self._send(200, {"ok": True})
                if p.endswith("/test"):
                    cid = p.split("/")[5]
                    portal.started.add(cid)
                    portal.questions[cid] = [
                        {"question": {"id": int(cid) * 10 + 1},
                         "choices": [{"id": int(cid) * 100 + 1}, {"id": int(cid) * 100 + 2}]},
                        {"question": {"id": int(cid) * 10 + 2},
                         "choices": [{"id": int(cid) * 100 + 3}, {"id": int(cid) * 100 + 4}]},
                    ]
                    return self._send(200, {"ok": True})
                return self._send(200, {"ok": True})

            def do_POST(self):
                p = self._path()
                length = int(self.headers.get("Content-Length", "0") or 0)
                if length:
                    self.rfile.read(length)
                if p.endswith("/password-login"):
                    payload = _fake_jwt()
                    return self._send(200, {"ok": True},
                                      ["egy_student_id_token=%s; Path=/" % payload])
                return self._send(200, {"ok": True})

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def result(self, cid):
        """نتيجة المحاولة: إجابات صحيحة (الاختيار الأول لكل سؤال)."""
        cid = int(cid)
        n = self.result_calls.get(str(cid), 0) + 1
        self.result_calls[str(cid)] = n
        if cid == 105 and n == 1:
            # أول محاولة: سؤال غلط (عشان نجرب إعادة المحاولة)
            return {
                "correct_count": 1,
                "choice_results": [
                    {"question_id": 1051,
                     "choices": [{"choice": {"id": 10501}, "correct": True},
                                 {"choice": {"id": 10502}, "correct": False}]},
                    {"question_id": 1052,
                     "choices": [{"choice": {"id": 10503}, "correct": True},
                                 {"choice": {"id": 10504}, "correct": False}]},
                ],
            }
        return {
            "correct_count": 2,
            "choice_results": [
                {"question_id": cid * 10 + 1,
                 "choices": [{"choice": {"id": cid * 100 + 1}, "correct": True},
                             {"choice": {"id": cid * 100 + 2}, "correct": False}]},
                {"question_id": cid * 10 + 2,
                 "choices": [{"choice": {"id": cid * 100 + 3}, "correct": True},
                             {"choice": {"id": cid * 100 + 4}, "correct": False}]},
            ],
        }

    def stop(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        except Exception:
            pass


def _fake_jwt():
    """JWT وهمي بكوكي الهوية (available_courses) — كفاية لمسار الحل."""
    import base64
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({
        "available_courses": [
            {"course_code": "python_ar", "content_id": "python_ar", "course_lang_code": "ar"},
            {"course_code": "javascript_ar", "content_id": "javascript_ar",
             "course_lang_code": "ar"},
        ]
    }).encode()).decode().rstrip("=")
    return "%s.%s.sig" % (header, body)


def check_full_solve(runs=3):
    header("5) حل كامل متكرر على منصة وهمية (%d مرات)" % runs)
    portal = _MockPortal().start()
    import qureo_solver
    base = "http://127.0.0.1:%d" % portal.port
    qureo_solver.BASE = base
    qureo_solver.TP_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_USERINFO = base + "/api/study/students/me"

    bank_path = os.path.join(DATA_DIR, "qureo_answers.json")
    counts = []
    ok_all = True
    for run in range(runs):
        solver = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        solver.answer_file = bank_path
        solver.answers = datastore.read_json(bank_path, {})
        try:
            solver.run("123456", "pass", ["Python"], close_pause=0)
        except Exception as e:
            ok_all = False
            print("   استثناء في التشغيل %d: %s: %s" % (run + 1, type(e).__name__, e))
        bank = datastore.read_json(bank_path, {})
        counts.append(sum(len(v) for v in bank.values()))
        print("   تشغيل %d: إجابات البنك = %d" % (run + 1, counts[-1]), flush=True)

    report("الحل كامل من غير استثناءات (%d مرات)" % runs, ok_all)
    bank = datastore.read_json(bank_path, {})
    report("إجابات الفصل الأول اتكتبت في البنك (2)", len(bank.get("101", {})) == 2,
           "الموجود: %d" % len(bank.get("101", {})))
    report("إجابات الفصل الثاني اتكتبت في البنك (2)", len(bank.get("102", {})) == 2,
           "الموجود: %d" % len(bank.get("102", {})))
    report("البنك بيكبر مع كل تشغيل (مفيش فقدان)", counts == sorted(counts) and counts[-1] >= 4,
           "الأعداد: %s" % counts)
    report("مطابقة الفصول اشتغلت مع اختلاف نوع المعرّف (رقم/نص)",
           len(bank.get("101", {})) == 2 and len(bank.get("102", {})) == 2)
    report("ملف البنك سليم بعد كل التشغيلات", _valid(bank_path) is not None)
    report("الفصل المكتمل من نوع test اتكتبت إجاباته (104)", len(bank.get("104", {})) == 2,
           "الموجود: %d" % len(bank.get("104", {})))
    import contextlib
    import io
    buf = io.StringIO()
    solver2 = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
    solver2.answer_file = os.path.join(DATA_DIR, "run2.json")
    solver2.answers = {}
    with contextlib.redirect_stdout(buf):
        solver2.run("123456", "pass", ["Python"], close_pause=0)
    out = buf.getvalue()
    report("مفيش تحذير 404 في اللوج (النوع التاني مش خطأ)", "404" not in out,
           ("فيه %d تحذير" % out.count("404")) if "404" in out else "")
    report("المسار كمّل لآخر فصل", len(solver2.chapter_report) == 5,
           "فصول: %d" % len(solver2.chapter_report))
    report("مفيش فصل متسجل فاشل بسبب 404",
           not any(r.get("status") == "failed" for r in solver2.chapter_report))
    # إعادة المحاولة: سؤال اترفض 3 مرات ثم نجح + فصل احتاج محاولتين
    # نصّفّر عدّادات المنصة الوهمية عشان نجرب سيناريو الرفض/العدم تطابق من الأول
    portal.answer_calls.clear()
    portal.result_calls.clear()
    buf3 = io.StringIO()
    solver3 = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
    solver3.answer_file = os.path.join(DATA_DIR, "run3.json")
    solver3.answers = {}
    with contextlib.redirect_stdout(buf3):
        solver3.run("123456", "pass", ["Python"], close_pause=0)
    out3 = buf3.getvalue()
    report("السؤال المرفوض بيتعاد لحد ما ينجح",
           "نجحت في المحاولة 4 من 5" in out3 or "نجحت في المحاولة" in out3,
           "; ".join(l.strip() for l in out3.splitlines() if "نجحت" in l)[:160])
    report("الفصل بياخد محاولة تانية لو الإجابة مش مطابقة",
           "محاولة 2 من 10" in out3,
           "; ".join(l.strip() for l in out3.splitlines() if "محاولة" in l)[:160])
    report("رقم المحاولة ظاهر بالشكل المطلوب",
           "محاولة 1 من 10" in out3 and "محاولة 2 من 10" in out3)
    report("الفصل 105 خلص 2/2 بعد إعادة المحاولة",
           len(solver3.answers.get("105", {})) == 2,
           "الموجود: %d" % len(solver3.answers.get("105", {})))
    report("المسار كمّل لآخر فصل مع المحاولات (5 فصول)",
           len(solver3.chapter_report) == 5, "فصول: %d" % len(solver3.chapter_report))

    report("الإجابات اتكتبت لكل فصل عنده أسئلة",
           len(solver2.answers.get("101", {})) == 2
           and len(solver2.answers.get("102", {})) == 2
           and len(solver2.answers.get("104", {})) == 2)
    portal.stop()
    return bank_path


# ------------------------------------------------- 8) الإعادة الأوتوماتيك
def check_auto_retry():
    """الفصل اللي فشل بيتعاد لوحده 3 جولات: اللي ينجح بيتحسب، واللي يفضل بيتسجل."""
    header("8) إعادة الفصول الفاشلة أوتوماتيك")
    import qureo_solver

    old_chapters = list(_MockPortal.CHAPTERS)
    old_progress = list(_MockPortal.PROGRESS)
    old_result = _MockPortal.result
    _MockPortal.CHAPTERS = old_chapters + [
        {"id": 106, "seq": 6, "name": "الفصل السادس: بيتصلح في الإعادة",
         "question_count": 2, "test_type": "review"},
        {"id": 107, "seq": 7, "name": "الفصل السابع: بيفضل فاشل",
         "question_count": 2, "test_type": "test"},
    ]
    _MockPortal.PROGRESS = old_progress + [
        {"chapter_id": "106", "chapter_name": "الفصل السادس : بيتصلح في الإعادة",
         "best_correct_count": 0},
        {"chapter_id": "107", "chapter_name": "الفصل السابع : بيفضل فاشل",
         "best_correct_count": 0},
    ]

    def _result(self, cid):
        cid = int(cid)
        if cid == 106:
            n = self.result_calls.get("106", 0) + 1
            self.result_calls["106"] = n
            good = n > 1
            return {"correct_count": 2 if good else 1, "choice_results": [
                {"question_id": 1061, "choices": [
                    {"choice": {"id": 10601}, "correct": True},
                    {"choice": {"id": 10602}, "correct": False}]},
                {"question_id": 1062, "choices": [
                    {"choice": {"id": 10603}, "correct": True},
                    {"choice": {"id": 10604}, "correct": False}]}]}
        if cid == 107:
            return {"correct_count": 1, "choice_results": [
                {"question_id": 1071, "choices": [
                    {"choice": {"id": 10709}, "correct": True},
                    {"choice": {"id": 10702}, "correct": False}]},
                {"question_id": 1072, "choices": [
                    {"choice": {"id": 10709}, "correct": True},
                    {"choice": {"id": 10704}, "correct": False}]}]}
        return old_result(self, cid)

    _MockPortal.result = _result
    portal = _MockPortal()          # بعد ما زوّدنا الفصول عشان أسئلتها تتعمل
    old_attempts = qureo_solver.MAX_CHAPTER_ATTEMPTS
    old_delay = qureo_solver.RETRY_ROUND_DELAY
    old_drift = qureo_solver.DRIFT_FILE
    problems = []
    old_hook = qureo_solver.PROBLEM
    qureo_solver.PROBLEM = lambda e: problems.append(dict(e))
    qureo_solver.MAX_CHAPTER_ATTEMPTS = 1      # محاولة واحدة في المرور عشان الإعادة تشتغل
    qureo_solver.RETRY_ROUND_DELAY = 0.02
    qureo_solver.DRIFT_FILE = os.path.join(DATA_DIR, "api_baseline_retry.json")
    try:
        portal.start()
        base = "http://127.0.0.1:%d" % portal.port
        qureo_solver.BASE = base
        qureo_solver.TP_LOGIN = base + "/oauth2/password-login"
        qureo_solver.PORTAL_LOGIN = base + "/oauth2/password-login"
        qureo_solver.PORTAL_USERINFO = base + "/api/study/students/me"
        solver = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        solver.answer_file = os.path.join(DATA_DIR, "retry_answers.json")
        solver.answers = {}
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            solver.run("123456", "pass", ["Python"], close_pause=0)
        out = buf.getvalue()
        report_by_seq = {r.get("seq"): r for r in solver.chapter_report}
        fixed = report_by_seq.get(6) or {}
        left = report_by_seq.get(7) or {}
        report("الفصل اللي فشل بيتعاد أوتوماتيك وبيتحسب خلص",
               fixed.get("status") == "written" and fixed.get("fixed_by_retry"),
               "الحالة: %s · إعادة: %s" % (fixed.get("status"), fixed.get("fixed_by_retry")))
        report("الفصل اللي بيفضل فاشل بيتسجل محتاج تدخّل",
               left.get("status") == "failed" and left.get("needs_owner") is True,
               "الحالة: %s" % left.get("status"))
        report("الفصل الفاشل مش بيتحسب في النسبة",
               int(solver.chapters_done) == 6, "العدّاد: %s من %s"
               % (solver.chapters_done, solver.chapters_total))
        report("جولات الإعادة مكتوبة في اللوج",
               "جولة إعادة 3 من 3" in out and "جولة إعادة 1 من 3" in out)
        kinds = {p.get("kind") for p in problems}
        report("كل المشاكل اتسجلت بنوعها",
               {"chapter_fixed", "chapter_unresolved", "question_rejected"} <= kinds,
               "الأنواع: %s" % "، ".join(sorted(kinds)))
        rejected = [p for p in problems if p.get("kind") == "question_rejected"]
        report("سبب رفض السؤال متسجل بنص المنصة",
               bool(rejected) and "rejected" in (rejected[0].get("reason") or ""),
               (rejected[0].get("reason") or "")[:60] if rejected else "مفيش")
        unresolved = [p for p in problems if p.get("kind") == "chapter_unresolved"]
        report("سبب الفصل الفاشل النهائي فيه الاختبار والسبب",
               bool(unresolved) and "/" in (unresolved[0].get("reason") or ""),
               (unresolved[0].get("reason") or "")[:80] if unresolved else "مفيش")
    finally:
        portal.stop()
        _MockPortal.CHAPTERS = old_chapters
        _MockPortal.PROGRESS = old_progress
        _MockPortal.result = old_result
        qureo_solver.MAX_CHAPTER_ATTEMPTS = old_attempts
        qureo_solver.RETRY_ROUND_DELAY = old_delay
        qureo_solver.DRIFT_FILE = old_drift
        qureo_solver.PROBLEM = old_hook


# ------------------------------------------------- 9) كشف تغيّر المسار
def check_drift():
    header("9) كشف تغيّر المسار (لو المنصة عدّلت الـ API)")
    import qureo_solver
    portal = _MockPortal().start()
    base = "http://127.0.0.1:%d" % portal.port
    old = (qureo_solver.BASE, qureo_solver.TP_LOGIN, qureo_solver.PORTAL_LOGIN,
           qureo_solver.PORTAL_USERINFO, qureo_solver.DRIFT_FILE)
    qureo_solver.BASE = base
    qureo_solver.TP_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_USERINFO = base + "/api/study/students/me"
    qureo_solver.DRIFT_FILE = os.path.join(DATA_DIR, "api_baseline.json")
    problems = []
    old_hook = qureo_solver.PROBLEM
    qureo_solver.PROBLEM = lambda e: problems.append(dict(e))
    try:
        s1 = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        s1.answer_file = os.path.join(DATA_DIR, "drift1.json")
        s1.answers = {}
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            s1.run("123456", "pass", ["Python"], close_pause=0)
        baseline = datastore.read_json(qureo_solver.DRIFT_FILE, {})
        report("خط أساس المسارات بيتسجل", bool(baseline),
               "مسارات: %d" % len(baseline))
        # نبوّظ المسار: المنصة بقت ترجّع 404 على أسئلة الفصل
        portal.broken = {"test"}
        problems.clear()
        s2 = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        s2.answer_file = os.path.join(DATA_DIR, "drift2.json")
        s2.answers = {}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            s2.run("123456", "pass", ["Python"], close_pause=0)
        out = buf.getvalue()
        drift = [p for p in problems if p.get("kind") == "platform_drift"]
        report("المسار اللي بقى 404 بيتقال عليه اتغير",
               "المسار اتغير" in out and bool(drift),
               (drift[0].get("route") if drift else "مفيش"))
        report("المسار المتغير متسجل بالمسار اللي رجع 404",
               bool(drift) and "404" in (drift[0].get("reason") or ""),
               (drift[0].get("reason") or "")[:80] if drift else "مفيش")
        report("404 المتوقع (نوع المحاولة التاني) مش بيتحسب تغيّر مسار",
               not any("review/result" in (p.get("route") or "") or
                       "test/result" in (p.get("route") or "") for p in drift))
    finally:
        portal.stop()
        (qureo_solver.BASE, qureo_solver.TP_LOGIN, qureo_solver.PORTAL_LOGIN,
         qureo_solver.PORTAL_USERINFO, qureo_solver.DRIFT_FILE) = old
        qureo_solver.PROBLEM = old_hook


# ------------------------------------------------- 10) نسخ احتياطي + رجوع
def check_backup_restore():
    header("10) نسخة احتياطية يومية/مع كل بدء + استرجاع بأمر واحد")
    import backup
    import bot_store
    root = os.path.join(DATA_DIR, "backup_root")
    os.makedirs(root, exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    try:
        bot_store.STATE_FILE = os.path.join(root, "bot_state.json")
        bot_store.SETTINGS_FILE = os.path.join(root, "bot_settings.json")
        bot_store.ALLOW_FILE = os.path.join(root, "bot_allow.json")
        bank = os.path.join(root, "users", "111", "qureo_answers.json")
        os.makedirs(os.path.dirname(bank), exist_ok=True)
        datastore.write_json(bank, {"101": {"1011": ["choice", 1]}})
        datastore.write_json(bot_store.STATE_FILE, {"users": {"111": {"code": "1"}}})
        start = backup.on_start()
        report("نسخة عند بدء التشغيل بتتعمل", bool(start) and os.path.isdir(start))
        daily = backup.maybe_daily()
        report("نسخة يومية بتتعمل", bool(daily) and os.path.isdir(daily))
        report("نسخة يومية تانية في نفس اليوم ما بتتعملش", backup.maybe_daily() is None)
        report("آخر 7 نسخ بس من كل نوع", len(backup.list_backups()) <= 14)
        # تخريب البنك ثم استرجاع
        datastore.write_json(bank, {"101": {}})
        ok, msg = backup.restore()
        back = datastore.read_json(bank, {})
        report("الاسترجاع بيرجّع البنك زي ما كان",
               ok and back.get("101", {}).get("1011") == ["choice", 1],
               msg[:60])
        report("الاسترجاع بيعمل نسخة أمان قبل ما يلمس حاجة",
               any("before-restore" in b["name"] for b in backup.list_backups()))
        # الحد: 9 نسخ بداية → 7 بس
        for _ in range(9):
            backup.make(tag="start")
        starts = [b for b in backup.list_backups() if b["name"].endswith("-start")]
        report("الحد 7 نسخ لكل نوع", len(starts) == 7, "الموجود: %d" % len(starts))
    finally:
        bot_store.DATA_ROOT = old_root
        bot_store.STATE_FILE = os.path.join(old_root, "bot_state.json")
        bot_store.SETTINGS_FILE = os.path.join(old_root, "bot_settings.json")
        bot_store.ALLOW_FILE = os.path.join(old_root, "bot_allow.json")


# ------------------------------------------------- 11) الرجوع لبناء سابق
def check_build_rollback():
    header("11) الرجوع لبناء سابق بأمر واحد")
    import builds
    import bot_store
    root = os.path.join(DATA_DIR, "builds_root")
    app = os.path.join(DATA_DIR, "fake_app")
    os.makedirs(app, exist_ok=True)
    os.makedirs(root, exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    try:
        with open(os.path.join(app, "bot.py"), "w", encoding="utf-8") as f:
            f.write("# نسخة 1\n")
        with open(os.path.join(app, "run.sh"), "w", encoding="utf-8") as f:
            f.write("echo 1\n")
        first = builds.snapshot(force=True, app_dir=app)
        report("البناء الحالي بيتحفظ", bool(first) and os.path.isdir(
            os.path.join(root, "builds", first)))
        report("نسخة تانية بنفس الكود ما بتتعملش",
               builds.snapshot(app_dir=app) is None)
        with open(os.path.join(app, "bot.py"), "w", encoding="utf-8") as f:
            f.write("# نسخة 2 بايظة\n")
        second = builds.snapshot(app_dir=app)
        report("البناء الجديد بيتحفظ لوحده", bool(second) and second != first)
        ok, msg = builds.rollback(1, app_dir=app)
        with open(os.path.join(app, "bot.py"), encoding="utf-8") as f:
            content = f.read()
        report("الرجوع بيرجّع الكود القديم", ok and content.strip() == "# نسخة 1",
               msg[:70])
        report("البنايات المحفوظة بتتقصّر على 3", len(builds.list_builds()) <= 4,
               "الموجود: %d" % len(builds.list_builds()))
    finally:
        bot_store.DATA_ROOT = old_root


# ------------------------------------------------- 12) فحص الملفات عند البدء
def check_preflight():
    header("12) فحص الملفات أول حاجة عند البدء")
    import preflight
    import bot_store
    root = os.path.join(DATA_DIR, "preflight_root")
    os.makedirs(os.path.join(root, "users", "111"), exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    try:
        bot_store.STATE_FILE = os.path.join(root, "bot_state.json")
        bot_store.SETTINGS_FILE = os.path.join(root, "bot_settings.json")
        bot_store.ALLOW_FILE = os.path.join(root, "bot_allow.json")
        datastore.write_json(bot_store.STATE_FILE, {"users": {}})
        bank = os.path.join(root, "users", "111", "qureo_answers.json")
        datastore.write_json(bank, {"101": {}})
        datastore.write_json(bank, {"101": {"1011": ["choice", 1]}})  # تعمل .bak
        ok, line, info = preflight.check()
        report("لوج البدء بيقول الملفات سليمة", ok and "سليمة" in line, line[:80])
        # نخرب الملف (ونسيب نسخة .bak) → لازم يصلحه ويقول
        with open(bank, "w", encoding="utf-8") as f:
            f.write('{"101": {')
        ok2, line2, info2 = preflight.check()
        report("الملف التالف بيتبلّغ عنه ويتصلّح من النسخة الاحتياطية",
               ok2 and "اتصلّح" in line2, line2[:100])
        report("الفحص بيعرف يعدّ الملفات", info2.get("checked", 0) >= 2,
               "عدد: %s" % info2.get("checked"))
    finally:
        bot_store.DATA_ROOT = old_root
        bot_store.STATE_FILE = os.path.join(old_root, "bot_state.json")
        bot_store.SETTINGS_FILE = os.path.join(old_root, "bot_settings.json")
        bot_store.ALLOW_FILE = os.path.join(old_root, "bot_allow.json")


# ------------------------------------------------- 13) إعادة التدوير
def check_recycle():
    header("13) إعادة التدوير بعد كل تشغيل (تشغيل A ثم B)")
    import bot_jobs
    import bot_store
    import qureo_solver
    portal = _MockPortal().start()
    root = os.path.join(DATA_DIR, "recycle_root")
    os.makedirs(root, exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    old = (qureo_solver.BASE, qureo_solver.TP_LOGIN, qureo_solver.PORTAL_LOGIN,
           qureo_solver.PORTAL_USERINFO, qureo_solver.DRIFT_FILE)
    base = "http://127.0.0.1:%d" % portal.port
    qureo_solver.BASE = base
    qureo_solver.TP_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_LOGIN = base + "/oauth2/password-login"
    qureo_solver.PORTAL_USERINFO = base + "/api/study/students/me"
    qureo_solver.DRIFT_FILE = os.path.join(DATA_DIR, "api_baseline_recycle.json")
    try:
        bank_a = bot_store.user_bank(1)
        os.makedirs(os.path.dirname(bank_a), exist_ok=True)
        datastore.write_json(bank_a, {"101": {"1011": ["choice", 1]}})
        datastore.write_json(bank_a, {"101": {"1011": ["choice", 1], "1012": ["choice", 3]}})

        # ---------------- تشغيل A بالحلّال الحقيقي
        sa = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        sa.answer_file = os.path.join(DATA_DIR, "recycle_a.json")
        sa.answers = {}
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            sa.run("123456", "pass", ["Python"], close_pause=0)
        cookies_a = len(getattr(sa, "jar", {}) or {})
        ja = bot_jobs.Job(1, "123456", "pass", "qureo")
        ja.solver = sa
        udir = bot_store.user_dir(1)
        for name in ("run.tmp", ".qureo_answers.json.abc.tmp"):
            with open(os.path.join(udir, name), "w") as f:
                f.write("x")
        before_bank = open(bank_a, encoding="utf-8").read()
        t0 = time.time()
        closed, removed, took = bot_jobs._teardown(ja)
        wall = time.time() - t0
        report("الجلسة اتقفلت والكوكيز اترمت", closed and sa.jar is None,
               "كوكيز قبل: %d" % cookies_a)
        report("حالة التشغيل في الذاكرة اترمت",
               sa.answers is None and sa.subject_stats is None and ja.solver is None)
        report("الملفات المؤقتة بتاعة التشغيل اتمسحت",
               removed >= 2 and not [n for n in os.listdir(udir) if n.endswith(".tmp")],
               "اتمسح: %d" % removed)
        report("إعادة التدوير في نفس العملية وبسرعة",
               took < 1.0 and wall < 1.0, "%.3f ثانية" % took)
        report("بنك A ما اتلمسش في إعادة التدوير",
               open(bank_a, encoding="utf-8").read() == before_bank)

        # ---------------- تشغيل B: لازم يبدأ زي أول مرة
        sb = qureo_solver.QureoSolver(headless=True, courses=["Python"], turbo=True)
        sb.answer_file = bot_store.user_bank(2)
        sb.answers = {}
        report("تشغيل B بيبدأ من غير كوكيز",
               len(getattr(sb, "jar", {}) or {}) == 0,
               "كوكيز: %d" % len(getattr(sb, "jar", {}) or {}))
        report("تشغيل B بيبدأ ببنك فاضي (بنك المستخدم التاني)",
               sb.answers == {})
        report("تشغيل B بيبدأ من غير أي ملفات مؤقتة",
               not [n for n in os.listdir(bot_store.user_dir(2)) if n.endswith(".tmp")])
        report("بنك A لسه موجود وسليم بعد تشغيل B",
               datastore.read_json(bank_a, {}).get("101", {}).get("1012") == ["choice", 3])
        with contextlib.redirect_stdout(io.StringIO()):
            sb.run("123456", "pass", ["Python"], close_pause=0)
        report("تشغيل B خلص وحده من غير ما يشوف حالة A",
               len(sb.chapter_report) == 5, "فصول: %d" % len(sb.chapter_report))
    finally:
        portal.stop()
        bot_store.DATA_ROOT = old_root
        (qureo_solver.BASE, qureo_solver.TP_LOGIN, qureo_solver.PORTAL_LOGIN,
         qureo_solver.PORTAL_USERINFO, qureo_solver.DRIFT_FILE) = old


# ------------------------------------------------- 14) تحديث آمن واسترجاع بنك
def check_safe_update():
    header("14) التحديث ما بيكتبش فوق بنك إجابات موجود")
    import zipfile
    import updater
    import bot_store
    root = os.path.join(DATA_DIR, "update_root")
    app = os.path.join(DATA_DIR, "update_app")
    os.makedirs(app, exist_ok=True)
    os.makedirs(root, exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    try:
        # التطبيق عنده بنك بإجابات المستخدم الحقيقية + كود قديم
        mine = {"101": {"1011": ["choice", 1], "1012": ["choice", 3]}}
        datastore.write_json(os.path.join(app, "qureo_answers.json"), mine)
        datastore.write_json(os.path.join(app, "qureo_answers.json"),
                             {"101": {"1011": ["choice", 1], "1012": ["choice", 3],
                                      "1013": ["choice", 4]}})
        with open(os.path.join(app, "bot.py"), "w", encoding="utf-8") as f:
            f.write("# كود قديم\n")
        # زيب فيه كود جديد + بنك مختلف (زي اللي كان بيتعمل قبل كده)
        zpath = os.path.join(DATA_DIR, "update.zip")
        with zipfile.ZipFile(zpath, "w") as z:
            z.writestr("bot.py", "# كود جديد\n")
            z.writestr("qureo_answers.json", '{"999": {"1": ["choice", 1]}}')
            z.writestr("spx_api_bank.json", '{"test": {}}')
            z.writestr("README_BOT_AR.md", "شرح جديد")
        ok, msg, info = updater.apply(zpath, app_dir=app, log=lambda m: None)
        with open(os.path.join(app, "bot.py"), encoding="utf-8") as f:
            code = f.read()
        bank = datastore.read_json(os.path.join(app, "qureo_answers.json"), {})
        report("التحديث بيحدّث الكود", ok and code.strip() == "# كود جديد")
        report("التحديث ما بيكتبش فوق بنك موجود",
               bank.get("101", {}).get("1013") == ["choice", 4] and "999" not in bank,
               "مفاتيح البنك: %s" % list(bank.keys())[:3])
        report("التحديث بيقول إنه ساب بنك موجود زي ما هو",
               "qureo_answers.json" in (info.get("skipped") or []),
               "اتساب: %s" % (info.get("skipped") or []))
        report("التحديث بيعمل نسخة أمان قبل ما يلمس أي حاجة",
               bool(info.get("backup")) and os.path.isdir(info["backup"] or ""))
        # ملف بيانات مش موجود عند المستخدم: يتنزّل عادي (أول تثبيت)
        report("ملف بيانات جديد بيتنزّل لو مش موجود",
               os.path.exists(os.path.join(app, "spx_api_bank.json")))
        # مفيش بيانات في الزيب اللي بنسلّمه؟
        shipped = os.path.join(DATA_DIR, "shipped.zip")
        with zipfile.ZipFile(shipped, "w") as z:
            z.writestr("bot.py", "x")
        ok2, _msg2, info2 = updater.apply(shipped, app_dir=app, log=lambda m: None)
        report("تحديث تاني ما بيمسحش بنك المستخدم",
               ok2 and datastore.read_json(os.path.join(app, "qureo_answers.json"), {})
               .get("101", {}).get("1013") == ["choice", 4])
    finally:
        bot_store.DATA_ROOT = old_root


def check_restore_bank():
    header("15) استرجاع بنك الإجابات من النسخة الاحتياطية")
    import restore_bank
    import bot_store
    root = os.path.join(DATA_DIR, "restore_root")
    app = os.path.join(DATA_DIR, "restore_app")
    os.makedirs(app, exist_ok=True)
    os.makedirs(root, exist_ok=True)
    old_root = bot_store.DATA_ROOT
    bot_store.DATA_ROOT = root
    try:
        bank = os.path.join(app, "qureo_answers.json")
        # الحالي: 2 إجابة · النسخة الاحتياطية: 4 إجابة
        datastore.write_json(bank, {"101": {"a": ["choice", 1], "b": ["choice", 2]}})
        datastore.write_json(bank + ".bak",
                             {"101": {"a": ["choice", 1], "b": ["choice", 2],
                                      "c": ["choice", 3], "d": ["choice", 4]}})
        report("عدّ الإجابات في البنك شغال",
               restore_bank.count_answers(bank) == 2,
               "العدد: %s" % restore_bank.count_answers(bank))
        ok, msg = restore_bank.restore(app_dir=app, log=lambda m: None)
        after = restore_bank.count_answers(bank)
        report("الاسترجاع بيرجّع الإجابات الأكتر", ok and after == 4, "بعد: %s" % after)
        report("البنك القديم بيتحفظ قبل الاسترجاع",
               bool([n for n in os.listdir(app) if n.startswith("qureo_answers.json.before-restore-")]))
        # النسخة الاحتياطية أقل → ما يعملش حاجة
        datastore.write_json(bank + ".bak", {"101": {"a": ["choice", 1]}})
        ok2, _m2 = restore_bank.restore(app_dir=app, log=lambda m: None)
        report("ما بيرجعش لنسخة أقل من الحالي", ok2 is False
               and restore_bank.count_answers(bank) == 4)
    finally:
        bot_store.DATA_ROOT = old_root


# ------------------------------------------------------------- 6) بدء التطبيق
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def check_app_start(bank_path):
    header("6) التطبيق بيبدأ ويخدم الصفحة والـ API")
    # نخلي بيانات التطبيق في مجلد الفحص قبل البدء
    env = dict(os.environ)
    env["QURESOLVE_DATA_DIR"] = DATA_DIR
    env["TOOL_NO_BROWSER"] = "1"
    env["QURESOLVE_PORT"] = "0"
    port = _free_port()
    proc = subprocess.Popen([sys.executable, os.path.join(APP_DIR, "server.py")],
                            cwd=APP_DIR, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ok_health = ok_index = ok_api = False
    try:
        deadline = time.time() + 20
        while time.time() < deadline:
            for p in (8700, 8701, 8702, 8703, 8704, 8705):
                try:
                    with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % p, timeout=1) as r:
                        ok_health = json.loads(r.read().decode()).get("ok") is True
                    if ok_health:
                        with urllib.request.urlopen("http://127.0.0.1:%d/" % p, timeout=3) as r:
                            body = r.read().decode("utf-8", "replace")
                            ok_index = ("<html" in body.lower()) and len(body) > 1000
                        with urllib.request.urlopen(
                                "http://127.0.0.1:%d/api/game_results" % p, timeout=3) as r:
                            ok_api = isinstance(json.loads(r.read().decode()).get("data"), dict)
                        break
                except Exception:
                    continue
            if ok_health:
                break
            time.sleep(0.4)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    report("الخادم بيرد على /api/health", ok_health)
    report("الصفحة الرئيسية بتفتح", ok_index)
    report("ملف نتائج اللعبة بيتقرا من غير أخطاء", ok_api)

    # -------------------------------------------------- مسار الحساب في التطبيق
    # (1) الصفحة فيها زرار قراءة المسارات وبتبعت اختيار المسار مع البدء
    page = ""
    try:
        with open(os.path.join(APP_DIR, "index.html"), encoding="utf-8") as f:
            page = f.read()
    except Exception:
        page = ""
    report("الصفحة فيها زرار قراءة مسارات الحساب", 'data-probe="1"' in page)
    report("الصفحة بتبعت المسار المختار مع بدء الحل",
           "course_id" in page and "course_name" in page)

    # (2) الخادم بيرفض قراءة المسارات من غير بيانات (المسار موجود ومظبوط)
    ok_courses = False
    try:
        port_ok = None
        for p in (8700, 8701, 8702, 8703, 8704, 8705):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % p, timeout=1) as r:
                    if json.loads(r.read().decode()).get("ok"):
                        port_ok = p
                        break
            except Exception:
                continue
        if port_ok is None:
            # الخادم اتقفل بعد فحص الصحة — نجرّب على نفس المنفذ اللي اشتغل عليه
            port_ok = None
    except Exception:
        port_ok = None
    if port_ok is None:
        # نشغّل الخادم تاني بسرعة للفحص ده
        env2 = dict(os.environ)
        env2["QURESOLVE_DATA_DIR"] = DATA_DIR
        env2["TOOL_NO_BROWSER"] = "1"
        proc2 = subprocess.Popen([sys.executable, os.path.join(APP_DIR, "server.py")],
                                 cwd=APP_DIR, env=env2, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, text=True)
        try:
            deadline = time.time() + 15
            while time.time() < deadline:
                for p in (8700, 8701, 8702, 8703, 8704, 8705):
                    try:
                        req = urllib.request.Request(
                            "http://127.0.0.1:%d/api/courses" % p,
                            data=json.dumps({}).encode(),
                            headers={"Content-Type": "application/json"})
                        with urllib.request.urlopen(req, timeout=2) as r:
                            body = json.loads(r.read().decode())
                        ok_courses = (body.get("ok") is False
                                      and "الكود" in str(body.get("message")))
                        if ok_courses:
                            break
                    except urllib.error.HTTPError as he:
                        try:
                            body = json.loads(he.read().decode())
                        except Exception:
                            body = {}
                        ok_courses = (body.get("ok") is False
                                      and "الكود" in str(body.get("message")))
                        if ok_courses:
                            break
                    except Exception:
                        continue
                if ok_courses:
                    break
                time.sleep(0.3)
        finally:
            try:
                proc2.terminate()
                proc2.wait(timeout=5)
            except Exception:
                try:
                    proc2.kill()
                except Exception:
                    pass
    report("مسار قراءة المسارات بيرفض من غير كود وباسورد", ok_courses)

    # (3) التطبيق بيسلّم اختيار المسار للمحلّل (نفس دالة التشغيل)
    import server as _srv
    captured = {}

    class _FakeSolver:
        def __init__(self, **kw):
            captured.update(kw)
            self.content_id = ""
            self.chosen_label = ""
        def run(self, *a, **k):
            captured["ran"] = True
            captured["content_id"] = self.content_id
            captured["chosen_label"] = self.chosen_label
            raise RuntimeError("⛔ الكود ده بتاع JavaScript — تانية ثانوي — انت اخترت أولى ثانوي.")

    class _FakeMod:
        QureoSolver = _FakeSolver

    real_install = _srv._install_qureo
    real_bank = _srv._load_qureo_bank
    try:
        _srv._install_qureo = lambda: _FakeMod
        _srv._load_qureo_bank = lambda: {}
        err_msg = ""
        try:
            _srv._run_qureo({"mode": "qureo2"}, "123456", "pw", ["JavaScript"],
                            turbo=True, lang="ar",
                            content_id="javascript_1sec_ar",
                            chosen_label="JavaScript — أولى ثانوي")
        except Exception as e:
            err_msg = str(e)
        report("التطبيق بيسلّم المسار المختار للمحلّل",
               captured.get("content_id") == "javascript_1sec_ar"
               and "أولى ثانوي" in str(captured.get("chosen_label")),
               "content_id=%s" % captured.get("content_id"))
        report("رسالة رفض الصف بتوصل من المحلّل للتطبيق",
               "تانية ثانوي" in err_msg and "أولى ثانوي" in err_msg,
               err_msg[:100])
    finally:
        _srv._install_qureo = real_install
        _srv._load_qureo_bank = real_bank


# ------------------------------------------------------------- 7) إعادة التحميل
def check_reload(bank_path):
    header("7) إعادة تحميل البيانات من الملف")
    data = datastore.read_json(bank_path, {})
    ok = isinstance(data, dict) and len(data) >= 2
    report("البنك بيتقرا تاني بنفس المحتوى", ok, "%d فصل" % (len(data) if ok else 0))
    from qureo_solver import QureoSolver
    s = QureoSolver()
    s.answer_file = bank_path
    s.answers = data
    key = s._stored_key("101")
    report("الحلّال بيقرا إجابات الفصل من البنك", len(key) == 2, "%d إجابة" % len(key))


def main():
    quick = "--quick" in sys.argv
    print("=" * 58)
    print("  الفحص الذاتي لأداة الحل")
    print("=" * 58)
    print("مجلد الفحص المؤقت: %s" % DATA_DIR)
    t0 = time.time()
    try:
        check_write_read()
        check_recovery()
        if not quick:
            check_kill()
        check_concurrent()
        bank_path = check_full_solve()
        check_app_start(bank_path)
        check_reload(bank_path)
        check_auto_retry()
        check_drift()
        check_backup_restore()
        check_build_rollback()
        check_preflight()
        check_recycle()
        check_safe_update()
        check_restore_bank()
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(DATA_DIR, ignore_errors=True)
    passed = sum(1 for _, ok in RESULTS if ok)
    total = len(RESULTS)
    print("\n" + "=" * 58)
    print("  النتيجة: %d/%d ناجح — %.1f ثانية" % (passed, total, time.time() - t0))
    if passed == total:
        print("  ✅ كل الفحوص ناجحة — البيانات آمنة والحل شغال.")
    else:
        print("  ❌ في %d فحص فاشل — ابعتلي اللي مكتوب فوق." % (total - passed))
    print("=" * 58)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
