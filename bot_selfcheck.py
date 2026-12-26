# -*- coding: utf-8 -*-
"""فحص ذاتي للبوت — من غير توكن ولا إنترنت (تليجرام وهمي + محلّل وهمي)."""
import json
import os
import sys
import threading
import time

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

RESULTS = []


def report(name, ok, detail=""):
    RESULTS.append((name, ok))
    print(("✅ PASS — " if ok else "❌ FAIL — ") + name + (("  (" + detail + ")") if detail else ""),
          flush=True)


class FakeTg:
    """تليجرام وهمي: بيسجل كل حاجة، وبيرجّع معرّفات رسائل."""

    def __init__(self):
        self.sent = []          # (chat_id, text, markup)
        self.edits = []         # (chat_id, message_id, text)
        self.deleted = []       # (chat_id, message_id)
        self.answered = []
        self._mid = 100
        self.lock = threading.Lock()

    def _next(self):
        with self.lock:
            self._mid += 1
            return self._mid

    def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
        mid = self._next()
        with self.lock:
            self.sent.append((chat_id, text, reply_markup))
        return {"message_id": mid, "chat": {"id": chat_id}}

    def edit_message(self, chat_id, message_id, text, reply_markup=None, parse_mode=None):
        with self.lock:
            self.edits.append((chat_id, message_id, text))
        return True

    def delete_message(self, chat_id, message_id):
        with self.lock:
            self.deleted.append((chat_id, message_id))
        return True

    def answer_callback(self, callback_id, text=None, show_alert=False):
        with self.lock:
            self.answered.append(callback_id)

    def all_texts(self):
        with self.lock:
            return [t for _, t, _ in self.sent] + [t for _, _, t in self.edits]


class StubSolver:
    """محلّل وهمي: 3 فصول، واحد فيهم بيفشل — لاختبار النسبة الحقيقية."""

    CHAPTER_DELAY = 0.15

    def __init__(self, job):
        self.job = job
        job.solver = self          # زي المحلّل الحقيقي
        self.chapter_report = []
        self.current_subject = "Qureo — Python"
        self.subject_stats = {self.current_subject: {
            "chapters_total": 3, "chapters_done": 0,
            "answers_written": 0, "questions_available": 6}}
        self.snapshots = []

    def run(self):
        st = self.subject_stats[self.current_subject]
        chapters = [("الفصل الأول", "written", 2), ("الفصل الثاني", "written", 1),
                    ("الفصل الثالث", "failed", 0)]
        for i, (name, status, written) in enumerate(chapters, 1):
            self.job.set_progress(0, 3, name)
            print("▶️ الفصل %d: %s" % (i, name), flush=True)
            time.sleep(StubSolver.CHAPTER_DELAY)
            self.job.set_progress(i, 3, name)
            if status != "failed":
                st["chapters_done"] += 1
            st["answers_written"] += written
            self.snapshots.append(self.job.stats()["pct"])
            print("   💾 اتكتبت %d إجابة" % written, flush=True)
            self.chapter_report.append({
                "seq": i, "name": name, "id": str(100 + i), "status": status,
                "detail": ("اتكتبت %d إجابة" % written) if status == "written" else "فشل الاختبار"})


def make_stub(job):
    s = StubSolver(job)
    return s, s.run


def main():
    import bot
    import bot_jobs
    import bot_store

    # مجلد بيانات مؤقت للفحص
    import tempfile
    tmp = tempfile.mkdtemp(prefix="bot_selfcheck_")
    bot_store.DATA_ROOT = tmp
    bot_store.TOKEN_FILE = os.path.join(tmp, "bot_token.txt")
    bot_store.STATE_FILE = os.path.join(tmp, "bot_state.json")
    bot_store.ALLOW_FILE = os.path.join(tmp, "bot_allow.json")
    bot_store.ensure_dirs()
    bot_store.save_token("111222333:AAFakeTokenForSelfcheckOnly_0123456789")

    # قائمة فاضية: أول واحد يبقى المالك
    tg = FakeTg()
    mgr = bot_jobs.Manager(max_running=2, on_event=lambda *a: None)
    bot_jobs.FACTORIES["qureo"] = make_stub
    _real_resume_max = bot_jobs.AUTO_RESUME_MAX
    bot_jobs.AUTO_RESUME_MAX = 0      # الفحوص القديمة: من غير إعادة تلقائية
    b = bot.Bot(tg, manager=mgr)

    OWNER = 111
    FRIENDS = [222, 333, 444]
    STRANGER = 999

    # 1) مالك جديد + حد غريب
    bot_store.save_allow({"owner": OWNER, "ids": [OWNER]})
    b.handle({"message": {"message_id": 1, "chat": {"id": STRANGER},
                          "from": {"id": STRANGER}, "text": "123456 pass"}})
    report("الغريب ممنوع", any("مش مسموح" in t for t in tg.all_texts()))
    report("المالك بيتبلّغ بمحاولة الغريب", any(c == OWNER for c, _, _ in tg.sent))

    # 2) بيانات الدخول بتتمسح + منيو المواد
    b.handle({"message": {"message_id": 7, "chat": {"id": OWNER},
                          "from": {"id": OWNER}, "text": "471165371 MySecretPass"}})
    report("رسالة البيانات بتتمسح", (OWNER, 7) in tg.deleted)
    report("منيو المواد اتبعت", any(m and "inline_keyboard" in m for _, _, m in tg.sent))
    report("الباسورد مش ظاهر في أي رسالة",
           not any("MySecretPass" in t for t in tg.all_texts()))

    # 3) اختيار مادة ثم بدء
    b.handle({"callback_query": {"id": "cb1", "from": {"id": OWNER},
                                 "message": {"message_id": 200, "chat": {"id": OWNER}},
                                 "data": "subj:qureo_python"}})
    report("تأكيد المادة ظهر", any("جاهز أبدأ" in t for t in tg.all_texts()))
    b.handle({"callback_query": {"id": "cb2", "from": {"id": OWNER},
                                 "message": {"message_id": 201, "chat": {"id": OWNER}},
                                 "data": "go:qureo_python"}})
    job = mgr.get(OWNER)
    report("الشغل بدأ", job is not None and job.running)

    # 4) التحديث الحي
    time.sleep(0.35)
    b._tick_once()
    report("رسالة التقدّم بتتعدل أثناء الشغل",
           any(mid == job.message_id for _, mid, _ in tg.edits))

    # 5) طابور: 3 مستخدمين كمان والحد 2
    # بنبطّأ المحلّل الوهمي شوية عشان الطابور يبقى مستقر وقت الفحص
    # (من غير كده العملية بتخلص قبل ما التالت يتسجل في الانتظار).
    StubSolver.CHAPTER_DELAY = 0.6
    for i, uid in enumerate(FRIENDS, 1):
        bot_store.add_user(uid)
        bot_store.set_user(uid, code="500%d" % i, password="pw%d" % i, subject="qureo_python")
        b.handle({"callback_query": {"id": "cb%d" % (10 + i), "from": {"id": uid},
                                     "message": {"message_id": 300 + i, "chat": {"id": uid}},
                                     "data": "go:qureo_python"}})
    deadline = time.time() + 4
    snap = mgr.snapshot()
    while time.time() < deadline and not snap["queued"]:
        time.sleep(0.05)
        snap = mgr.snapshot()
    report("الحد الأقصى 2 شغالين", snap["active"] <= 2, "شغال: %d" % snap["active"])
    report("الباقي في الانتظار", len(snap["queued"]) >= 1, "مستني: %d" % len(snap["queued"]))
    waiting = snap["queued"][0] if snap["queued"] else None
    if waiting is not None:
        pos = mgr.position(waiting.uid)
        txt = b.progress_text(waiting)
        report("المستخدم شايف دوره في الطابور", pos is not None and ("دورك" in txt),
               "دور: %s" % pos)
        report("مكتوب كام واحد قبله", "قبلك" in txt)

    # 6) أمر الأدمن: الطابور كله
    qt = b.queue_text()
    report("أمر الطابور بيعرض الشغالين والمستنيين",
           ("الطابور" in qt) and ("شغال من" in qt or "مستني من" in qt))
    friend = FRIENDS[0]
    b.handle({"message": {"message_id": 50, "chat": {"id": friend},
                          "from": {"id": friend}, "text": "/queue"}})
    report("غير المالك بياخد رد عام بدون أي إشارة للوحة",
           any("أمر غير معروف" in t for t in tg.all_texts())
           and not any("للمالك بس" in t for t in tg.all_texts()))

    # 7) الاستخلاص: الكل يخلص والملخص يظهر
    deadline = time.time() + 25
    while time.time() < deadline:
        if all((mgr.get(u) is None or not mgr.get(u).running) for u in [OWNER] + FRIENDS):
            break
        time.sleep(0.2)
    report("كل الشغل خلص", all((mgr.get(u) is None or not mgr.get(u).running)
                                for u in [OWNER] + FRIENDS))
    StubSolver.CHAPTER_DELAY = 0.15   # رجّع السرعة العادية لباقي الفحوص
    b._send_final(job)
    report("الرسالة النهائية فيها ملخص الفصول",
           any("ملخص الفصول" in t for _, _, t in tg.edits))
    report("الملخص بيقول كل فصل واتكتب فيه إيه",
           any(("فصل 1" in t and "فصل 2" in t) for _, _, t in tg.edits))

    # 8) التوكن مش بيتطبع
    token = bot_store.load_token()
    report("التوكن مش موجود في أي رسالة", not any(token in t for t in tg.all_texts()))
    report("التوكن محفوظ بصلاحية 0600",
           oct(os.stat(bot_store.TOKEN_FILE).st_mode & 0o777) == "0o600")

    # 9) /stop
    bot_store.add_user(555)
    bot_store.set_user(555, code="9", password="9", subject="qureo_python")
    b.handle({"callback_query": {"id": "cb99", "from": {"id": 555},
                                 "message": {"message_id": 900, "chat": {"id": 555}},
                                 "data": "go:qureo_python"}})
    time.sleep(0.1)
    stopped = mgr.stop(555)
    report("/stop بيوقف العملية", stopped)
    time.sleep(0.6)

    # 10) قواعد النسبة: حقيقية، مفيش 100% قبل آخر فصل، مفيش رجوع لورا، والفاشل مش بيتحسب
    class _FakeSol:
        pass

    fj = bot_jobs.Job(9999, "c", "p", "qureo_python")
    fs = _FakeSol()
    fs.current_subject = "مادة تجريبية"
    fs.subject_stats = {fs.current_subject: {"chapters_total": 4, "chapters_done": 0,
                                             "answers_written": 0, "questions_available": 8}}
    fj.solver = fs
    seq = []
    st = fs.subject_stats[fs.current_subject]
    for done, written in [(0, 0), (1, 2), (2, 4), (2, 4), (3, 6), (4, 8)]:
        st["chapters_done"] = done
        st["answers_written"] = written
        seq.append(fj.stats()["pct"])
    report("النسبة بتزيد مع الشغل الحقيقي", seq == sorted(seq) and seq[0] == 0 and seq[-1] == 100,
           str(seq))
    st["chapters_done"] = 3
    back = fj.stats()["pct"]
    report("النسبة ما بترجعش لورا", back == 100, "بعد محاولة الرجوع: %d%%" % back)

    fj2 = bot_jobs.Job(9998, "c", "p", "qureo_python")
    fs2 = _FakeSol()
    fs2.current_subject = "مادة"
    fs2.subject_stats = {fs2.current_subject: {"chapters_total": 3, "chapters_done": 2,
                                               "answers_written": 4, "questions_available": 9}}
    fj2.solver = fs2
    s2 = fj2.stats()
    report("مفيش 100% قبل آخر فصل", s2["pct"] < 100, "%d%%" % s2["pct"])
    report("الفصل الفاشل مش بيتحسب", s2["chapters_done"] == 2 and s2["pct"] == 66,
           "%d/%d = %d%%" % (s2["chapters_done"], s2["chapters_total"], s2["pct"]))
    report("الإجابات من المتاح", s2["answers_written"] == 4 and s2["answers_available"] == 9)
    live = b.progress_text(fj2)
    report("النسبة ظاهرة في الرسالة الحية", "%" in live and "نسبة الحل" in live)

    # سطر لكل مادة، كل واحد بنسبته
    fj3 = bot_jobs.Job(9997, "c", "p", "qureo_python")
    fs3 = _FakeSol()
    fs3.current_subject = "Python"
    fs3.subject_stats = {
        "Python": {"chapters_total": 10, "chapters_done": 5,
                   "answers_written": 20, "questions_available": 40},
        "JavaScript": {"chapters_total": 4, "chapters_done": 1,
                       "answers_written": 3, "questions_available": 12},
    }
    fj3.solver = fs3
    live3 = b.progress_text(fj3)
    report("سطر نسبة لكل مادة على حدة",
           ("Python" in live3 and "JavaScript" in live3), live3.split("\n")[2][:60])
    report("كل مادة بنسبتها الصحيحة (50% و 25%)",
           ("50%" in live3 and "25%" in live3))
    report("شريط النسبة بنفس الشكل", "▓" in live3 and "░" in live3)
    report("المادة الحالية مش بتخلط النسبتين", fj3.stats()["pct"] == 50,
           "%d%%" % fj3.stats()["pct"])
    final = b.final_text(fj2)
    report("النسبة ظاهرة في الملخص النهائي", "%" in final and "مادة" in final)

    # 11) إشعارات المالك
    tg2 = FakeTg()
    b2 = bot.Bot(tg2)          # المدير بيعمل on_event = b2._on_event
    bot_store.add_user(666)
    bot_store.set_user(666, code="11", password="22", subject="qureo_python")
    job6, _err = b2.mgr.submit(666, "11", "22", "qureo_python")
    deadline = time.time() + 20
    while time.time() < deadline and (job6 is None or job6.running):
        time.sleep(0.15)
    owner_msgs = [t for c, t, _ in tg2.sent if c == OWNER]
    report("إشعار للمالك لما مادة تخلص", any(("خلص" in t or "فشل" in t) and "%" in t
                                             for t in owner_msgs),
           (owner_msgs[-1][:60] if owner_msgs else "مفيش رسالة"))
    report("الإشعار فيه نسبة المادة", any("مادة" in t and "%" in t for t in owner_msgs))

    # فشل فصل → إشعار مرة واحدة بس
    # بعد إعادة التدوير المحلّل بيتمسح، والتقرير بيفضل في job.report
    job6.report = [{"seq": 3, "name": "الفصل الثالث", "id": "103",
                    "status": "failed", "detail": "فشل الاختبار"}]
    b2._scan_failures(job6)
    fail_msgs = [t for c, t, _ in tg2.sent if c == OWNER and "فشل" in t and "المادة:" in t]
    b2._scan_failures(job6)
    fail_msgs2 = [t for c, t, _ in tg2.sent if c == OWNER and "فشل" in t and "المادة:" in t]
    report("إشعار للمالك عند فشل فصل", len(fail_msgs) == 1, "عدد: %d" % len(fail_msgs))
    report("إشعار الفشل فيه المادة والفصل والسبب",
           bool(fail_msgs) and ("المادة" in fail_msgs[0] and "فصل 3" in fail_msgs[0]
                                and "فشل الاختبار" in fail_msgs[0]))
    report("مفيش تكرار لإشعار نفس الفصل", len(fail_msgs2) == len(fail_msgs),
           "بعد التكرار: %d" % len(fail_msgs2))

    # 12) الاستكمال التلقائي بعد إعادة التشغيل
    bot_store.add_user(777)
    bot_store.set_user(777, code="33", password="44", subject="qureo_python",
                       status="running")
    tg3 = FakeTg()
    b3 = bot.Bot(tg3)
    resumed = b3._resume_interrupted()
    report("الاستكمال التلقائي بيعيد تشغيل اللي كان شغال", 777 in resumed, str(resumed))
    report("صاحب الحساب بيتبلّغ بالاستكمال",
           any(c == 777 and "استكملت" in t for c, t, _ in tg3.sent))
    deadline = time.time() + 20
    while time.time() < deadline and any(j.running for j in b3.mgr.jobs.values()):
        time.sleep(0.15)
    report("الشغل المستكمل خلص", all(not j.running for j in b3.mgr.jobs.values()))

    # 13) الإشعار الدائم: مش بينهار لو termux-notification مش موجود
    import bot_notify
    report("نص الإشعار الدائم بيتكوّن", bool(bot_notify.status_text(b2.mgr)))
    ok_no_crash = bot_notify.update("تجربة", log=lambda m: None, min_interval=0) in (True, False)
    report("الإشعار الدائم بيشتغل أو بيكمل بهدوء", ok_no_crash)

    # 14) مفيش رسالة لكل فصل: رسالة واحدة لكل عملية + تنبيه فشل واحد
    tg4 = FakeTg()
    b4 = bot.Bot(tg4)
    bot_store.add_user(888)
    bot_store.set_user(888, code="55", password="66", subject="qureo_python")
    before = len(tg4.sent)
    b4.start_job(888, 888, "qureo_python")
    job8 = b4.mgr.get(888)
    deadline = time.time() + 20
    while time.time() < deadline and job8 is not None and job8.running:
        time.sleep(0.15)
    time.sleep(0.2)
    user_msgs = [t for c, t, _ in tg4.sent[before:] if c == 888]
    report("رسالة واحدة بس في شات المستخدم للعملية كلها", len(user_msgs) == 1,
           "عدد الرسائل: %d" % len(user_msgs))
    report("كل التحديثات اتعملت بالتعديل مش برسائل",
           any(mid == job8.message_id for c, mid, _t in tg4.edits if c == 888))

    # 3 فصول فاشلة → تنبيه واحد للمالك (مش 3 رسائل)
    job8.report = [
        {"seq": 1, "name": "فصل 1", "id": "1", "status": "failed", "detail": "خطأ أ"},
        {"seq": 2, "name": "فصل 2", "id": "2", "status": "failed", "detail": "خطأ ب"},
        {"seq": 3, "name": "فصل 3", "id": "3", "status": "failed", "detail": "خطأ ج"},
    ]
    before_fail = [t for c, t, _ in tg4.sent if c == OWNER]
    b4._scan_failures(job8)
    b4._scan_failures(job8)
    b4._scan_failures(job8)
    after_fail = [t for c, t, _ in tg4.sent if c == OWNER]
    report("3 فصول فاشلة = تنبيه واحد للمالك", len(after_fail) - len(before_fail) == 1,
           "رسائل جديدة: %d" % (len(after_fail) - len(before_fail)))
    report("التنبيه بيقول عدد الفصول اللي فشلت",
           bool(after_fail) and ("3" in after_fail[-1] and "فشل" in after_fail[-1]))

    # 15) الخيارات الخمسة زي شاشة الأداة
    kb = bot.kb_subjects()["inline_keyboard"]
    labels = [row[0]["text"] for row in kb]
    report("خمسة خيارات بالظبط", len(labels) == 5, str(len(labels)))
    expected = ["JavaScript — حسب حسابك", "الثقافة المالية", "Qureo",
                "الاثنين معًا", "لعبة الأسهم"]
    report("نصوص الخيارات زي الأداة",
           all(e in l for e, l in zip(expected, labels)),
           " | ".join(labels)[:120])
    # مفيش اسم بيقفل على صف أو نطاق مش تحت إيدينا
    all_words = " | ".join(labels + [v["desc"] for v in bot_jobs.SUBJECTS.values()])
    report("مفيش خيار بيدّعي صف معيّن",
           not any(w in all_words for w in ("الثانوي", "الثانوى", "الصف الأول",
                                            "الصف الاول", "كامل للمنهج")),
           all_words[:140])
    report("اسم JavaScript بيقول إنه حسب الحساب",
           "حسب حسابك" in bot_jobs.SUBJECTS["js_secondary"]["label"]
           and "حسابك" in bot_jobs.SUBJECTS["js_secondary"]["desc"])
    report("اللعبة في القايمة من غير شرط كمبيوتر",
           "لعبة الأسهم" in labels[4] and "كمبيوتر" not in labels[4],
           labels[4][:80])

    tg5 = FakeTg()
    b5 = bot.Bot(tg5)
    bot_store.add_user(1234)
    bot_store.set_user(1234, code="77", password="88")
    # اختيار اللعبة: رسالة صريحة + مفيش شغل
    b5.handle({"callback_query": {"id": "g1", "from": {"id": 1234},
                                  "message": {"message_id": 1, "chat": {"id": 1234}},
                                  "data": "subj:game"}})
    report("اللعبة بتختار زي أي مادة (مش بترفض)",
           any("تأكيد" in t or "جاهز" in t for t in tg5.all_texts())
           and not any("كمبيوتر" in t for t in tg5.all_texts()),
           " | ".join(tg5.all_texts())[:100])
    report("اللعبة ما بتشغّلش أي عملية", b5.mgr.get(1234) is None)

    # مادة بمحتاج لغة: بتسأل اللغة
    b5.handle({"callback_query": {"id": "g2", "from": {"id": 1234},
                                  "message": {"message_id": 2, "chat": {"id": 1234}},
                                  "data": "subj:js_secondary"}})
    report("JavaScript بتسأل اللغة", any("اختار اللغة" in t for t in tg5.all_texts()))
    b5.handle({"callback_query": {"id": "g3", "from": {"id": 1234},
                                  "message": {"message_id": 3, "chat": {"id": 1234}},
                                  "data": "lang:js_secondary:en"}})
    report("اختيار اللغة بيظهر في التأكيد",
           any("اللغة" in t and "لغات" in t for t in tg5.all_texts()))
    report("اللغة اتخزنت", bot_store.get_user(1234).get("lang") == "en")

    # الاثنين معًا موجود كخيار وبيتعامل معاه
    report("خيار الاثنين معًا مربوط بصناعة صحيحة",
           "both" in bot_jobs.FACTORIES and bot_jobs.SUBJECTS["both"]["kind"] == "both")
    # المفاتيح القديمة لسه بتشتغل
    report("المفاتيح القديمة بتتحول للمفاتيح الجديدة",
           bot_jobs.normalize_key("qureo_python") == "qureo"
           and bot_jobs.normalize_key("qureo_js") == "js_secondary")

    # 17) لوحة التحكم
    import bot_panel
    os.environ.pop("BOT_ADMIN_ID", None)
    report("لوحة التحكم مقفولة لو مفيش أدمن", not bot_panel.Panel(b).enabled())

    ADMIN = 424242
    os.environ["BOT_ADMIN_ID"] = str(ADMIN)
    tg8 = FakeTg()
    b8 = bot.Bot(tg8)
    panel = b8.panel
    report("اللوحة بتتفعّل لما الأدمن متحدد", panel.enabled() and panel.is_admin(ADMIN))
    report("الأدمن مش أي حد تاني", not panel.is_admin(999))

    bot_store.add_user(ADMIN)
    bot_store.add_user(7771)
    # غير الأدمن: مفيش أي إشارة
    b8.handle({"message": {"message_id": 1, "chat": {"id": 7771},
                           "from": {"id": 7771}, "text": "/admin"}})
    report("غير الأدمن مش شايف اللوحة ولا إشارة ليها",
           any("أمر غير معروف" in t for t in tg8.all_texts())
           and not any("لوحة التحكم" in t for t in tg8.all_texts()))
    # غير الأدمن يضغط زر لوحة → مفيش رد ومفيش تنفيذ
    b8.panel.handle({"id": "x", "from": {"id": 7771},
                     "message": {"message_id": 2, "chat": {"id": 7771}},
                     "data": "adm:pause"})
    report("غير الأدمن مش قادر ينفّذ أوامر اللوحة", not bot_store.load_settings().get("paused"))

    # الأدمن يفتح اللوحة
    b8.handle({"message": {"message_id": 3, "chat": {"id": ADMIN},
                           "from": {"id": ADMIN}, "text": "/admin"}})
    report("الأدمن بيشوف اللوحة", any("لوحة التحكم" in t for t in tg8.all_texts()))

    # 1) اللي شغال دلوقتي
    bot_store.set_user(7771, code="1", password="2", subject="qureo")
    job9, _e = b8.mgr.submit(7771, "1", "2", "qureo")
    time.sleep(0.2)
    panel.handle({"id": "a1", "from": {"id": ADMIN},
                  "message": {"message_id": 4, "chat": {"id": ADMIN}},
                  "data": "adm:running"})
    running_txt = [t for t in tg8.all_texts() if "شغال دلوقتي" in t or "اللي شغال" in t]
    report("اللوحة بتعرض اللي شغال بنسبته",
           bool(running_txt) and any("%" in t and "7771" in t for t in running_txt))

    # 2) إيقاف مستخدم معيّن
    panel.handle({"id": "a2", "from": {"id": ADMIN},
                  "message": {"message_id": 5, "chat": {"id": ADMIN}},
                  "data": "adm:stop:7771"})
    time.sleep(0.2)
    report("الأدمن بيوقف مستخدم معيّن", job9.stop_event.is_set())
    report("الوقف بيأكد في الرد", any("اتوقف" in t for t in tg8.all_texts()))

    # 3) عدد التشغيل المتزامن (بيتحفظ)
    panel.handle({"id": "a3", "from": {"id": ADMIN},
                  "message": {"message_id": 6, "chat": {"id": ADMIN}},
                  "data": "adm:workers_set:2"})
    report("تغيير عدد التشغيل المتزامن",
           b8.mgr.max_running == 2 and bot_store.load_settings()["max_running"] == 2)
    b9 = bot.Bot(FakeTg())
    b9.apply_settings()
    report("العدد بيتحفظ ويرجع بعد إعادة التشغيل", b9.mgr.max_running == 2)

    # 3ب) عدد المحاولات (شاشة جديدة: فصل 10 / سؤال 5، بتتحفظ وبتوصل للحلّال)
    panel.handle({"id": "a3b", "from": {"id": ADMIN},
                  "message": {"message_id": 60, "chat": {"id": ADMIN}},
                  "data": "adm:attempts"})
    att_txt = [t for t in tg8.all_texts() if "عدد المحاولات" in t]
    report("اللوحة بتعرض شاشة عدد المحاولات",
           bool(att_txt) and any("محاولات الفصل" in t for t in att_txt))
    report("الشاشة بتوري 10 فصل و5 سؤال",
           any("10" in t and "5" in t for t in att_txt))
    panel.handle({"id": "a3c", "from": {"id": ADMIN},
                  "message": {"message_id": 61, "chat": {"id": ADMIN}},
                  "data": "adm:set_attempts:chapter_attempts:7"})
    panel.handle({"id": "a3d", "from": {"id": ADMIN},
                  "message": {"message_id": 62, "chat": {"id": ADMIN}},
                  "data": "adm:set_attempts:question_retries:3"})
    st_att = bot_store.load_settings()
    report("تغيير عدد المحاولات بيتحفظ",
           st_att["chapter_attempts"] == 7 and st_att["question_retries"] == 3,
           "فصل %s / سؤال %s" % (st_att["chapter_attempts"], st_att["question_retries"]))
    import qureo_solver as _qs
    report("المحاولات بتوصل للحلّال فعليًا",
           _qs.MAX_CHAPTER_ATTEMPTS == 7 and _qs.MAX_QUESTION_RETRIES == 3,
           "فصل %d / سؤال %d" % (_qs.MAX_CHAPTER_ATTEMPTS, _qs.MAX_QUESTION_RETRIES))
    panel.handle({"id": "a3e", "from": {"id": ADMIN},
                  "message": {"message_id": 63, "chat": {"id": ADMIN}},
                  "data": "adm:set_attempts:chapter_attempts:999"})
    report("الحد الأقصى بيمنع قيمة غلط",
           bot_store.load_settings()["chapter_attempts"] == 20,
           "القيمة: %s" % bot_store.load_settings()["chapter_attempts"])
    panel.handle({"id": "a3f", "from": {"id": ADMIN},
                  "message": {"message_id": 64, "chat": {"id": ADMIN}},
                  "data": "adm:set_attempts:chapter_attempts:10"})
    panel.handle({"id": "a3g", "from": {"id": ADMIN},
                  "message": {"message_id": 65, "chat": {"id": ADMIN}},
                  "data": "adm:set_attempts:question_retries:5"})
    report("رجّعنا القيم الافتراضية (10/5)",
           bot_store.load_settings()["chapter_attempts"] == 10
           and bot_store.load_settings()["question_retries"] == 5)

    # 4) إيقاف/تشغيل البوت
    panel.handle({"id": "a4", "from": {"id": ADMIN},
                  "message": {"message_id": 7, "chat": {"id": ADMIN}},
                  "data": "adm:pause"})
    report("الإيقاف المؤقت بيتسجل", bot_store.load_settings().get("paused") is True)
    report("الإيقاف المؤقت بيمنع بدء عمليات جديدة",
           b8.mgr.submit(7771, "1", "2", "qureo")[0] is None)
    panel.handle({"id": "a5", "from": {"id": ADMIN},
                  "message": {"message_id": 8, "chat": {"id": ADMIN}},
                  "data": "adm:pause"})
    report("التشغيل تاني بيرجع يسمح بالبدء",
           bot_store.load_settings().get("paused") is False)

    # 5) إحصائيات اليوم
    b8.panel.record(job9)
    stats = bot_store.load_stats()
    report("إحصائيات اليوم بتتسجل", stats["runs"] >= 1, "عمليات: %d" % stats["runs"])
    panel.handle({"id": "a6", "from": {"id": ADMIN},
                  "message": {"message_id": 9, "chat": {"id": ADMIN}},
                  "data": "adm:stats"})
    report("اللوحة بتعرض إحصائيات اليوم",
           any("إحصائيات اليوم" in t and "متوسط" in t for t in tg8.all_texts()))

    # 6) حظر / فك حظر
    panel.handle({"id": "a7", "from": {"id": ADMIN},
                  "message": {"message_id": 10, "chat": {"id": ADMIN}},
                  "data": "adm:ban:7771"})
    report("الحظر بيشيله من القائمة", 7771 not in bot_store.load_allow()["ids"])
    b8.handle({"message": {"message_id": 11, "chat": {"id": 7771},
                           "from": {"id": 7771}, "text": "/start"}})
    report("المحظور مش قادر يستخدم البوت",
           any("مش مسموح" in t for t in tg8.all_texts()))
    panel.handle({"id": "a8", "from": {"id": ADMIN},
                  "message": {"message_id": 12, "chat": {"id": ADMIN}},
                  "data": "adm:unban:7771"})
    report("فك الحظر بيرجّعه", 7771 in bot_store.load_allow()["ids"])

    # 7) تنظيف الملفات + مسح البنك بتأكيد
    bank = bot_store.user_bank(7771)
    os.makedirs(os.path.dirname(bank), exist_ok=True)
    with open(bank, "w", encoding="utf-8") as f:
        json.dump({"1": {"q": ["choice", 1]}}, f)
    stale = os.path.join(bot_store.DATA_ROOT, "x.tmp")
    with open(stale, "w") as f:
        f.write("y")
    os.utime(stale, (time.time() - 3600, time.time() - 3600))
    panel.handle({"id": "a9", "from": {"id": ADMIN},
                  "message": {"message_id": 13, "chat": {"id": ADMIN}},
                  "data": "adm:clean"})
    report("تنظيف الملفات بيشيل المؤقت", not os.path.exists(stale))
    report("التنظيف ما بيمسحش البنك", os.path.exists(bank))
    panel.handle({"id": "a10", "from": {"id": ADMIN},
                  "message": {"message_id": 14, "chat": {"id": ADMIN}},
                  "data": "adm:clearbank:7771"})
    report("مسح البنك محتاج تأكيد", os.path.exists(bank)
           and any("أكد" in t for t in tg8.all_texts()))
    panel.handle({"id": "a11", "from": {"id": ADMIN},
                  "message": {"message_id": 15, "chat": {"id": ADMIN}},
                  "data": "adm:clearbank_yes:7771"})
    report("بعد التأكيد البنك بيتمسح", not os.path.exists(bank))
    os.environ.pop("BOT_ADMIN_ID", None)

    # ---------------------------------------------------------- 8) المشاكل
    import bot_problems
    tg9 = FakeTg()
    b9b = bot.Bot(tg9)
    bot_store.save_allow({"owner": ADMIN, "ids": [ADMIN]})
    os.environ["BOT_ADMIN_ID"] = str(ADMIN)
    jobx = bot_jobs.Job(4242, "1", "2", "qureo")
    jobx.solver = None

    # 3 أخطاء في نفس الفصل → تنبيه فوري للمالك
    entry = {"kind": "question_rejected", "subject": "Qureo", "chapter_seq": 7,
             "chapter_name": "الفصل السابع", "reason": '{"error": "rejected"}'}
    for _ in range(2):
        b9b._on_problem(jobx, dict(entry))
    early = [t for c, t, _ in tg9.sent if c == ADMIN]
    b9b._on_problem(jobx, dict(entry))
    after3 = [t for c, t, _ in tg9.sent if c == ADMIN]
    report("مفيش تنبيه قبل 3 أخطاء", len(early) == 0, "عدد: %d" % len(early))
    report("تنبيه فوري عند 3 أخطاء في نفس الفصل",
           any("3 أخطاء" in t and "الفصل: 7" in t for t in after3),
           (after3[-1][:70] if after3 else "مفيش"))
    report("التنبيه فيه سبب المنصة الحرفي",
           any("rejected" in t for t in after3))
    before = len([t for c, t, _ in tg9.sent if c == ADMIN])
    b9b._on_problem(jobx, dict(entry))
    report("التنبيه ما بيتكررش مع كل خطأ زيادة",
           len([t for c, t, _ in tg9.sent if c == ADMIN]) == before)

    # فصل لسه فاشل بعد جولات الإعادة → تنبيه بالسبب
    b9b._on_problem(jobx, {"kind": "chapter_unresolved", "subject": "Qureo",
                           "chapter_seq": 9, "chapter_name": "الفصل التاسع",
                           "reason": "الاختبار 1/2 — آخر سبب من المنصة: rejected"})
    unresolved = [t for c, t, _ in tg9.sent if c == ADMIN]
    report("تنبيه الفصل اللي لسه فاشل بعد الإعادة",
           any("لسه فاشل" in t and "الاختبار 1/2" in t for t in unresolved))

    # المسار اتغير
    b9b._on_problem(jobx, {"kind": "platform_drift",
                           "route": "GET /api/study/chapters/{id}/test",
                           "status": 404,
                           "reason": "⚠️ المسار اتغير: GET ... رجع 404"})
    drift = [t for c, t, _ in tg9.sent if c == ADMIN]
    report("تنبيه المسار اتغير فيه اسم المسار",
           any("المسار اتغير" in t and "/test" in t for t in drift))

    # شاشة المشاكل في اللوحة: اللي اتصلح لوحده واللي لسه محتاج تدخّل
    bot_problems.add("chapter_fixed", "اتصلح أوتوماتيك في جولة الإعادة 1",
                     uid=4242, subject="Qureo", chapter_seq=5)
    bot_problems.add("chapter_unresolved", "الاختبار 1/2 — سؤال لسه مش مظبوط",
                     uid=4242, subject="Qureo", chapter_seq=9)
    bot_problems.add("question_rejected", '{"error": "rejected"}',
                     uid=4242, subject="Qureo", chapter_seq=5, question_id="1051",
                     status=400)
    bot_problems.save_run({"uid": 4242, "subject": "Qureo", "subject_key": "qureo",
                           "chapters": [{"seq": 1, "attempts": 2},
                                        {"seq": 2, "attempts": 4}],
                           "failed": [{"seq": 9, "id": "109"}]})
    b9b.panel.handle({"id": "p1", "from": {"id": ADMIN},
                      "message": {"message_id": 90, "chat": {"id": ADMIN}},
                      "data": "adm:problems"})
    ptxt = [t for t in tg9.all_texts() if "المشاكل" in t]
    report("اللوحة فيها قسم المشاكل", bool(ptxt))
    report("قسم المشاكل بيوري اللي اتصلح أوتوماتيك",
           any("اتصلح أوتوماتيك" in t for t in ptxt))
    report("قسم المشاكل بيوري اللي لسه محتاج تدخّل",
           any("لسه محتاج تدخّل" in t for t in ptxt))
    report("قسم المشاكل بيوري سبب المنصة للرفض",
           any("rejected" in t for t in ptxt))
    b9b.panel.handle({"id": "p2", "from": {"id": ADMIN},
                      "message": {"message_id": 91, "chat": {"id": ADMIN}},
                      "data": "adm:problemday"})
    dtxt = [t for t in tg9.all_texts() if "مشاكل اليوم" in t]
    report("تقرير مشاكل اليوم موجود", bool(dtxt))
    report("تقرير اليوم فيه عدد الأخطاء",
           any("إجمالي الأخطاء" in t for t in dtxt))
    report("تقرير اليوم فيه الفصل الأكثر تكرارًا",
           any("الأكثر تكرارًا" in t for t in dtxt))
    report("تقرير اليوم فيه متوسط المحاولات",
           any("متوسط المحاولات" in t and "3.0" in t for t in dtxt),
           (dtxt[-1].splitlines()[-2] if dtxt else ""))

    # ---------------------------------------------------------- 9) إعادة التدوير
    class _FakeSolver:
        def __init__(self):
            self.jar = {"cookie": "abc"}
            self.answers = {"101": {"q": ["choice", 1]}}
            self.subject_stats = {"Qureo": {"chapters_done": 1}}
            self.chapter_report = []
            self.disposed = False

        def dispose(self):
            self.disposed = True

    fjob = bot_jobs.Job(5150, "1", "2", "qureo")
    fsolv = _FakeSolver()
    fjob.solver = fsolv
    udir = bot_store.user_dir(5150)
    tmpfile = os.path.join(udir, "run.tmp")
    with open(tmpfile, "w") as f:
        f.write("x")
    closed, removed, took = bot_jobs._teardown(fjob)
    report("إعادة التدوير بتقفل الجلسة", fsolv.disposed and closed)
    report("الكوكيز وأي حالة في الذاكرة اترمت",
           fsolv.jar is None and fsolv.answers is None and fjob.solver is None)
    report("ملفات التشغيل المؤقتة اتمسحت", not os.path.exists(tmpfile),
           "اتمسح: %d ملف" % removed)
    report("إعادة التدوير بتاخد ثواني قليلة (in-process)",
           took < 1.0, "%.3f ثانية" % took)

    # تشغيل A ثم B: مفيش أي أثر من A
    bank_a = bot_store.user_bank(5151)
    os.makedirs(os.path.dirname(bank_a), exist_ok=True)
    with open(bank_a, "w", encoding="utf-8") as f:
        json.dump({"101": {"1011": ["choice", 1]}}, f)
    tg10 = FakeTg()
    b10 = bot.Bot(tg10)
    bot_store.add_user(5151)
    bot_store.add_user(5152)
    ja, _e = b10.mgr.submit(5151, "1", "2", "qureo")
    deadline = time.time() + 20
    while time.time() < deadline and (ja is None or ja.running):
        time.sleep(0.1)
    a_lines = list(ja.lines) if ja is not None else []
    a_teardown = getattr(ja, "teardown_seconds", None)
    jb, _e = b10.mgr.submit(5152, "3", "4", "qureo")
    deadline = time.time() + 20
    while time.time() < deadline and (jb is None or jb.running):
        time.sleep(0.1)
    report("العملية اللي خلصت اتشالت من الذاكرة",
           b10.mgr.get(5151) is None and b10.mgr.active == 0)
    report("الطابور اتفضى للعملية اللي بعدها", b10.mgr.queued_count() == 0)
    report("مفيش ملفات مؤقتة سايبة من العملية الأولى",
           not [n for n in os.listdir(udir) if n.endswith(".tmp")])
    try:
        with open(bank_a, encoding="utf-8") as _f:
            _bank_data = json.load(_f)
    except Exception:
        _bank_data = {}
    report("بنك صاحب العملية الأولى زي ما هو",
           os.path.exists(bank_a) and
           _bank_data.get("101", {}).get("1011") == ["choice", 1])
    report("العملية التانية عملية جديدة من الأول (مش نفس الكائن ولا حالته)",
           jb is not None and jb is not ja
           and jb.progress.get("done") == 0
           and jb.message_id is None
           and not jb.stop_event.is_set()
           and jb.lines[:1] == a_lines[:1])
    report("العملية التانية بدأت بتقدّم صفر",
           jb is not None and jb.progress.get("done") == 0)
    report("زمن إعادة التدوير متسجل في العملية",
           isinstance(a_teardown, (int, float)) and a_teardown < 1.0,
           "%.3f ثانية" % (a_teardown or 0))

    # ---------------------------------------------------------- 10) الأوامر من أي حالة
    os.environ["BOT_ADMIN_ID"] = str(ADMIN)
    tg11 = FakeTg()
    b11 = bot.Bot(tg11)
    U = ADMIN
    bot_store.save_allow({"owner": U, "ids": [U]})

    def _say(text, mid):
        b11.handle({"message": {"message_id": mid, "chat": {"id": U},
                                "from": {"id": U}, "text": text}})

    # (أ) البوت مستني الكود، والمستخدم بيبعت /admin
    _say("/start", 301)
    report("بعد /start البوت مستني الكود",
           bot_store.get_user(U).get("pending") == "wait_code",
           "الحالة: %s" % bot_store.get_user(U).get("pending"))
    before = len(tg11.all_texts())
    _say("/admin", 302)
    report("/admin بيفتح اللوحة وهو مستني الكود",
           any("لوحة التحكم" in t for t in tg11.all_texts()[before:]))
    report("حالة الانتظار بتتصفّر بعد /admin",
           bot_store.get_user(U).get("pending") is None)

    # (ب) نفس الحالة، وأمر من غير سلاش (زي اللي حصل في الصورة)
    _say("/start", 303)
    before = len(tg11.all_texts())
    _say("admin", 304)
    report("admin من غير سلاش بيفتح اللوحة",
           any("لوحة التحكم" in t for t in tg11.all_texts()[before:]),
           (tg11.all_texts()[-1][:60] if tg11.all_texts() else ""))
    report("حالة الانتظار بتتصفّر بعد admin",
           bot_store.get_user(U).get("pending") is None)

    # (ج) البوت مستني الباسورد، والمستخدم بيبعت /admin
    _say("/start", 305)
    _say("471165371", 306)
    report("الكود لوحده بيخلي البوت يستنى الباسورد",
           bot_store.get_user(U).get("pending") == "wait_pass",
           "الحالة: %s" % bot_store.get_user(U).get("pending"))
    before = len(tg11.all_texts())
    _say("/admin", 307)
    report("/admin بيفتح اللوحة وهو مستني الباسورد",
           any("لوحة التحكم" in t for t in tg11.all_texts()[before:]))
    report("حالة انتظار الباسورد بتتصفّر بعد /admin",
           bot_store.get_user(U).get("pending") is None
           and bot_store.get_user(U).get("pending_code") is None)

    # (د) أوامر تانية من نفس الحالة
    _say("/start", 308)
    before = len(tg11.all_texts())
    _say("/status", 309)
    report("/status بيشتغل وهو مستني الكود",
           any(("مفيش عملية" in t or "الحالة" in t or "طابور" in t)
               for t in tg11.all_texts()[before:]))
    report("حالة الانتظار بتتصفّر بعد /status",
           bot_store.get_user(U).get("pending") is None)

    # (هـ) بيانات الدخول نفسها لسه بتشتغل عادي من الحالة
    _say("/start", 310)
    before = len(tg11.all_texts())
    _say("471165371 MySecretPass", 311)
    report("الكود والباسورد في رسالة واحدة لسه بيشتغلوا",
           any("استلمت البيانات" in t for t in tg11.all_texts()[before:]))
    report("الحالة بتتصفّر بعد استلام البيانات",
           bot_store.get_user(U).get("pending") is None)
    report("الباسورد مش ظاهر في أي رسالة",
           not any("MySecretPass" in t for t in tg11.all_texts()))

    # (و) الكود في رسالة والباسورد في رسالة تانية
    _say("/start", 312)
    _say("471165371", 313)
    before = len(tg11.all_texts())
    _say("MySecretPass2", 314)
    report("الباسورد في رسالة تانية بيكمّل البيانات",
           any("استلمت البيانات" in t for t in tg11.all_texts()[before:])
           and bot_store.get_user(U).get("pending") is None)

    # (ز) علامة اتجاه مخفية قبل السلاش (نفس مشكلة الكيبورد العربي)
    _say("/start", 315)
    before = len(tg11.all_texts())
    _say("\u200f/admin", 316)
    report("علامة اتجاه مخفية قبل /admin ما بتلغيش الأمر",
           any("لوحة التحكم" in t for t in tg11.all_texts()[before:])
           and bot_store.get_user(U).get("pending") is None)
    os.environ.pop("BOT_ADMIN_ID", None)

    # ---------------------------------------------------------- 11) ملف الأدمن في أي مكان
    old_home = os.environ.get("HOME")
    old_env_admin = os.environ.pop("BOT_ADMIN_ID", None)
    fake_home = os.path.join(tmp, "home")
    data_like = os.path.join(fake_home, ".qureo_solver_data")
    os.makedirs(data_like, exist_ok=True)
    os.environ["HOME"] = fake_home
    for cand in bot_store.admin_paths():
        try:
            os.remove(cand)
        except OSError:
            pass
    admin_file = os.path.join(data_like, "bot_admin.txt")
    with open(admin_file, "w", encoding="utf-8") as f:
        f.write("4242\n")
    uid_found, path_found = bot_store.admin_source()
    report("ملف الأدمن في مجلد البيانات (مش مجلد التطبيق) بيتقرا",
           uid_found == 4242, "المعرّف: %s · المسار: %s" % (uid_found, path_found))
    line_on = bot_store.admin_status_line()
    report("سطر البدء بيقول اللوحة شغالة وبأي معرّف",
           "شغالة" in line_on and "4242" in line_on, line_on[:90])
    tgA = FakeTg()
    bA = bot.Bot(tgA)
    report("اللوحة مفتوحة للأدمن ده ومقفولة لغيره",
           bA.panel.is_admin(4242) and not bA.panel.is_admin(4243))
    # نفس الملف بس في مجلد التطبيق كمان (لازم يتقري برضه)
    os.remove(admin_file)
    app_admin = os.path.join(os.path.dirname(os.path.abspath(bot.__file__)), "bot_admin.txt")
    wrote_app = False
    try:
        with open(app_admin, "w", encoding="utf-8") as f:
            f.write("5555\n")
        wrote_app = True
        report("ملف الأدمن جنب الكود بيتقرا كمان", bot_store.admin_id() == 5555,
               "المعرّف: %s" % bot_store.admin_id())
    finally:
        if wrote_app:
            try:
                os.remove(app_admin)
            except OSError:
                pass
    line_off = bot_store.admin_status_line()
    report("لو مفيش ملف: السطر بيقول مقفولة وفين دوّرنا",
           "مقفولة" in line_off and "bot_admin.txt" in line_off, line_off[:110])
    os.environ["HOME"] = old_home if old_home else "/root"
    if old_env_admin is not None:
        os.environ["BOT_ADMIN_ID"] = old_env_admin

    # ---------------------------------------------------------- 12) الأمر المجهول
    os.environ["BOT_ADMIN_ID"] = str(ADMIN)
    tg12 = FakeTg()
    b12 = bot.Bot(tg12)
    U2 = ADMIN
    bot_store.save_allow({"owner": U2, "ids": [U2]})

    def _say2(text, mid):
        b12.handle({"message": {"message_id": mid, "chat": {"id": U2},
                                "from": {"id": U2}, "text": text}})

    # حالة انتظار الكود
    _say2("/start", 401)
    before = len(tg12.all_texts())
    _say2("/blahblah", 402)
    got = tg12.all_texts()[before:]
    report("أمر مجهول في حالة انتظار الكود بيرد أمر غير معروف",
           any("أمر غير معروف" in t for t in got), (got[-1][:60] if got else "مفيش"))
    report("أمر مجهول ما اتحولش لكود",
           not any("استلمت الكود" in t or "استلمت البيانات" in t for t in got))
    report("حالة الانتظار بتتصفّر بعد الأمر المجهول",
           bot_store.get_user(U2).get("pending") is None)

    # حالة انتظار الباسورد
    _say2("/start", 403)
    _say2("471165371", 404)
    before = len(tg12.all_texts())
    _say2("/unknowncmd", 405)
    got = tg12.all_texts()[before:]
    report("أمر مجهول في حالة انتظار الباسورد بيرد أمر غير معروف",
           any("أمر غير معروف" in t for t in got))
    report("أمر مجهول ما اتحولش لباسورد",
           not any("استلمت البيانات" in t for t in got))
    report("الحالة بتتصفّر بعد الأمر المجهول (باسورد)",
           bot_store.get_user(U2).get("pending") is None
           and bot_store.get_user(U2).get("pending_code") is None)

    # رسالة الأمر المجهول ما اتمسحتش كأنها بيانات دخول
    report("رسالة الأمر المجهول ما اتمسحتش",
           (U2, 405) not in tg12.deleted)
    os.environ.pop("BOT_ADMIN_ID", None)

    # ---------------------------------------------------------- 13) الاثنين معًا
    real_spx, real_qureo = bot_jobs._make_spx, bot_jobs._make_qureo
    seen = {}

    class _PartSpx:
        def __init__(self):
            self.subject_stats = {"الثقافة المالية (عربي)": {
                "chapters_total": 134, "chapters_done": 134, "answers_written": 0,
                "questions_available": 134, "bank_answers": 134}}
            self.current_subject = "الثقافة المالية (عربي)"
            self.chapter_report = []

    class _PartQureo:
        def __init__(self, stats):
            self.subject_stats = stats if stats is not None else {}
            self.current_subject = ""
            self.chapter_report = []
            self.done = 6

        def run(self):
            self.current_subject = "Python"
            complete = self.done >= 10
            self.subject_stats["Python"] = {
                "chapters_total": 10, "chapters_done": self.done,
                "answers_written": 0 if complete else 9,
                "questions_available": 12, "bank_answers": 12 if complete else 9}

    def _fake_spx(job):
        seen["spx_subject"] = job.subject.get("subject")
        seen["spx_courses"] = job.subject.get("courses")
        solver = _PartSpx()
        job.solver = solver
        return solver, lambda: None

    def _fake_qureo(job, stats=None):
        seen["qureo_courses"] = job.subject.get("courses")
        seen["qureo_stats_shared"] = stats is not None
        solver = _PartQureo(stats)
        job.solver = solver
        return solver, solver.run

    bot_jobs._make_spx, bot_jobs._make_qureo = _fake_spx, _fake_qureo
    try:
        both = bot_jobs.Job(4242, "1", "2", "both")
        both.lang = "ar"
        comp, run_both = bot_jobs._make_both(both)
        import contextlib
        import io as _io
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            run_both()
        report("الاثنين معًا بيشغّل الثقافة المالية بمادتها الصح",
               seen.get("spx_subject") == "7", "subject=%s" % seen.get("spx_subject"))
        report("الاثنين معًا بيشغّل Qureo بمساراتها (مش مادة الاثنين)",
               seen.get("qureo_courses") == ["Python", "JavaScript"],
               "courses=%s" % (seen.get("qureo_courses"),))
        report("Qureo بياخد نفس قاموس الإحصاءات (النسبة الحية)",
               seen.get("qureo_stats_shared") is True)
        report("مفيش جزء فشل في التشغيل",
               not comp.errors, "أخطاء: %s" % (comp.errors,))
        report("الملخص فيه سطر لكل مادة",
               "الثقافة المالية" in " ".join(comp.subject_stats)
               and "Python" in comp.subject_stats,
               "المواد: %s" % list(comp.subject_stats.keys()))
        both.summary_text = bot_jobs._build_summary(both)
        summary = both.summary_text
        report("سطر نسبة الثقافة المالية موجود", "مادة الثقافة المالية" in summary)
        report("سطر نسبة Qureo موجود (المادة التانية ما بتختفيش)",
               "مادة Python" in summary)
        report("المادة اللي مالهاش شغل بتقول مفيش حاجة محتاجة تتحل",
               "مفيش حاجة محتاجة تتحل" in summary)

        # (أ) Qureo بيرمي استثناء: سطرين، وسطر Qureo فيه السبب الحقيقي
        def _bad_qureo(job, stats=None):
            raise KeyError("courses")

        bot_jobs._make_qureo = _bad_qureo
        both2 = bot_jobs.Job(4243, "1", "2", "both")
        comp2, run2 = bot_jobs._make_both(both2)
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            run2()
        both2.summary_text = bot_jobs._build_summary(both2)
        subj_lines = [l for l in both2.summary_text.splitlines() if l.startswith("📊 مادة")]
        report("Qureo بيفشل: سطرين مواد في الملخص", len(subj_lines) == 2,
               " | ".join(subj_lines)[:120])
        report("Qureo بيفشل: سطره فيه السبب الحقيقي",
               any("Qureo" in l and "courses" in l for l in subj_lines),
               " | ".join(l for l in subj_lines if "Qureo" in l)[:90])
        report("Qureo بيفشل: الثقافة المالية لسه معروضة بنتيجتها",
               any("الثقافة المالية" in l and "100%" in l for l in subj_lines))

        # (ب) Qureo مكتمل من قبل: سطرين، وكل واحد بيقول مفيش حاجة محتاجة تتحل
        def _done_qureo(job, stats=None):
            solver = _PartQureo(stats)
            solver.done = 10
            job.solver = solver
            return solver, solver.run

        bot_jobs._make_qureo = _done_qureo
        both3 = bot_jobs.Job(4244, "1", "2", "both")
        comp3, run3 = bot_jobs._make_both(both3)
        with contextlib.redirect_stdout(_io.StringIO()):
            run3()
        both3.summary_text = bot_jobs._build_summary(both3)
        lines3 = [l for l in both3.summary_text.splitlines() if l.startswith("📊 مادة")]
        report("Qureo مكتمل: سطرين مواد في الملخص", len(lines3) == 2,
               " | ".join(lines3)[:120])
        report("Qureo مكتمل: بيقول مفيش حاجة محتاجة تتحل للمادتين",
               both3.summary_text.count("مفيش حاجة محتاجة تتحل") == 2,
               "العدد: %d" % both3.summary_text.count("مفيش حاجة محتاجة تتحل"))

        # الرسالة الحية كمان بتقولها
        tgp = FakeTg()
        bp = bot.Bot(tgp)
        lines = bp._percent_lines(both)
        report("سطور النسبة الحية فيها المادتين",
               any("الثقافة المالية" in l for l in lines)
               and any("Python" in l for l in lines),
               " | ".join(lines)[:100])
        report("سطور النسبة الحية بتقول مكتملة لما مفيش شغل",
               any("مفيش حاجة محتاجة تتحل" in l for l in lines))
    finally:
        bot_jobs._make_spx, bot_jobs._make_qureo = real_spx, real_qureo

    # ---------------------------------------------------------- 14) الإعادة التلقائية
    real_delay = bot_jobs.AUTO_RESUME_DELAY
    real_factory = bot_jobs.FACTORIES["qureo"]
    bot_jobs.AUTO_RESUME_DELAY = 0.02
    bot_jobs.AUTO_RESUME_MAX = 3
    try:
        def _wait_idle(manager, uid, timeout=15):
            end = time.time() + timeout
            while time.time() < end:
                job = manager.get(uid)
                if (job is None or not job.running) and not manager.resume_pending(uid):
                    return True
                time.sleep(0.05)
            return False

        def _mk(fails_then_ok, pending_chapter=False):
            state = {"n": 0}

            def factory(job):
                state["n"] += 1
                n = state["n"]

                def run():
                    if fails_then_ok is not None and n <= fails_then_ok:
                        raise RuntimeError("المنصة قطعت الاتصال")
                    report = [{"seq": 1, "name": "فصل", "id": "1", "status": "written",
                               "detail": "اتحل", "correct": 2, "total": 2, "attempts": 1}]
                    if pending_chapter:
                        report.append({"seq": 2, "name": "فصل تاني", "id": "2",
                                       "status": "failed", "detail": "فشل الاختبار",
                                       "correct": 1, "total": 2, "attempts": 3,
                                       "needs_owner": True})
                    job.report = report
                job.solver = None
                return None, run
            return factory, state

        OWNER_ID = int(bot_store.load_allow().get("owner") or OWNER)
        # (أ) بتقع مرتين وبعدين تنجح → رجعت لوحده مرتين من غير ما حد يكتب /resume
        tgR = FakeTg()
        bR = bot.Bot(tgR)
        bot_store.add_user(9001)
        bot_jobs.FACTORIES["qureo"] = _mk(2)[0]
        j1, _e = bR.mgr.submit(9001, "1", "2", "qureo")
        ok_done = _wait_idle(bR.mgr, 9001)
        texts = [t for c, t, _ in tgR.sent if c == OWNER_ID]
        report("العملية اللي وقعت رجعت لوحده من غير /resume",
               ok_done and any("رجّعت الشغل لوحده" in t for t in texts),
               "رسائل: %d" % len(texts))
        report("بلاغ الإعادة فيه السبب والمحاولة",
               any("رجّعت الشغل لوحده" in t and "المنصة قطعت الاتصال" in t
                   and "1 من 3" in t for t in texts))
        report("بلاغ واحد لكل إعادة (مش سيل رسائل)",
               sum(1 for t in texts if "رجّعت الشغل لوحده" in t) == 2,
               "عدد البلاغات: %d" % sum(1 for t in texts if "رجّعت الشغل لوحده" in t))
        report("بعد النجاح مفيش إعادة جدولة",
               bR.mgr.resume_pending(9001) is None and bR.mgr.resume_attempts(9001) == 0)

        # (ب) بتفشل دايمًا → 3 محاولات وبعدين بلاغ إنها محتاجة تدخّل
        tgG = FakeTg()
        bG = bot.Bot(tgG)
        bot_store.add_user(9002)
        bot_jobs.FACTORIES["qureo"] = _mk(99)[0]
        bG.mgr.submit(9002, "1", "2", "qureo")
        _wait_idle(bG.mgr, 9002, timeout=25)
        time.sleep(0.4)
        gtexts = [t for c, t, _ in tgG.sent if c == OWNER_ID]
        report("بعد 3 محاولات بيقول للمالك إنه محتاج تدخّل",
               any("مقدرتش أكمّله لوحدي" in t for t in gtexts),
               "رسائل: %d | آخرها: %s" % (len(gtexts),
                                          (gtexts[-1][:70].replace("\n", " ") if gtexts else "-")))
        report("عدد الإعادات التلقائية 3 بالظبط",
               sum(1 for t in gtexts if "رجّعت الشغل لوحده" in t) == 3,
               "عدد: %d" % sum(1 for t in gtexts if "رجّعت الشغل لوحده" in t))
        report("بلاغ التخلي فيه السبب", any("المنصة قطعت الاتصال" in t for t in gtexts))

        # (ج) نجحت كاملة → مفيش إعادة تلقائية
        tgOk = FakeTg()
        bOk = bot.Bot(tgOk)
        bot_store.add_user(9003)
        bot_jobs.FACTORIES["qureo"] = _mk(0)[0]
        bOk.mgr.submit(9003, "1", "2", "qureo")
        _wait_idle(bOk.mgr, 9003)
        report("العملية اللي خلصت كاملة ما بتتعادش",
               not any("رجّعت الشغل لوحده" in t for c, t, _ in tgOk.sent if c == OWNER_ID)
               and bOk.mgr.resume_attempts(9003) == 0)

        # (د) المستخدم طلب الوقف → مفيش إعادة تلقائية
        tgS = FakeTg()
        bS = bot.Bot(tgS)
        bot_store.add_user(9004)

        def _slow_factory(job):
            def run():
                job.stop_event.set()
                raise RuntimeError("اتوقف بطلب المستخدم")
            job.solver = None
            return None, run

        bot_jobs.FACTORIES["qureo"] = _slow_factory
        bS.mgr.submit(9004, "1", "2", "qureo")
        _wait_idle(bS.mgr, 9004)
        report("الوقف بطلب المستخدم ما بيعملش إعادة تلقائية",
               bS.mgr.resume_attempts(9004) == 0
               and not any("رجّعت الشغل لوحده" in t for c, t, _ in tgS.sent))

        # (هـ) خلصت بس فيها فصل فاشل → إعادة تلقائية
        tgP = FakeTg()
        bP = bot.Bot(tgP)
        bot_store.add_user(9005)
        bot_jobs.FACTORIES["qureo"] = _mk(None, pending_chapter=True)[0]
        bP.mgr.submit(9005, "1", "2", "qureo")
        _wait_idle(bP.mgr, 9005, timeout=25)
        ptexts = [t for c, t, _ in tgP.sent if c == OWNER_ID]
        report("فصل فاشل واحد كفاية إنها ترجع لوحدها",
               any("رجّعت الشغل لوحده" in t for t in ptexts),
               "رسائل: %d" % len(ptexts))
        report("بلاغ الإعادة بيقول فيه كام فصل ناقص",
               any("فصول لسه ناقصة" in t for t in ptexts))

        # (و) /status بيقول إن الشغل راجع لوحده
        bot_jobs.FACTORIES["qureo"] = _mk(99)[0]
        bP.mgr._resume_at[9005] = time.time() + 30
        bP.mgr._resume_counts[9005] = 2
        status = bP.status_text(9005)
        report("/status بيقول إن الشغل راجع لوحده ومش محتاج /resume",
               "راجع لوحده" in status and "مش محتاج" in status, status[:80])
        bP.mgr._resume_at.pop(9005, None)
        bP.mgr._resume_counts.pop(9005, None)
    finally:
        bot_jobs.AUTO_RESUME_DELAY = real_delay
        bot_jobs.AUTO_RESUME_MAX = _real_resume_max
        bot_jobs.FACTORIES["qureo"] = real_factory

    # ---------------------------------------------------------- 15) لعبة الأسهم
    real_game = bot_jobs.FACTORIES["game"]

    class _GameStub:
        def __init__(self):
            self.subject_stats = {"لعبة الأسهم (30 يوم)": {
                "chapters_total": 30, "chapters_done": 30, "answers_written": 0,
                "questions_available": 0, "game": True}}
            self.current_subject = "لعبة الأسهم (30 يوم)"
            self.chapter_report = []
            self.last_result = {"grade": "SS", "totalScore": 96, "rank": 2,
                                "finalAssets": 900000, "profit": 400000,
                                "returnScore": 70, "diversityScore": 26}

        def run(self, code, password, start_new=True):
            return True, "ok"

    def _stub_game(job):
        solver = _GameStub()
        job.solver = solver
        return solver, lambda: solver.run(job.code, job.password)

    bot_jobs.FACTORIES["game"] = _stub_game
    try:
        tgGm = FakeTg()
        bGm = bot.Bot(tgGm)
        bot_store.add_user(9100)
        report("لعبة الأسهم مش ممنوعة كأنها كمبيوتر بس",
               not bot_jobs.SUBJECTS["game"].get("desktop_only"))
        jobGm, errGm = bGm.mgr.submit(9100, "1", "2", "game")
        report("لعبة الأسهم بتبدأ من البوت زي أي مادة",
               jobGm is not None and not errGm, "خطأ: %s" % errGm)
        deadline = time.time() + 15
        while time.time() < deadline and jobGm.running:
            time.sleep(0.05)
        textGm = bGm.final_text(jobGm)
        report("ملخص اللعبة فيه النتيجة والدرجة",
               "🏁 النتيجة" in textGm and "SS" in textGm, textGm[:90].replace("\n", " | "))
        report("ملخص اللعبة فيه الأصول والترتيب",
               "الأصول" in textGm and "الترتيب" in textGm)
        report("نسبة اللعبة من أيام الجولة",
               "30/30" in textGm)
    finally:
        bot_jobs.FACTORIES["game"] = real_game

    # ---------------------------------------------------------- 16) حقول الحساب من المنصة
    # الهدف: اللي المنصة رجّعته يظهر بالحرف في اللوج وأول سطر تقدّم وفي الملخص
    import contextlib
    import io as _io

    class _AccJob:
        def __init__(self, info):
            self.uid = 4321
            self.account_info = info
            self.solver = None
            self.progress = {"done": 0, "total": 0, "title": ""}
            self.state = "running"
            self.subject = {"label": "JavaScript — حسب حسابك"}
            self.resume_attempt = 0
            self.report = []
            self.summary_text = ""

        def elapsed(self):
            return 1.0

        def tail(self, n=0):
            return []

        def stats(self):
            return {"pct": 0, "done": 0, "total": 0}

        def set_progress(self, *a, **k):
            pass

        def subjects(self):
            return {}

    tg16 = FakeTg()
    b16 = bot.Bot(tg16)
    info_full = {"course_name": "JavaScript (Arabic)", "course_code": "javascript_ar",
                 "fields": {"course_code": "javascript_ar",
                            "course_name": "JavaScript (Arabic)",
                            "stage": "الصف الثاني الثانوي", "grade": 2},
                 "stage_fields": {"stage": "الصف الثاني الثانوي", "grade": 2},
                 "available_courses": [{"course_code": "javascript_ar",
                                        "content_id": "javascript_ar",
                                        "course_lang_code": "ar"}]}
    j16 = _AccJob(info_full)
    ptext = b16.progress_text(j16)
    report("أول سطر تقدّم بيقول المسار اللي المنصة رجّعته",
           "🎓 المسار اللي المنصة رجّعته: JavaScript (Arabic) (javascript_ar)" in ptext,
           ptext.splitlines()[1][:90] if len(ptext.splitlines()) > 1 else "")
    report("أول سطر تقدّم فيه حقل الصف زي ما رجّعته المنصة",
           "stage=الصف الثاني الثانوي" in ptext and "grade=2" in ptext)
    sum16 = bot_jobs._build_summary(j16)
    report("الملخص النهائي فيه المسار وكود المسار",
           "🎓 المسار اللي المنصة رجّعته: JavaScript (Arabic) (javascript_ar)" in sum16)
    report("الملخص النهائي فيه حقول الصف",
           "stage=الصف الثاني الثانوي" in sum16)
    j16b = _AccJob({"course_name": "JavaScript", "course_code": "javascript_ar",
                    "fields": {"course_code": "javascript_ar"}, "stage_fields": {},
                    "available_courses": []})
    ptext2 = b16.progress_text(j16b)
    report("لو المنصة مش بترجّع حقل صف، البوت بيقول كده صراحة",
           "المنصة مش بترجّع حقل صف" in ptext2)

    # اللوج: _capture_account بيطبع الحقول بالحرف وبيشيل الأسرار
    import qureo_solver as _qs
    sv = _qs.QureoSolver(turbo=True, courses=["JavaScript"], lang="ar")
    sv._id_token = lambda: {"available_courses": [
        {"course_code": "javascript_ar", "content_id": "javascript_ar",
         "course_lang_code": "ar"},
        {"course_code": "javascript_en", "content_id": "javascript_en",
         "course_lang_code": "en"}]}
    sv._course_code = "javascript_ar"
    sv._me_course_meta = lambda me: "JavaScript (Arabic)"
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        got = sv._capture_account({"course_code": "javascript_ar",
                                   "course_name": "JavaScript (Arabic)",
                                   "stage": "الصف الثاني الثانوي", "grade": 2,
                                   "access_token": "SECRET-XYZ"})
    log = buf.getvalue()
    report("اللوج بيطبع المسار وكود المسار", "javascript_ar" in log and "JavaScript (Arabic)" in log,
           log.splitlines()[0][:100] if log else "")
    report("اللوج بيطبع حقل الصف اللي رجّعته المنصة", "stage=الصف الثاني الثانوي" in log)
    report("اللوج بيطبع كل حقول الحساب", "grade=2" in log)
    report("اللوج بيسرد المسارات المتاحة في الحساب",
           "javascript_en" in log and "available_courses" not in log.split("من id_token")[0][-40:])
    report("التوكن/الأسرار مش بتتطبع في اللوج", "SECRET-XYZ" not in log)
    report("حقول الحساب محفوظة على المحلّل", got.get("course_code") == "javascript_ar"
           and got.get("stage_fields", {}).get("grade") == 2)

    # ---------------------------------------------------------- 17) اختيار المسار
    # القاعدة: مفيش تخمين. أكتر من مسار مطابق = المستخدم يختار، والاختيار بيتحفظ.
    import qureo_solver as _qs2

    sv2 = _qs2.QureoSolver(turbo=True, courses=["JavaScript"], lang="ar")
    two = [{"course_code": "javascript_1sec_ar", "content_id": "javascript_1sec_ar",
            "course_lang_code": "ar", "lang": "ar", "name": "JavaScript — أولى ثانوي"},
           {"course_code": "javascript_2sec_ar", "content_id": "javascript_2sec_ar",
            "course_lang_code": "ar", "lang": "ar", "name": "JavaScript — تانية ثانوي"}]
    sv2.available_courses = lambda: list(two)
    msg = ""
    try:
        sv2._pick_course("JavaScript")
        raised = False
    except _qs2.CourseChoiceNeeded as e:
        raised = True
        msg = str(e)
    report("أكتر من مسار مطابق = مفيش اختيار تلقائي", raised)
    report("رسالة الاختيار بتعرض المسارين بأسمائهم",
           "أولى ثانوي" in msg and "تانية ثانوي" in msg, msg.replace("\n", " | ")[:110])
    sv2.content_id = "javascript_2sec_ar"
    cid, why, _e2 = sv2._pick_course("JavaScript")
    report("لو المستخدم اختار مسار، بيتاخد اختياره",
           cid == "javascript_2sec_ar" and "اختيارك" in why, why)
    sv2.content_id = ""
    sv2.available_courses = lambda: [two[1]]
    cid1, why1, _e1 = sv2._pick_course("JavaScript")
    report("مسار واحد مطابق = بيتاخد لوحده",
           cid1 == "javascript_2sec_ar" and "الوحيد" in why1, why1)
    sv2.content_id = "مش_موجود"
    sv2.available_courses = lambda: list(two)
    try:
        sv2._pick_course("JavaScript")
        stale = "خمّن"
    except _qs2.CourseMismatch:
        stale = "رفض"
    except _qs2.CourseChoiceNeeded:
        stale = "سأل"
    report("اختيار قديم مش موجود في الحساب = بيرفض (مش بيخمّن)",
           stale == "رفض", stale)

    tg17 = FakeTg()
    b17 = bot.Bot(tg17)
    bot_store.add_user(9101)
    bot_store.set_user(9101, code="900900", password="pw", subject="js_secondary", lang="ar")
    real_probe = _qs2.probe_courses
    try:
        _qs2.probe_courses = lambda code, pw, lang=None, use_playwright=False: {
            "courses": [dict(two[0]), dict(two[1])],
            "profile": {"course_code": "javascript_1sec_ar",
                        "stage": "الصف الأول الثانوي", "grade": 1}, "error": ""}
        b17.handle({"callback_query": {"id": "c1", "from": {"id": 9101},
                                      "message": {"message_id": 500, "chat": {"id": 9101}},
                                      "data": "go:js_secondary"}})
        t0 = time.time()
        while time.time() - t0 < 10 and not any("مين فيهم" in t for t in tg17.all_texts()):
            time.sleep(0.05)
        asked = [t for t in tg17.all_texts() if "مين فيهم" in t]
        report("البوت بيسأل المستخدم يختار لما يبقى فيه مسارين", bool(asked),
               (asked[0].splitlines()[0][:90] if asked else " | ".join(tg17.all_texts())[:90]))
        kb17 = None
        for _, _, mk in tg17.sent:
            if mk and any("crs:0" in (r[0].get("callback_data") or "")
                          for r in mk.get("inline_keyboard", []) if r):
                kb17 = mk
        report("القايمة فيها زرار لكل مسار باسمه",
               bool(kb17) and len(kb17["inline_keyboard"]) >= 3
               and "أولى" in kb17["inline_keyboard"][0][0]["text"]
               and "تانية" in kb17["inline_keyboard"][1][0]["text"],
               (str(kb17)[:120] if kb17 else "مفيش قايمة"))
        b17.handle({"callback_query": {"id": "c2", "from": {"id": 9101},
                                      "message": {"message_id": 501, "chat": {"id": 9101}},
                                      "data": "crs:1"}})
        rec17 = bot_store.get_user(9101)
        report("اختيار المستخدم بيتحفظ للحساب",
               rec17.get("course_id") == "javascript_2sec_ar",
               "course_id=%s" % rec17.get("course_id"))
        report("بعد الاختيار بيطلب التأكيد للبدء",
               any("جاهز أبدأ" in t for t in tg17.all_texts()))

        tg17b = FakeTg()
        b17b = bot.Bot(tg17b)
        bot_store.add_user(9102)
        bot_store.set_user(9102, code="900901", password="pw", subject="js_secondary", lang="ar")
        _qs2.probe_courses = lambda code, pw, lang=None, use_playwright=False: {
            "courses": [dict(two[1])], "profile": {"grade": 2}, "error": ""}
        b17b.handle({"callback_query": {"id": "c3", "from": {"id": 9102},
                                       "message": {"message_id": 502, "chat": {"id": 9102}},
                                       "data": "go:js_secondary"}})
        t0 = time.time()
        while time.time() - t0 < 10 and not any("جاهز أبدأ" in t for t in tg17b.all_texts()):
            time.sleep(0.05)
        report("مسار واحد بس = مفيش سؤال وبيطلب التأكيد",
               any("جاهز أبدأ" in t for t in tg17b.all_texts())
               and not any("مين فيهم" in t for t in tg17b.all_texts()))
        report("المسار الوحيد بيتحفظ للحساب",
               bot_store.get_user(9102).get("course_id") == "javascript_2sec_ar")

        tg17c = FakeTg()
        b17c = bot.Bot(tg17c)
        bot_store.add_user(9103)
        bot_store.set_user(9103, code="900902", password="pw", subject="js_secondary", lang="ar")
        _qs2.probe_courses = lambda code, pw, lang=None, use_playwright=False: {
            "courses": [{"course_code": "python_ar", "content_id": "python_ar",
                         "course_lang_code": "ar", "name": "Python"}],
            "profile": {}, "error": ""}
        b17c.handle({"callback_query": {"id": "c4", "from": {"id": 9103},
                                       "message": {"message_id": 503, "chat": {"id": 9103}},
                                       "data": "go:js_secondary"}})
        t0 = time.time()
        while time.time() - t0 < 10 and not any("مش لاقي مسار JavaScript" in t
                                                for t in tg17c.all_texts()):
            time.sleep(0.05)
        report("مفيش مسار JavaScript = بيقول كده ومش بيبدأ",
               any("مش لاقي مسار JavaScript" in t for t in tg17c.all_texts())
               and b17c.mgr.get(9103) is None)
    finally:
        _qs2.probe_courses = real_probe

    # ---------------------------------------------------------- 18) الصف الغلط
    sv18 = _qs2.QureoSolver(turbo=True, courses=["JavaScript"], lang="ar")
    acc2 = [{"course_code": "javascript_2sec_ar", "content_id": "javascript_2sec_ar",
             "course_lang_code": "ar", "lang": "ar", "name": "JavaScript — تانية ثانوي"}]
    sv18.available_courses = lambda: list(acc2)
    sv18.content_id = "javascript_1sec_ar"
    sv18.chosen_label = "JavaScript — أولى ثانوي"
    refused18 = ""
    try:
        sv18._pick_course("JavaScript")
    except _qs2.CourseMismatch as e:
        refused18 = str(e)
    report("اختيار صف مش بتاع الكود = وقف", bool(refused18))
    report("رسالة الرفض بتسمّي اللي الكود بتاعه",
           "تانية ثانوي" in refused18, refused18.replace("\n", " | ")[:120])
    report("رسالة الرفض بتسمّي اللي هو اختاره", "أولى ثانوي" in refused18)
    report("رسالة الرفض بتقول إنه مش هيحل حاجة",
           "مش هبدأ حل" in refused18 or "مش هحل" in refused18)

    sv18.content_id = "javascript_2sec_ar"
    sv18.chosen_label = "JavaScript — تانية ثانوي"
    cid18, why18, ent18 = sv18._pick_course("JavaScript")
    report("الاختيار المطابق بيكمل عادي", cid18 == "javascript_2sec_ar",
           "%s — %s" % (cid18, why18))

    # التحقق بعد فتح المسار على المنصة: لو المنصة فتحت مسار تاني، وقف
    ONE18 = {"course_code": "javascript_1sec_ar", "content_id": "javascript_1sec_ar",
             "course_lang_code": "ar", "lang": "ar", "name": "JavaScript — أولى ثانوي"}
    TWO18 = {"course_code": "javascript_2sec_ar", "content_id": "javascript_2sec_ar",
             "course_lang_code": "ar", "lang": "ar", "name": "JavaScript — تانية ثانوي"}

    def _solver18(me_payload):
        sv = _qs2.QureoSolver(turbo=True, courses=["JavaScript"], lang="ar")
        sv.available_courses = lambda: [dict(ONE18), dict(TWO18)]
        sv.content_id = "javascript_1sec_ar"
        sv.chosen_label = "JavaScript — أولى ثانوي"
        sv._select_course = lambda cid: None
        sv.resolve_section_id = lambda: 1
        sv.api_get_json = lambda path, params=None: dict(me_payload)
        return sv

    bad = ""
    try:
        _solver18({"course_code": "javascript_2sec_ar",
                   "course_name": "JavaScript — تانية ثانوي"})._enter_course_fast("JavaScript")
    except _qs2.CourseMismatch as e:
        bad = str(e)
    report("المنصة فتحت مسار غير المختار = وقف", bool(bad))
    report("رسالة الرفض بتقول اللي المنصة فتحته واللي اتختار",
           "تانية ثانوي" in bad and "أولى ثانوي" in bad, bad.replace("\n", " | ")[:120])

    import contextlib as _cl
    import io as _io2
    buf2 = _io2.StringIO()
    ok18 = True
    try:
        with _cl.redirect_stdout(buf2):
            _solver18({"course_code": "javascript_1sec_ar",
                       "course_name": "JavaScript — أولى ثانوي"})._enter_course_fast("JavaScript")
    except Exception:
        ok18 = False
    report("المسار المطابق بيكمل بعد التحقق", ok18)
    log18 = buf2.getvalue()
    report("اللوج بيطبع المختار والمتاح مع بعض",
           "المختار:" in log18 and "المتاح في الحساب" in log18,
           log18.splitlines()[0][:110] if log18 else "")

    real_q = bot_jobs.FACTORIES["qureo"]

    def _wrong_grade(job):
        class S:
            def __init__(self):
                self.subject_stats = {}
                self.current_subject = ""
                self.chapter_report = []
                self.account_info = {}
                self.answers = {}
            def run(self, *a, **k):
                raise _qs2.CourseMismatch(
                    "JavaScript — أولى ثانوي",
                    [{"course_code": "javascript_2sec_ar",
                      "content_id": "javascript_2sec_ar",
                      "name": "JavaScript — تانية ثانوي"}])
        s = S()
        job.solver = s
        return s, lambda: s.run()
    bot_jobs.FACTORIES["qureo"] = _wrong_grade
    try:
        tg18 = FakeTg()
        b18 = bot.Bot(tg18)
        bot_store.add_user(9104)
        bot_store.set_user(9104, code="900903", password="pw", subject="js_secondary",
                           lang="ar", course_id="javascript_1sec_ar",
                           course_name="JavaScript — أولى ثانوي")
        job18, err18 = b18.mgr.submit(9104, "900903", "pw", "js_secondary", "ar")
        deadline = time.time() + 10
        while time.time() < deadline and job18 is not None and job18.running:
            time.sleep(0.05)
        fin18 = b18.final_text(job18) if job18 is not None else ""
        report("العملية بتفشل ورسالتها فيها الصفين",
               "تانية ثانوي" in fin18 and "أولى ثانوي" in fin18,
               fin18.splitlines()[-1][:110] if fin18 else "")
        report("مفيش أي فصل اتحل في حالة الصف الغلط",
               job18 is not None and not (job18.report or [])
               and (job18.progress or {}).get("done", 0) == 0)
        report("مفيش إعادة تلقائية على غلطة الصف",
               getattr(job18, "resume_info", None) is None,
               str(getattr(job18, "resume_info", None))[:80])
    finally:
        bot_jobs.FACTORIES["qureo"] = real_q

    # ---------------------------------------------------------- 19) العزل بين المستخدمين
    import datastore as _ds

    A_UID, B_UID = 9201, 9202
    A_CODE, A_PASS = "AAA111", "pw-A-secret"
    A_MARK = "MARK-%d" % A_UID
    real_iso = bot_jobs.FACTORIES["qureo"]

    def _iso_factory(job):
        class S:
            def __init__(self, j):
                self.job = j
                self.marker = "MARK-%s" % j.uid
                self.answer_file = bot_store.user_bank(j.uid, "qureo_answers.json")
                self.chapter_report = []
                self.subject_stats = {}
                self.current_subject = ""
                self.account_info = {}
            def run(self):
                data = _ds.read_json(self.answer_file, {})
                if not isinstance(data, dict):
                    data = {}
                data.setdefault(str(self.job.uid), []).append(self.marker)
                _ds.write_json(self.answer_file, data)
                self.chapter_report.append({"seq": 1, "name": self.marker,
                                            "status": "written", "detail": "1 إجابة"})
        s = S(job)
        job.solver = s
        return s, s.run

    bot_jobs.FACTORIES["qureo"] = _iso_factory
    try:
        tgA = FakeTg()
        bA = bot.Bot(tgA)
        bot_store.add_user(A_UID)
        bot_store.set_user(A_UID, code=A_CODE, password=A_PASS,
                           subject="js_secondary", lang="ar",
                           course_id="javascript_1sec_ar",
                           course_name="JavaScript — أولى ثانوي")
        tmpA = os.path.join(bot_store.user_dir(A_UID), "run-a.tmp")
        tmpB = os.path.join(bot_store.user_dir(B_UID), "run-b.tmp")
        for p_ in (tmpA, tmpB):
            with open(p_, "w", encoding="utf-8") as f:
                f.write("tmp")
        bankA = bot_store.user_bank(A_UID, "qureo_answers.json")
        bankB = bot_store.user_bank(B_UID, "qureo_answers.json")
        report("بنك كل مستخدم في مسار لوحده", bankA != bankB
               and ("/%d/" % A_UID) in bankA and ("/%d/" % B_UID) in bankB,
               "%s | %s" % (bankA[-40:], bankB[-40:]))

        jobA, errA = bA.mgr.submit(A_UID, A_CODE, A_PASS, "js_secondary", "ar")
        deadline = time.time() + 10
        while time.time() < deadline and jobA is not None and jobA.running:
            time.sleep(0.05)
        dataA = _ds.read_json(bankA, {})
        report("المستخدم الأول كتب في بنكه هو", A_MARK in json.dumps(dataA, ensure_ascii=False),
               str(list(dataA.keys())))
        report("بنك المستخدم التاني لسه فاضي",
               not os.path.exists(bankB) or _ds.read_json(bankB, {}) in ({}, None),
               str(_ds.read_json(bankB, {}) if os.path.exists(bankB) else "مفيش ملف"))
        report("ملف المستخدم الأول المؤقت اتمسح", not os.path.exists(tmpA))
        report("ملف المستخدم التاني المؤقت ما اتلمسش", os.path.exists(tmpB),
               "اتمسح — ده تسريب" if not os.path.exists(tmpB) else "سليم")

        tgB = FakeTg()
        bB = bot.Bot(tgB)
        bot_store.add_user(B_UID)
        bot_store.set_user(B_UID, code="BBB222", password="pw-B", subject="js_secondary", lang="ar")
        recB = bot_store.get_user(B_UID)
        report("اختيار المسار مش بيتسرّب لحساب تاني", not recB.get("course_id"),
               "course_id=%s" % recB.get("course_id"))
        jobB, errB = bB.mgr.submit(B_UID, "BBB222", "pw-B", "js_secondary", "ar")
        deadline = time.time() + 10
        while time.time() < deadline and jobB is not None and jobB.running:
            time.sleep(0.05)
        dataB = _ds.read_json(bankB, {})
        report("المستخدم التاني كتب في بنكه بس",
               A_MARK not in json.dumps(dataB, ensure_ascii=False)
               and "MARK-%d" % B_UID in json.dumps(dataB, ensure_ascii=False))
        textB = (bB.progress_text(jobB) + "\n" + bB.final_text(jobB) + "\n"
                 + "\n".join(jobB.tail(200)))
        report("رسائل المستخدم التاني مفيهاش كود أو باسورد أو إجابات الأول",
               A_CODE not in textB and A_PASS not in textB and A_MARK not in textB,
               textB[:100].replace("\n", " | "))
        report("حالة المستخدم التاني مفيهاش حاجة من الأول",
               A_CODE not in bB.status_text(B_UID) and A_MARK not in bB.status_text(B_UID))
        bB.handle({"message": {"message_id": 9, "chat": {"id": B_UID},
                               "from": {"id": B_UID}, "text": "/queue"}})
        report("أمر الطابور ممنوع على غير المالك",
               any("أمر غير معروف" in t for t in tgB.all_texts()))
        report("ملف المستخدم التاني المؤقت اتمسح في تشغيله هو بس",
               not os.path.exists(tmpB))

        tgC = FakeTg()
        bC = bot.Bot(tgC)
        uids = [9210, 9211]
        jobs = []
        for u in uids:
            bot_store.add_user(u)
            bot_store.set_user(u, code="C%d" % u, password="pw%d" % u,
                               subject="js_secondary", lang="ar")
            j, _e = bC.mgr.submit(u, "C%d" % u, "pw%d" % u, "js_secondary", "ar")
            jobs.append(j)
        deadline = time.time() + 15
        while time.time() < deadline and any(j is not None and j.running for j in jobs):
            time.sleep(0.05)
        ok_iso = True
        for u in uids:
            data = _ds.read_json(bot_store.user_bank(u, "qureo_answers.json"), {})
            other = [x for x in uids if x != u][0]
            if "MARK-%d" % other in json.dumps(data, ensure_ascii=False):
                ok_iso = False
        report("تشغيل اتنين مع بعض: مفيش بنك خد إجابة التاني", ok_iso)
    finally:
        bot_jobs.FACTORIES["qureo"] = real_iso

    # ---------------------------------------------------------- 20) لوحة تحكم المالك
    import bot_audit as _au
    os.environ["BOT_ADMIN_ID"] = str(OWNER)
    tgP = FakeTg()
    bP = bot.Bot(tgP)
    P = bP.panel
    report("اللوحة بتفتح للمالك", P.is_admin(OWNER))
    report("اللوحة مقفولة على أي حد تاني", not P.is_admin(STRANGER))

    U1, U2 = 9301, 9302
    bot_store.add_user(U1)
    bot_store.set_user(U1, code="P111", password="pw1", subject="js_secondary", lang="ar",
                       course_id="javascript_1sec_ar", course_name="JavaScript — أولى ثانوي")
    bot_store.add_user(U2)
    bot_store.set_user(U2, code="P222", password="pw2", subject="spx", lang="ar")
    # بنك لكل واحد عشان كارت المستخدم يعرض أرقام حقيقية
    import datastore as _ds2
    _ds2.write_json(bot_store.user_bank(U1, "qureo_answers.json"), {"1": ["a", "b"], "2": ["c"]})
    _ds2.write_json(bot_store.user_bank(U1, "spx_api_bank.json"), {"1": ["x"]})

    def _cb(data, uid=None):
        return {"id": "cb-%s" % data, "from": {"id": uid or OWNER},
                "message": {"message_id": 77, "chat": {"id": uid or OWNER}},
                "data": data}

    def _last():
        return tgP.sent[-1][1] if tgP.sent else ""

    # --- غير المالك: مفيش أي حاجة
    before_n = len(tgP.sent)
    audit_before = len(_au.entries(500))
    workers_before = bP.mgr.max_running
    settings_before = dict(bot_store.load_settings())
    bP.panel.handle(_cb("adm:home", uid=STRANGER))
    bP.panel.handle(_cb("adm:u:%d" % U1, uid=STRANGER))
    bP.panel.handle(_cb("adm:workers_set:6", uid=STRANGER))
    report("غير المالك مش بيشوف أي رسالة من اللوحة", len(tgP.sent) == before_n)
    report("غير المالك مش بيغيّر أي إعداد",
           bP.mgr.max_running == workers_before
           and dict(bot_store.load_settings()) == settings_before,
           "workers %s→%s" % (workers_before, bP.mgr.max_running))
    report("غير المالك مش بيسجّل حركة في السجل", len(_au.entries(500)) == audit_before)

    # --- قايمة المستخدمين وكارت المستخدم
    bP.panel.handle(_cb("adm:users"))
    users_txt = _last()
    all_u = P._all_uids()
    report("قايمة المستخدمين بتشوف كل المسجلين",
           U1 in all_u and U2 in all_u and ("%d" % len(all_u)) in users_txt,
           users_txt.splitlines()[0][:60])
    idx = all_u.index(U1)
    kb_page = P.kb_users(idx // 8)
    report("كل مستخدم له زرار في القايمة (مع تقسيم لصفحات)",
           any(("adm:u:%d" % U1) == row[0].get("callback_data")
               for row in kb_page["inline_keyboard"] if row),
           "صفحة %d من %d" % (idx // 8, (len(all_u) + 7) // 8))
    bP.panel.handle(_cb("adm:u:%d" % U1))
    card = _last()
    report("كارت المستخدم فيه المادة", "js_secondary" in card or "JavaScript" in card)
    report("كارت المستخدم فيه النسبة", "النسبة" in card)
    report("كارت المستخدم فيه مكانه في الطابور", "الطابور" in card)
    report("كارت المستخدم فيه المسار المختار", "أولى ثانوي" in card)
    report("كارت المستخدم فيه أرقام بنوكه", "Qureo: 3" in card, card[-90:].replace("\n", " | "))
    report("كارت المستخدم فيه سجل عملياته", "آخر عملية" in card)

    # --- العمال والمحاولات والإيقاف
    bP.panel.handle(_cb("adm:workers_set:4"))
    report("عدد التشغيل اتغيّر من اللوحة", bP.mgr.max_running == 4)
    bP.panel.handle(_cb("adm:set_attempts:chapter_attempts:7"))
    report("عدد المحاولات اتغيّر من اللوحة",
           bot_store.load_settings().get("chapter_attempts") == 7)
    paused_before = bot_store.load_settings().get("paused")
    bP.panel.handle(_cb("adm:pause"))
    report("الإيقاف/التشغيل شغال من اللوحة",
           bot_store.load_settings().get("paused") != paused_before
           and bP.mgr.paused == bot_store.load_settings().get("paused"))
    bP.panel.handle(_cb("adm:pause"))     # رجّعه زي ما كان
    report("البوت رجع شغال بعد الإيقاف",
           bot_store.load_settings().get("paused") == paused_before)

    # --- وقف/تشغيل عملية مستخدم (بمحلّل بطيء)
    real_q2 = bot_jobs.FACTORIES["qureo"]

    def _slow(job):
        class S:
            def __init__(self, j):
                self.job = j
                self.answer_file = bot_store.user_bank(j.uid, "qureo_answers.json")
                self.chapter_report = []
                self.subject_stats = {}
                self.current_subject = ""
                self.account_info = {}
            def run(self):
                for i in range(1, 4):
                    if self.job.stop_event.wait(0.5):
                        return
                    self.chapter_report.append({"seq": i, "name": "فصل %d" % i,
                                                "status": "written", "detail": "1"})
        s = S(job)
        job.solver = s
        return s, s.run

    bot_jobs.FACTORIES["qureo"] = _slow
    try:
        j1, e1 = bP.mgr.submit(U1, "P111", "pw1", "js_secondary", "ar")
        time.sleep(0.2)
        report("العملية بدأت فعلاً قبل الوقف", j1 is not None and j1.running)
        bP.panel.handle(_cb("adm:ustop:%d" % U1))
        report("وقف شغل مستخدم من اللوحة اشتغل", j1.stop_event.is_set())
        deadline = time.time() + 5
        while time.time() < deadline and j1.running:
            time.sleep(0.05)
        bP.panel.handle(_cb("adm:uresume:%d" % U1))
        j2 = bP.mgr.get(U1)
        report("تشغيل مستخدم من اللوحة بدأ عملية جديدة",
               j2 is not None and j2 is not j1 and j2.running)
        bP.mgr.stop(U1)
        deadline = time.time() + 5
        while time.time() < deadline and j2.running:
            time.sleep(0.05)
    finally:
        bot_jobs.FACTORIES["qureo"] = real_q2

    # --- حظر وفك حظر
    bP.panel.handle(_cb("adm:uban:%d" % U2))
    report("الحظر من كارت المستخدم شغال",
           U2 not in [int(u) for u in (bot_store.load_allow().get("ids") or [])])
    tgB2 = FakeTg()
    bB2 = bot.Bot(tgB2)
    bB2.handle({"message": {"message_id": 5, "chat": {"id": U2},
                            "from": {"id": U2}, "text": "P222 pw2"}})
    report("المحظور ما بيقدرش يستخدم البوت",
           any("مش مسموح" in t for t in tgB2.all_texts()))
    bP.panel.handle(_cb("adm:uunban:%d" % U2))
    report("فك الحظر شغال",
           U2 in [int(u) for u in (bot_store.load_allow().get("ids") or [])])

    # --- مسح بيانات مستخدم: تأكيد تاني قبل المسح
    bank_u1 = bot_store.user_bank(U1, "qureo_answers.json")
    spx_u1 = bot_store.user_bank(U1, "spx_api_bank.json")
    bP.panel.handle(_cb("adm:uwipe:%d" % U1))
    report("المسح بيطلب تأكيد تاني ومش بيمسح على طول",
           "أكد" in _last() and os.path.exists(bank_u1))
    bP.panel.handle(_cb("adm:uwipe_yes:%d" % U1))
    report("بعد التأكيد: بنك Qureo اتمسح", not os.path.exists(bank_u1))
    report("بعد التأكيد: بنك الثقافة المالية اتمسح", not os.path.exists(spx_u1))
    report("بعد التأكيد: اختيار المسار اتصفّر",
           not bot_store.get_user(U1).get("course_id"))
    report("الكود والباسورد فضلوا (عشان /resume)",
           bot_store.get_user(U1).get("code") == "P111")

    # --- سجل عمليات المستخدم
    bP.panel.handle(_cb("adm:uhist:%d" % U1))
    hist = _last()
    report("سجل عمليات المستخدم فيه عملياته",
           "سجل عمليات" in hist and "JavaScript" in hist and "فصول" in hist,
           hist.splitlines()[-1][:70] if hist else "")

    # --- إحصائيات اليوم وسجل الإدارة
    bP.panel.handle(_cb("adm:stats"))
    report("إحصائيات اليوم بتظهر", "إحصائيات اليوم" in _last())
    bP.panel.handle(_cb("adm:audit"))
    audit_txt = _last()
    report("سجل الإدارة فيه الحركات اللي اتعملت", "سجل الإدارة" in audit_txt
           and "عدد التشغيل المتزامن" in audit_txt)
    report("كل حركة في السجل مكتوب فيها الفاعل",
           str(OWNER) in audit_txt and "بواسطة" in audit_txt)
    report("السجل بيقول الحالة قبل وبعد", "→" in audit_txt)
    acts = [e.get("action") for e in _au.entries(50)]
    for need in ("workers", "attempts", "pause", "stop", "resume", "ban", "unban", "wipe"):
        if need not in acts:
            report("السجل فيه حركة %s" % need, False, str(acts[:12]))
    report("كل حركة من اللوحة اتسجلت في السجل",
           all(n in acts for n in ("workers", "attempts", "pause", "stop", "resume",
                                   "ban", "unban", "wipe")), str(acts[:12]))

    passed = sum(1 for _, ok in RESULTS if ok)
    print("\n" + "=" * 58)
    print("  النتيجة: %d/%d ناجح" % (passed, len(RESULTS)))
    print("=" * 58)
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
