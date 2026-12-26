# -*- coding: utf-8 -*-
"""تشغيل الحل لكل مستخدم: طابور، حد أقصى 3 شغالين، تقدّم حي، وملخص فصول.

كل مستخدم ليه خيط وحالة لوحده. الـ print اللي جاي من المحلّل بيتوجّه لسجل
صاحب الشغل عن طريق _StdoutSink (زي اللي في server.py).
"""
import collections
import glob
import json
import os
import threading
import time
import traceback

import bot_problems
import bot_store
import datastore

MAX_RUNNING = int(os.environ.get("BOT_MAX_RUNNING") or 3)
# إعادة تلقائية لو العملية وقعت وفيها فصول لسه ناقصة (بدون ما حد يكتب /resume)
AUTO_RESUME_MAX = int(os.environ.get("BOT_AUTO_RESUME_MAX") or 3)
AUTO_RESUME_DELAY = float(os.environ.get("BOT_AUTO_RESUME_DELAY") or 20.0)
MAX_LINES = 250

# الخيارات الخمسة بنفس ترتيب ونصوص شاشة "اختر نوع الحل" في الأداة
SUBJECTS = collections.OrderedDict([
    ("js_secondary", {
        "label": "JavaScript — حسب حسابك",
        "desc": "بيحل مسار JavaScript اللي في حسابك مهما كان الصف",
        "kind": "qureo", "courses": ["JavaScript"], "needs_lang": True,
    }),
    ("spx", {
        "label": "الثقافة المالية",
        "desc": "بيحل فصول الثقافة المالية اللي في حسابك — عربي أو لغات",
        "kind": "spx", "needs_lang": True,
    }),
    ("qureo", {
        "label": "Qureo",
        "desc": "المسارات اللي في حسابك — JavaScript و/أو Python",
        "kind": "qureo", "courses": ["Python", "JavaScript"], "needs_lang": False,
    }),
    ("both", {
        "label": "الاثنين معًا",
        "desc": "الثقافة المالية + Qureo في نفس العملية",
        "kind": "both", "needs_lang": False,
    }),
    ("game", {
        "label": "لعبة الأسهم",
        "desc": "بيلعب جولة الأسهم اللي في حسابك يوم بيوم — Global Finance Quest",
        "kind": "game", "needs_lang": False,
    }),
])

# مفاتيح قديمة (من نسخة سابقة) بتتحول للمفاتيح الجديدة
ALIASES = {"qureo_python": "qureo", "qureo_js": "js_secondary", "spx_ar": "spx"}

LANG_LABELS = {"ar": "عربي", "en": "لغات"}

def filter_courses(courses, kind, lang=None):
    """يفلتر قايمة مسارات الحساب على نوع مادة (javascript/python) و/أو اللغة."""
    kind = str(kind or "").lower()
    lang = str(lang or "").lower()
    out = []
    for e in courses or []:
        if not isinstance(e, dict):
            continue
        cc = str(e.get("course_code") or "").lower()
        cid = str(e.get("content_id") or "").lower()
        elang = str(e.get("course_lang_code") or e.get("lang") or "").lower()
        if lang and elang and elang != lang and not cid.endswith("_" + lang):
            continue
        if kind and kind not in cc and kind not in cid:
            continue
        out.append(e)
    return out


def normalize_key(key):
    key = str(key or "").strip()
    return key if key in SUBJECTS else ALIASES.get(key, "")


_tls = threading.local()
_orig_stdout = None

# البوت بيحط هنا دالته عشان تبلّغ المالك فورًا (3 أخطاء في نفس الفصل / فصل لسه فاشل)
ON_PROBLEM = None


def _problem_hook(entry):
    """كل مشكلة من المحلّل: تتسجل في سجل المشاكل وتتبعت للبوت."""
    job = getattr(_tls, "job", None)
    if job is not None:
        entry.setdefault("uid", job.uid)
        entry.setdefault("subject", job.subject["label"])
    try:
        bot_problems.add(entry.get("kind"), entry.get("reason", ""), **entry)
    except Exception:
        pass
    cb = ON_PROBLEM
    if cb is not None and job is not None:
        try:
            cb(job, entry)
        except Exception:
            pass
    return entry


# ------------------------------------------------------------------ سجل الخيوط
class _StdoutSink:
    """يحوّل print لكل خيط إلى سجل الشغل بتاعه (أو للطرفية لو مفيش شغل)."""

    encoding = "utf-8"

    def __init__(self):
        self._buf = {}
        self._lock = threading.Lock()

    def reconfigure(self, **kwargs):
        pass

    def isatty(self):
        return False

    def write(self, s):
        tid = threading.get_ident()
        with self._lock:
            buf = self._buf.get(tid, "") + s
            parts = buf.split("\n")
            self._buf[tid] = parts.pop()
            lines = [p.rstrip() for p in parts if p.strip()]
        for line in lines:
            self._route(line)

    def flush(self):
        tid = threading.get_ident()
        with self._lock:
            line = self._buf.pop(tid, "")
        if line.strip():
            self._route(line.strip())

    @staticmethod
    def _route(line):
        job = getattr(_tls, "job", None)
        if job is not None:
            job.add_line(line)
            return
        try:
            if _orig_stdout:
                _orig_stdout.write(line + "\n")
                _orig_stdout.flush()
        except Exception:
            pass


def install_sink():
    global _orig_stdout
    import sys
    if _orig_stdout is None:
        _orig_stdout = sys.stdout
    if not isinstance(sys.stdout, _StdoutSink):
        sys.stdout = _StdoutSink()


# ------------------------------------------------------------------ الشغل
class Job:
    def __init__(self, uid, code, password, subject_key, lang=None, resume_attempt=0):
        self.uid = int(uid)
        self.code = code
        self.password = password
        self.subject_key = subject_key
        self.subject = SUBJECTS.get(subject_key) or SUBJECTS["qureo"]
        self.lang = (lang or "ar") if self.subject.get("needs_lang") else "ar"
        self.state = "queued"          # queued / running / done / failed / stopped
        self.queued_at = time.time()
        self.stop_event = threading.Event()
        self.started_at = time.time()
        self.finished_at = None
        self.lines = []
        self.report = []               # ملخص الفصول (list of dicts)
        self.summary_text = ""
        self.error = ""
        self.progress = {"done": 0, "total": 0, "title": ""}
        self.message_id = None         # رسالة التقدّم في تليجرام (رسالة واحدة بس)
        self.failure_msg_id = None     # تنبيه الفشل للمالك (رسالة واحدة بتتحدّث)
        self.chat_messages = 0         # عدد الرسائل اللي اتبعتت في شات المستخدم
        self.thread = None
        self.solver = None
        self.resume_attempt = int(resume_attempt or 0)   # 0 = تشغيل عادي
        self.resume_info = None      # بيانات الإعادة المجدولة (لرسالة المستخدم)
        self._lock = threading.Lock()

    # -------------------------------------------------------------- سجل
    def add_line(self, line):
        with self._lock:
            self.lines.append(line)
            if len(self.lines) > MAX_LINES:
                del self.lines[: len(self.lines) - MAX_LINES]

    def tail(self, n=12):
        with self._lock:
            return list(self.lines[-n:])

    def set_progress(self, done, total, title=""):
        self.progress = {"done": int(done or 0), "total": int(total or 0), "title": title or ""}

    # -------------------------------------------------------------- نسب
    def stats(self):
        """نسبة المادة الحالية — من الشغل اللي خلص فعلاً بس.

        القواعد: مفيش 100% قبل آخر فصل، مفيش رجوع لورا، والفصل الفاشل مش
        بيتحسب. لو العملية اتوقفت الأرقام بتقف عند آخر قيمة حقيقية.
        """
        sol = self.solver
        done = total = written = available = 0
        subject = ""
        if sol is not None:
            stats_map = getattr(sol, "subject_stats", {}) or {}
            cur = getattr(sol, "current_subject", "") or ""
            entry = stats_map.get(cur)
            if entry is None and stats_map:
                entry = list(stats_map.values())[-1]
            if entry:
                done = int(entry.get("chapters_done") or 0)
                total = int(entry.get("chapters_total") or 0)
                written = int(entry.get("answers_written") or 0)
                available = int(entry.get("questions_available") or 0)
                subject = cur
            else:
                done = int(getattr(sol, "chapters_done", 0) or 0)
                total = int(getattr(sol, "chapters_total", 0) or 0)
                written = int(getattr(sol, "answers_written", 0) or 0)
                available = int(getattr(sol, "questions_available", 0) or 0)
        if not total:
            p = self.progress or {}
            done = int(p.get("done") or 0)
            total = int(p.get("total") or 0)
        if not subject:
            subject = self.subject["label"]
        done = max(0, min(done, total)) if total else 0
        if total:
            pct = int(done * 100 / total)
            if done < total:
                pct = min(pct, 99)      # مفيش 100% قبل ما آخر فصل يخلص
        else:
            pct = 0
        with self._lock:
            if getattr(self, "_pct_total", None) != total:
                self._pct_total = total
                self._pct_high = 0
            if pct < getattr(self, "_pct_high", 0):
                pct = self._pct_high
            else:
                self._pct_high = pct
        if available:
            written = min(written, available)
        return {"subject": subject, "chapters_done": done, "chapters_total": total,
                "answers_written": written, "answers_available": available,
                "pct": max(0, min(100, pct))}

    def subjects(self):
        """نسبة كل مادة على حدة (للملخص النهائي)."""
        sol = self.solver
        out = []
        for name, st in (getattr(sol, "subject_stats", {}) or {}).items():
            t = int(st.get("chapters_total") or 0)
            d = int(st.get("chapters_done") or 0)
            pct = int(d * 100 / t) if t else 0
            if t and d < t:
                pct = min(pct, 99)
            out.append({"name": name, "pct": pct, "done": d, "total": t,
                        "written": int(st.get("answers_written") or 0),
                        "bank": int(st.get("bank_answers") or st.get("answers_written") or 0),
                        "available": int(st.get("questions_available") or 0),
                        "game": bool(st.get("game"))})
        missing = getattr(sol, "missing_parts", None) if sol is not None else None
        if callable(missing):
            try:
                for part, reason in missing():
                    out.append({"name": part, "pct": 0, "done": 0, "total": 0,
                                "written": 0, "bank": 0, "available": 0,
                                "missing": True, "error": reason})
            except Exception:
                pass
        if not out:
            s = self.stats()
            out.append({"name": s["subject"], "pct": s["pct"],
                        "done": s["chapters_done"], "total": s["chapters_total"],
                        "written": s["answers_written"],
                        "bank": s["answers_written"],
                        "available": s["answers_available"]})
        return out

    @property
    def running(self):
        return self.state in ("queued", "running")

    def elapsed(self):
        end = self.finished_at or time.time()
        return int(end - self.started_at)


# ------------------------------------------------------------------ المحلّلات
def _apply_attempt_settings():
    """عدد المحاولات من إعدادات لوحة التحكم (محفوظة) — للفصل وللسؤال."""
    try:
        st = bot_store.load_settings()
        import qureo_solver
        qureo_solver.MAX_CHAPTER_ATTEMPTS = int(st.get("chapter_attempts") or 10)
        qureo_solver.MAX_QUESTION_RETRIES = int(st.get("question_retries") or 5)
    except Exception:
        pass
    try:
        import spx_solver
        spx_solver.TEST_ATTEMPTS = int(st.get("chapter_attempts") or 10)
    except Exception:
        pass


def _make_qureo(job, stats=None):
    import qureo_solver
    _apply_attempt_settings()
    courses = job.subject["courses"]
    solver = qureo_solver.QureoSolver(headless=True, courses=courses, turbo=True,
                                      lang=job.lang or None)
    # اختيار صريح للمسار (لو الحساب فيه أكتر من مسار JavaScript) — من غير تخمين
    if getattr(job, "subject_key", "") == "js_secondary":
        try:
            rec = bot_store.get_user(job.uid)
            solver.content_id = str(rec.get("course_id") or "")
            solver.chosen_label = str(rec.get("course_name") or "")
        except Exception:
            solver.content_id = ""
            solver.chosen_label = ""
    solver.answer_file = bot_store.user_bank(job.uid, "qureo_answers.json")
    solver.answers = datastore.read_json(solver.answer_file, {})
    if not isinstance(solver.answers, dict):
        solver.answers = {}

    job.solver = solver
    if stats is not None:
        # نفس قاموس الإحصاءات بتاع العملية المركّبة: النسبة تتحدّث وهي شغالة
        solver.subject_stats = stats
    qureo_solver.PROBLEM = _problem_hook

    def _run():
        solver.run(job.code, job.password, courses, close_pause=0)

    return solver, _run


def _make_spx(job):
    import spx_solver
    _apply_attempt_settings()
    store = spx_solver.BankStore(data_dir=bot_store.user_dir(job.uid))
    store.load(lambda m, lvl="info": print(m, flush=True))
    solver = spx_solver.Solver(
        log=lambda m, lvl="info": print(m, flush=True),
        stop=lambda: job.stop_event.is_set(),
        shared=store,
        subject_id=job.subject.get("subject") or "7",
        turbo=True,
    )
    name = "الثقافة المالية (%s)" % ("لغات" if job.lang == "en" else "عربي")
    stat = {"chapters_total": 0, "chapters_done": 0,
            "answers_written": 0, "questions_available": 0}
    solver.subject_stats = {name: stat}
    solver.current_subject = name

    def _prog(d, t, title):
        job.set_progress(d, t, title)
        stat["chapters_total"] = max(stat["chapters_total"], int(t or 0))
        stat["chapters_done"] = max(stat["chapters_done"], int(d or 0))

    solver.on_progress = _prog
    job.solver = solver
    spx_solver.PROBLEM = _problem_hook
    before = _spx_bank_count(store, solver.subject_id)

    def _run():
        solver.run(job.code, job.password, subject=job.subject.get("subject") or "7")
        after = _spx_bank_count(store, solver.subject_id)
        stat["answers_written"] = max(0, after - before)
        stat["bank_answers"] = after
        stat["questions_available"] = max(after, stat["answers_written"])

    return solver, _run


def _spx_bank_count(store, subject_id):
    try:
        slot = store.slot(subject_id)
        return len(slot.get("test") or {}) + len(slot.get("block") or {})
    except Exception:
        return 0


class _Composite:
    """عملية فيها مادتين (الثقافة المالية + Qureo): إحصاءاتهم متجمّعة."""

    def __init__(self):
        self.subject_stats = {}
        self.chapter_report = []
        self.current_subject = ""
        self.errors = []          # أجزاء فشلت: (اسم الجزء, السبب)
        self.planned = {}         # الجزء -> أسماء المواد اللي ممكن تطلع منه

    def add_error(self, part, error):
        self.errors.append((str(part), str(error)[:160]))

    def register_part(self, part, names):
        """نسجّل الجزء من الأول، عشان يبقى ليه سطر حتى لو ما أنتجش أي إحصاء."""
        self.planned[str(part)] = [str(n) for n in (names or [])]

    def _error_for(self, part):
        for name, reason in self.errors:
            if name == part:
                return reason
        return ""

    def missing_parts(self):
        """أجزاء اتسجلت من الأول وما طلعش منها أي إحصاء: [(الجزء, السبب)]."""
        have = set(self.subject_stats.keys())
        out = []
        for part, names in self.planned.items():
            if have & set(names):
                continue
            out.append((part, self._error_for(part)))
        return out

    def merge(self, other):
        for name, st in (getattr(other, "subject_stats", {}) or {}).items():
            self.subject_stats[name] = st
        rep = getattr(other, "chapter_report", None)
        if isinstance(rep, list):
            self.chapter_report.extend(rep)
        self.current_subject = getattr(other, "current_subject", "") or self.current_subject

    # الحقول القديمة (لو أي كود لسه بيقراها)
    @property
    def chapters_done(self):
        return sum(int(v.get("chapters_done") or 0) for v in self.subject_stats.values())

    @property
    def chapters_total(self):
        return sum(int(v.get("chapters_total") or 0) for v in self.subject_stats.values())

    @property
    def answers_written(self):
        return sum(int(v.get("answers_written") or 0) for v in self.subject_stats.values())

    @property
    def questions_available(self):
        return sum(int(v.get("questions_available") or 0) for v in self.subject_stats.values())


def _err_text(error):
    """سبب فشل مقروء للمستخدم بدل اسم الاستثناء الخام."""
    if isinstance(error, KeyError):
        key = error.args[0] if error.args else ""
        return "حقل ناقص في البيانات: %s" % key
    return "%s: %s" % (type(error).__name__, error)


def _make_both(job):
    """الثقافة المالية ثم Qureo في نفس العملية (زي "الاثنين معًا" في الأداة).

    كل جزء ليه وظيفته الفرعية بمادته الصح: Qureo لازم ياخد مادة Qureo (اللي
    فيها المسارات)، مش مادة "الاثنين معًا" اللي مالهاش مسارات — ده كان بيخلّي
    جزء Qureo يقع بـ KeyError والملخص يطلع بمادة واحدة بس.
    """
    comp = _Composite()
    job.solver = comp
    comp.register_part("الثقافة المالية", ["الثقافة المالية (عربي)",
                                          "الثقافة المالية (لغات)"])
    comp.register_part("Qureo", ["Python", "JavaScript"])
    spx_sub = dict(SUBJECTS["spx"])
    spx_sub["subject"] = "3" if job.lang == "en" else "7"
    spx_job = Job(job.uid, job.code, job.password, "spx")
    spx_job.subject = spx_sub
    spx_job.lang = job.lang
    qureo_job = Job(job.uid, job.code, job.password, "qureo")
    qureo_job.subject = dict(SUBJECTS["qureo"])
    qureo_job.lang = job.lang

    def _run():
        try:
            s1, r1 = _make_spx(spx_job)
            comp.merge(s1)          # مراجع حية: النسبة تتحدّث أثناء الشغل
            r1()
            comp.merge(s1)
        except Exception as e:
            print("⚠️ الثقافة المالية فشلت: %s" % e, flush=True)
            comp.add_error("الثقافة المالية", _err_text(e))
        try:
            s2, r2 = _make_qureo(qureo_job, stats=comp.subject_stats)
            r2()
            comp.merge(s2)          # بعد التشغيل عشان إحصاءات Qureo تبان
        except Exception as e:
            print("⚠️ Qureo فشلت: %s" % e, flush=True)
            comp.add_error("Qureo", _err_text(e))

    return comp, _run


def _make_game(job):
    """لعبة الأسهم (Global Finance Quest): جولة الأسهم عبر مسارات السيرفر.

    عدد الأيام بيجي من الحساب نفسه (gameDays) — مش 30 ثابتة زي ما كان مكتوب.

    اللعبة مش محتاجة متصفح: تسجيل دخول → توكن اللعبة (sphinx) → بدء جولة →
    تداول يوم بيوم → تقدّم → نتيجة. كلها مسارات API عادية.
    """
    import gfq_solver
    name = "لعبة الأسهم"
    stat = {"chapters_total": 0, "chapters_done": 0,
            "answers_written": 0, "questions_available": 0, "game": True}
    solver = gfq_solver.GFQSolver(
        log=lambda m, lvl="info": print(m, flush=True),
        stop=lambda: job.stop_event.is_set(),
        on_progress=None,
        results_path=bot_store.user_bank(job.uid, "spx_game_results.json"),
        use_playwright=False,          # من غير متصفح — نفس مسار urllib
    )
    solver.subject_stats = {name: stat}
    solver.current_subject = name

    def _prog(day, gdays, title):
        job.set_progress(day, gdays, title)
        stat["chapters_total"] = max(1, int(gdays or 30))
        stat["chapters_done"] = max(stat["chapters_done"], int(day or 0))

    solver.on_progress = _prog
    job.solver = solver

    def _run():
        ok, msg = solver.run(job.code, job.password, start_new=True)
        if not ok:
            raise RuntimeError(msg)

    return solver, _run


FACTORIES = {"qureo": _make_qureo, "spx": _make_spx, "both": _make_both, "game": _make_game}


def _build_summary(job):
    """ملخص الفصول: اتكتب إيه واتخطّى ليه."""
    report = job.report
    if not report and job.solver is not None:
        report = getattr(job.solver, "chapter_report", None) or []
    report = list(report or [])
    icons = {"written": "💾", "skipped": "⏭️"}
    out = []
    written = skipped = 0
    acc = (getattr(job, "account_info", None)
           or getattr(job.solver, "account_info", None) or {})
    if acc.get("course_name") or acc.get("course_code"):
        out.append("🎓 المسار اللي المنصة رجّعته: %s (%s)"
                   % (acc.get("course_name") or "؟", acc.get("course_code") or "؟"))
        st = acc.get("stage_fields") or {}
        if st:
            out.append("🎓 حقول الصف من المنصة: %s"
                       % " · ".join("%s=%s" % (k, v) for k, v in st.items()))
        why = (acc.get("chosen") or {}).get("reason")
        if why:
            out.append("🎯 سبب اختيار المسار: %s" % why)
    if report:
        out.append("📋 ملخص الفصول:")
    for r in report:
        mark = icons.get(r.get("status"), "⚠️" if r.get("status") == "failed" else "•")
        if r.get("status") == "written":
            written += 1
        elif r.get("status") == "skipped":
            skipped += 1
        name = (r.get("name") or "").strip()[:38]
        out.append("%s فصل %s: %s — %s" % (mark, r.get("seq"), name, r.get("detail") or ""))
    if report:
        out.append("الإجمالي: %d فصل اتكتب، %d فصل اتخطّى." % (written, skipped))
    fixed = [r for r in report if r.get("fixed_by_retry")]
    left = [r for r in report if r.get("needs_owner")]
    if fixed:
        out.append("✅ اتصلح أوتوماتيك في جولات الإعادة: %d فصل (%s)"
                   % (len(fixed), "، ".join("فصل %s" % r.get("seq") for r in fixed[:6])))
    if left:
        out.append("❗ لسه محتاج تدخّل بعد جولات الإعادة: %d فصل (%s)"
                   % (len(left), "، ".join("فصل %s" % r.get("seq") for r in left[:6])))
    for sub in job.subjects():
        if sub.get("missing"):
            reason = (sub.get("error") or "").strip()
            out.append("📊 مادة %s: ⚠️ مفيش بيانات من التشغيل%s"
                       % (sub["name"], (" — " + reason) if reason else ""))
            continue
        bar = "▓" * (max(0, min(100, int(sub["pct"]))) // 10) + \
              "░" * (10 - max(0, min(100, int(sub["pct"]))) // 10)
        out.append("📊 مادة %s: %s %d%% (فصول %d/%d)"
                   % (sub["name"], bar, sub["pct"], sub["done"], sub["total"]))
        if sub.get("game"):
            res = getattr(job.solver, "last_result", None) or {}
            if res:
                out.append("🏁 النتيجة: %s | %s/100 نقطة | الترتيب %s"
                           % (res.get("grade") or "-", res.get("totalScore"),
                              res.get("rank")))
                out.append("💵 الأصول: %s (ربح %s) · عائد %s/70 · تنويع %s/30"
                           % (res.get("finalAssets"), res.get("profit"),
                              res.get("returnScore"), res.get("diversityScore")))
            continue
        if sub["available"]:
            pct_b = int(sub.get("bank", sub["written"]) * 100 / sub["available"])
            out.append("✍️ اتكتب في التشغيل: %d · البنك فيه %d من %d متاح (%d%%)"
                       % (sub["written"], sub.get("bank", sub["written"]),
                          sub["available"], pct_b))
        else:
            out.append("✍️ اتكتب في التشغيل: %d" % sub["written"])
        if sub.get("total") and sub.get("done") == sub.get("total") \
                and not sub.get("written"):
            out.append("✅ مادة %s مكتملة — مفيش حاجة محتاجة تتحل" % sub["name"])
    missing_names = {sub["name"] for sub in job.subjects() if sub.get("missing")}
    for part, error in (getattr(job.solver, "errors", None) or []):
        if part in missing_names:
            continue          # السبب اتكتب في سطر المادة نفسها
        out.append("⚠️ %s فشلت: %s" % (part, error))
    return "\n".join(out)


def _clean_temp(uid):
    """ملفات مؤقتة سايبها التشغيل (نص كتابة اتقتلت أو ملفات شغل)."""
    removed = 0
    roots = []
    try:
        roots.append(bot_store.user_dir(uid))
    except Exception:
        pass
    # ملفات الجذر بس (توكن/حالة) — من غير النزول في مجلدات المستخدمين التانيين:
    # تشغيل مستخدم ممنوع يمسح ملفات حد غيره
    for pattern in ("*.tmp", ".*.tmp"):
        for path in glob.glob(os.path.join(bot_store.DATA_ROOT, pattern)):
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
    for root in roots:
        for pattern in ("*.tmp", ".*.tmp", "*/*.tmp"):
            for path in glob.glob(os.path.join(root, pattern)):
                try:
                    os.remove(path)
                    removed += 1
                except OSError:
                    pass
    return removed


def _teardown(job):
    """إعادة تدوير كاملة بعد أي تشغيل (نجح أو فشل) — كأن البوت لسه فاتح.

    بنقفل الجلسة، بنرمي الكوكيز وأي حالة في الذاكرة، وبنمسح ملفات التشغيل
    المؤقتة. بنك الإجابات (ملف المستخدم) والإعدادات المحفوظة ما بيتلمسوش.
    """
    t0 = time.time()
    solver = getattr(job, "solver", None)
    closed = False
    for name in ("dispose", "close"):
        fn = getattr(solver, name, None)
        if callable(fn):
            try:
                fn()
                closed = True
            except Exception:
                pass
    for attr in ("jar", "cookies", "browser", "context", "playwright", "page",
                 "_opener_cache", "_turbo_cookies", "_turbo_courses", "answers",
                 "subject_stats", "chapter_report", "solver"):
        try:
            setattr(solver, attr, None)
        except Exception:
            pass
    job.solver = None
    job.progress = {"done": 0, "total": 0, "title": ""}
    removed = _clean_temp(job.uid)
    took = time.time() - t0
    job.teardown_seconds = took
    job.add_line("♻️ إعادة تدوير: الجلسة اتقفلت والكوكيز اترمت واتمسح %d ملف مؤقت "
                 "في %.2fث — البنك والإعدادات زي ما هم." % (removed, took))
    return closed, removed, took


def pending_chapters(job):
    """فصول لسه محتاجة شغل: فاشلة، أو ناقصة، أو محتاجة تدخّل."""
    report = job.report or (getattr(job.solver, "chapter_report", None) or [])
    out = []
    for r in report:
        if not isinstance(r, dict):
            continue
        if r.get("status") == "failed" or r.get("needs_owner"):
            out.append(r)
            continue
        correct, total = r.get("correct"), r.get("total")
        if isinstance(correct, int) and isinstance(total, int) and correct < total:
            out.append(r)
    return out


def _run_record(job):
    """ملخص العملية لسجل المشاكل: فصولها، محاولاتها، واللي لسه فاشل."""
    report = job.report or (getattr(job.solver, "chapter_report", None) or [])
    chapters = []
    failed = []
    for r in report:
        if not isinstance(r, dict):
            continue
        correct, total = r.get("correct"), r.get("total")
        incomplete = (isinstance(correct, int) and isinstance(total, int)
                      and correct < total)
        bad = r.get("status") == "failed" or incomplete or bool(r.get("needs_owner"))
        chapters.append({"seq": r.get("seq"), "id": r.get("id"), "name": r.get("name"),
                         "status": r.get("status"),
                         "attempts": int(r.get("attempts") or 0),
                         "correct": correct, "total": total,
                         "fixed_by_retry": r.get("fixed_by_retry"),
                         "needs_owner": bool(r.get("needs_owner"))})
        if bad:
            failed.append({"seq": r.get("seq"), "id": r.get("id"),
                           "name": r.get("name"), "detail": r.get("detail") or "",
                           "needs_owner": bool(r.get("needs_owner"))})
    return {"uid": job.uid, "subject": job.subject["label"],
            "subject_key": job.subject_key, "lang": job.lang,
            "courses": list(job.subject.get("courses") or []),
            "state": job.state, "chapters": chapters, "failed": failed}


# ------------------------------------------------------------------ المدير
class Manager:
    """طابور واحد للكل: أول واحد يطلب أول واحد يشتغل (FIFO)، و3 شغالين بالكتير."""

    def __init__(self, max_running=MAX_RUNNING, on_event=None):
        self.max_running = max(1, int(max_running))
        self.jobs = {}
        self.queue = collections.deque()
        self.active = 0
        self.lock = threading.RLock()
        self.on_event = on_event or (lambda *a, **k: None)
        self.paused = False           # إيقاف مؤقت من لوحة التحكم
        self._resume_counts = {}      # uid -> كام إعادة تلقائية اتعملت
        self._resume_at = {}          # uid -> وقت الإعادة الجاية
        install_sink()

    # -------------------------------------------------------------- استعلام
    def get(self, uid):
        with self.lock:
            return self.jobs.get(int(uid))

    def active_count(self):
        with self.lock:
            return self.active

    def queued_count(self):
        with self.lock:
            return len(self.queue)

    def position(self, uid):
        """مكان المستخدم في الطابور: 1 = اللي جاي، 0 = شغال، None = مفيش شغل."""
        job = self.get(uid)
        if job is None or not job.running:
            return None
        if job.state == "running":
            return 0
        with self.lock:
            try:
                return list(self.queue).index(job) + 1
            except ValueError:
                return None

    def snapshot(self):
        """حالة الطابور كله — للأدمن."""
        with self.lock:
            running = [j for j in self.jobs.values() if j.state == "running"]
            queued = list(self.queue)
        return {"running": running, "queued": queued,
                "active": self.active, "max": self.max_running}

    # -------------------------------------------------------------- بدء
    def submit(self, uid, code, password, subject_key, lang=None, resume_attempt=0):
        uid = int(uid)
        subject_key = normalize_key(subject_key)
        if getattr(self, "paused", False):
            return None, "⏸ البوت متوقف مؤقتًا — جرّب بعد شوية."
        if subject_key not in SUBJECTS:
            return None, "نوع الحل مش معروف."
        with self.lock:
            cur = self.jobs.get(uid)
            if cur is not None and cur.running:
                return None, "عندك عملية شغالة بالفعل — استنى تخلص أو /stop."
            job = Job(uid, code, password, subject_key, lang,
                      resume_attempt=resume_attempt)
            self.jobs[uid] = job
            self.queue.append(job)
            job.thread = threading.Thread(target=self._worker, args=(job,), daemon=True)
            job.thread.start()
        self.on_event("queued", job)
        return job, ""

    # -------------------------------------------------------------- وقف
    def stop(self, uid):
        job = self.get(uid)
        if job is None or not job.running:
            return False
        job.stop_event.set()
        with self.lock:
            if job.state == "queued":
                try:
                    self.queue.remove(job)
                except ValueError:
                    pass
                job.state = "stopped"
                job.finished_at = time.time()
        return True

    def stop_all(self):
        with self.lock:
            jobs = list(self.jobs.values())
        for j in jobs:
            if j.running:
                j.stop_event.set()

    # -------------------------------------------------------------- الخيط
    # ---------------------------------------------------------- إعادة تلقائية
    def resume_attempts(self, uid):
        return int(self._resume_counts.get(int(uid), 0))

    def resume_pending(self, uid):
        """لو فيه إعادة مجدولة: (باقي كام ثانية, رقم المحاولة) وإلا None."""
        at = self._resume_at.get(int(uid))
        if not at:
            return None
        left = int(at - time.time())
        if left < 0:
            return None
        return left, self.resume_attempts(uid)

    def _plan_auto_resume(self, job):
        """يقرر هل العملية محتاجة إعادة تلقائية، ويحط الخطة في job.resume_info.

        بيتنادى قبل ما رسالة النهاية تتبعت، عشان المستخدم يشوف إن الشغل راجع لوحده.
        """
        job.resume_info = None
        if job.stop_event.is_set():
            return False              # المستخدم طلب الوقف بنفسه
        # غلطة اختيار المسار/الصف مش مؤقتة — إعادة المحاولة مش هتصلحها،
        # وإحنا مش بنحل مسار مش بتاعه ولا مرة واحدة
        err_head = str(job.error or "").split(":", 1)[0]
        if err_head in ("CourseMismatch", "CourseChoiceNeeded"):
            self._resume_at.pop(job.uid, None)
            return False
        pending = pending_chapters(job)
        if job.state == "done" and not pending:
            self._resume_counts.pop(job.uid, None)   # خلص كله — نبدأ العدّ من جديد
            self._resume_at.pop(job.uid, None)
            return False
        if job.state not in ("done", "failed", "stopped"):
            return False
        reason = job.error or ("%d فصل لسه ناقص" % len(pending) if pending
                               else "الشغل وقف قبل ما يكمّل")
        n = self.resume_attempts(job.uid)
        if n >= AUTO_RESUME_MAX:
            job.resume_info = {"attempt": n, "max": AUTO_RESUME_MAX,
                               "gave_up": True, "reason": reason,
                               "pending": len(pending)}
            self._resume_at.pop(job.uid, None)
            return False
        n += 1
        self._resume_counts[job.uid] = n
        delay = max(0.0, AUTO_RESUME_DELAY * n)
        self._resume_at[job.uid] = time.time() + delay
        job.resume_info = {"attempt": n, "max": AUTO_RESUME_MAX, "delay": delay,
                           "reason": reason, "pending": len(pending)}
        return True

    def _start_auto_resume(self, job):
        """تنفيذ الخطة: بلاغ للمالك مرة واحدة + مؤقت بيبدأ العملية من جديد."""
        info = getattr(job, "resume_info", None)
        if not info:
            return False
        if info.get("gave_up"):
            self.on_event("auto_resume_gave_up", job)
            return False
        self.on_event("auto_resume", job)
        timer = threading.Timer(info.get("delay") or 0.0, self._auto_resume_fire,
                                args=(job.uid, job.code, job.password,
                                      job.subject_key, job.lang,
                                      info.get("attempt") or 1))
        timer.daemon = True
        timer.start()
        return True

    def _auto_resume_fire(self, uid, code, password, subject_key, lang, attempt):
        self._resume_at.pop(int(uid), None)
        job, err = self.submit(uid, code, password, subject_key, lang,
                               resume_attempt=attempt)
        if job is None:
            # مش قادر يبدأ (متوقف مؤقتًا / فيه شغل شغال / بيانات ناقصة)
            self.on_event("auto_resume_blocked", Job(uid, code, password,
                                                     subject_key, lang,
                                                     resume_attempt=attempt))
            return None
        return job

    def _claim_slot(self, job):
        """بيستنى لحد ما يبقى أول الطابور وفيه مكان فاضي."""
        while True:
            with self.lock:
                if job.state != "queued" or job.stop_event.is_set():
                    return False
                if self.queue and self.queue[0] is job and self.active < self.max_running:
                    self.queue.popleft()
                    self.active += 1
                    job.state = "running"
                    job.started_at = time.time()
                    return True
            time.sleep(0.25)

    def _release_slot(self):
        with self.lock:
            self.active = max(0, self.active - 1)

    def _worker(self, job):
        got = False
        try:
            got = self._claim_slot(job)
            if not got:
                job.state = "stopped"
                job.finished_at = time.time()
                self.on_event("stopped", job)
                return
            _tls.job = job
            self.on_event("started", job)
            solver = None
            try:
                factory = FACTORIES[job.subject["kind"]]
                solver, run = factory(job)
                run()
                job.state = "stopped" if job.stop_event.is_set() else "done"
            except Exception as e:
                job.state = "failed"
                job.error = "%s: %s" % (type(e).__name__, e)
                job.add_line("❌ " + job.error)
                traceback.print_exc()
            finally:
                report = getattr(solver, "chapter_report", None) if solver is not None else None
                if isinstance(report, list) and report:
                    job.report = report
                try:
                    self._plan_auto_resume(job)
                except Exception:
                    job.resume_info = None
                job.summary_text = _build_summary(job)
                try:
                    bot_problems.save_run(_run_record(job))
                except Exception:
                    pass
                job.finished_at = time.time()
                _tls.job = None
                self.on_event("finished", job)
                try:
                    self._start_auto_resume(job)
                except Exception:
                    pass
        finally:
            if got:
                self._release_slot()
            # إعادة تدوير: مفيش أي أثر للعملية دي بعد ما تخلص.
            # بيعمل قبل ما العملية تختفي من الطابور، فأول ما تختفي تكون اتعملّها
            # إعادة تدوير فعلًا (مفيش لحظة تكون فيها مختفية ومش متنضفة).
            try:
                _teardown(job)
            except Exception:
                pass
            with self.lock:
                self.jobs.pop(job.uid, None)
