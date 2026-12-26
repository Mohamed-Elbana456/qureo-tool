# -*- coding: utf-8 -*-
"""بوت تليجرام لأداة الحل — long polling (مش محتاج رابط عام).

    python bot.py                # تشغيل
    python bot.py --selfcheck    # فحص سريع بدون توكن ولا إنترنت

التوكن بيتقرا من ~/.qureo_solver_data/bot_token.txt (0600) أو من متغير البيئة
TELEGRAM_BOT_TOKEN — مفيش توكن في الكود ولا في أي لوج.
"""
import html
import json
import os
import re
import signal
import sys
import threading
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import bot_jobs
import bot_notify
import bot_panel
import bot_store
import bot_tg

POLL_TIMEOUT = 25
NOTIFY_EVERY = 30          # تحديث الإشعار الدائم
EDIT_EVERY = 2.5          # ثواني بين تعديل رسالة التقدّم
MAX_LOG_LINES = 8


def log(msg):
    try:
        sys.__stdout__.write("[bot] %s\n" % msg)
        sys.__stdout__.flush()
    except Exception:
        pass


def esc(text):
    return html.escape(str(text or ""), quote=False)


def hhmmss(seconds):
    seconds = max(0, int(seconds))
    return "%02d:%02d" % (seconds // 60, seconds % 60)


# أسماء الأوامر (من غير "/") — عشان الأمر يتعرف لو التيليجرام شال السلاش
# أو الكيبورد العربي كتبه بشكل تاني.
COMMAND_WORDS = {
    "start", "help", "id", "status", "stop", "resume", "admin", "queue",
    "users", "allow", "deny", "wipe", "menu", "بدايه", "بداية", "مساعدة",
    "حالة", "حاله", "وقف", "لوحة", "لوحه", "الطابور", "الاوامر", "الأوامر",
}

# علامات اتجاه/مخفية بتلزق في أول النص من كيبوردات RTL — بتتشال قبل أي تحليل
_INVISIBLE = "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"


def clean_text(text):
    """نص الرسالة من غير علامات مخفية/اتجاه ومن غير مسافات زيادة."""
    out = str(text or "")
    for ch in _INVISIBLE:
        out = out.replace(ch, "")
    return out.strip()


def looks_like_command(text):
    """أمر؟ (بيبدأ بـ "/" أو كلمة أمر لوحدها زي admin)."""
    t = clean_text(text)
    if not t:
        return False
    if t.startswith("/"):
        return True
    parts = t.split()
    if len(parts) != 1:
        return False
    return parts[0].lstrip("/").lower() in COMMAND_WORDS


# ------------------------------------------------------------------ نصوص
WELCOME = (
    "أهلاً 👋\n"
    "أنا بوت أداة الحل. هبعتلك كود وكلمة مرور حسابك على Qureo، وأنا أختار "
    "المادة وأحل.\n\n"
    "1️⃣ ابعت الكود وكلمة المرور في رسالة واحدة:\n"
    "<code>الكود كلمة_المرور</code>\n"
    "(الرسالة بتتمسح أوتوماتيك بعد ما أقراها)\n"
    "2️⃣ اختار المادة\n"
    "3️⃣ اضغط ابدأ\n\n"
    "أوامر: /status /stop /resume /help"
)

HELP = (
    "الأوامر:\n"
    "/start — البداية وإدخال الكود\n"
    "/status — حالتك في الطابور وتقدّم الحل\n"
    "/stop — وقف عمليتك\n"
    "/resume — إعادة تشغيل آخر مادة بنفس البيانات المحفوظة\n"
    "/course — يقرأ مسارات حسابك من المنصة تاني (لو عايز تغيّر المسار)\n"
    "/help — المساعدة\n\n"
    "للمالك: /admin — لوحة التحكم الكاملة.\n\n"
    "للمالك بس:\n"
    "/queue — الطابور كله (شغال و مستني)\n"
    "/allow &lt;id&gt; — السماح لحد\n"
    "/deny &lt;id&gt; — منع حد\n"
    "/users — قائمة المسموح لهم\n"
    "/wipe &lt;id&gt; — مسح بيانات مستخدم"
)


def kb_subjects():
    """نفس الخيارات الخمسة بنصوص شاشة الأداة."""
    rows = []
    for key, sub in bot_jobs.SUBJECTS.items():
        text = "%s — %s" % (sub["label"], sub["desc"])
        if len(text) > 60:
            text = text[:57] + "..."
        rows.append([{"text": text, "callback_data": "subj:" + key}])
    return {"inline_keyboard": rows}


def kb_lang(subject_key):
    return {"inline_keyboard": [
        [{"text": "🇪🇬 عربي", "callback_data": "lang:%s:ar" % subject_key},
         {"text": "🌍 لغات", "callback_data": "lang:%s:en" % subject_key}],
        [{"text": "🔙 رجوع", "callback_data": "menu"}],
    ]}


def kb_confirm(subject_key):
    return {"inline_keyboard": [
        [{"text": "🚀 ابدأ", "callback_data": "go:" + subject_key}],
        [{"text": "🔙 اختيار مادة تانية", "callback_data": "menu"}],
    ]}


def subject_line(subject_key, lang=None):
    sub = bot_jobs.SUBJECTS.get(subject_key) or {}
    line = "<b>%s</b>" % esc(sub.get("label", ""))
    if sub.get("desc"):
        line += "\n" + esc(sub["desc"])
    if sub.get("needs_lang"):
        line += "\nاللغة: <b>%s</b>" % esc(bot_jobs.LANG_LABELS.get(lang or "ar", "عربي"))
    return line


def kb_running():
    return {"inline_keyboard": [
        [{"text": "⏹ وقف", "callback_data": "stop"}],
        [{"text": "📊 حالة", "callback_data": "status"}],
    ]}


def kb_finished():
    return {"inline_keyboard": [
        [{"text": "🔁 إعادة", "callback_data": "resume"}],
        [{"text": "📊 حالة", "callback_data": "status"}],
    ]}


# ------------------------------------------------------------------ البوت
class Bot:
    def __init__(self, tg, manager=None):
        self.tg = tg
        self.mgr = manager or bot_jobs.Manager(on_event=self._on_event)
        self._stop = threading.Event()
        self._last_edit = {}
        self._edit_lock = threading.Lock()
        self.panel = bot_panel.Panel(self)
        self._failed_seen = {}       # (uid, subject, seq) -> True (منع تكرار إشعار الفشل)
        self._problem_counts = {}    # (uid, subject, seq) -> كام خطأ في الفصل ده
        self._unresolved_seen = set()  # فصول/مسارات اتبلّغ عنها خلاص
        self._last_backup_check = 0.0  # آخر مرة شفنا محتاجين نسخة احتياطية
        self._last_notify = 0.0
        self._course_choices = {}    # uid -> قايمة المسارات المعروضة للاختيار
        bot_jobs.ON_PROBLEM = self._on_problem

    # -------------------------------------------------------------- تشغيل
    def apply_settings(self):
        """عدد التشغيل المتزامن والإيقاف المؤقت بيتقروا من الملف عند البدء."""
        try:
            st = bot_store.load_settings()
            self.mgr.max_running = int(st.get("max_running") or 3)
            self.mgr.paused = bool(st.get("paused"))
            if self.mgr.paused:
                log("البوت متوقف مؤقتًا حسب إعدادات لوحة التحكم.")
            log("عدد التشغيل المتزامن: %d" % self.mgr.max_running)
        except Exception:
            pass

    def run(self):
        offset = None
        self.apply_settings()
        bot_notify.acquire_wakelock(log=log)
        bot_notify.update("البوت بدأ — مفيش شغل دلوقتي", log=log, min_interval=0)
        threading.Thread(target=self._ticker, daemon=True).start()
        try:
            self._resume_interrupted()
        except Exception:
            log("الاستكمال التلقائي فشل:\n" + traceback.format_exc())
        log("بدأ الاستقبال (long polling)")
        while not self._stop.is_set():
            try:
                updates = self.tg.get_updates(offset=offset, timeout=POLL_TIMEOUT)
            except bot_tg.TelegramError as e:
                log("خطأ في الاستقبال: %s — إعادة المحاولة بعد 3 ثوانٍ" % e)
                time.sleep(3)
                continue
            except Exception as e:
                log("خطأ غير متوقع في الاستقبال: %s" % e)
                time.sleep(3)
                continue
            for up in updates:
                offset = max(offset or 0, int(up.get("update_id", 0)) + 1)
                try:
                    self.handle(up)
                except Exception:
                    log("خطأ في معالجة تحديث:\n" + traceback.format_exc())

    def stop(self):
        self._stop.set()
        self.mgr.stop_all()
        bot_notify.clear()
        bot_notify.release_wakelock()

    # -------------------------------------------------------------- أحداث الشغل
    def _on_event(self, kind, job):
        try:
            if kind == "started":
                bot_store.set_user(job.uid, status="running")
            elif kind == "auto_resume":
                self._notify_owner_auto_resume(job)
            elif kind == "auto_resume_gave_up":
                self._notify_owner_resume_gave_up(job)
            elif kind == "auto_resume_blocked":
                self._notify_owner_resume_blocked(job)
            elif kind == "finished":
                self._send_final(job)
                self._notify_owner_finished(job)
                try:
                    self.panel.record(job)
                except Exception:
                    pass
        except Exception:
            log("خطأ في حدث %s:\n%s" % (kind, traceback.format_exc()))

    # -------------------------------------------------------------- إشعارات المالك
    def _is_admin(self, uid):
        """صلاحية الأوامر الإدارية: الأدمن المحدد، أو المالك لو مفيش أدمن."""
        if self.panel.enabled():
            return self.panel.is_admin(uid)
        return bot_store.is_owner(uid)

    def _owner_id(self):
        return int(bot_store.load_allow().get("owner") or 0)

    def _notify_owner(self, text):
        """رسالة للمالك — لو المالك هو نفسه صاحب الشغل مش بنكررها عليه."""
        owner = self._owner_id()
        if not owner:
            return False
        try:
            self.tg.send_message(owner, text, parse_mode="HTML")
            return True
        except bot_tg.TelegramError as e:
            log("إشعار المالك فشل: %s" % e)
            return False

    def _notify_owner_finished(self, job):
        if job.uid == self._owner_id():
            return False          # هو شايف الرسالة في الشات بتاعه
        st = job.stats()
        state_txt = {"done": "خلص ✅", "stopped": "اتوقف ⏹", "failed": "فشل ❌"}.get(
            job.state, job.state)
        lines = ["<b>%s — %s</b>" % (esc(state_txt), esc(job.subject["label"])),
                 "صاحب الحساب: <code>%s</code>" % esc(job.uid)]
        for sub in job.subjects():
            lines.append("📊 مادة %s: %d%% (فصول %d/%d)"
                         % (esc(sub["name"]), sub["pct"], sub["done"], sub["total"]))
            if sub.get("available"):
                lines.append("✍️ اتكتب في التشغيل: %d · البنك فيه %d من %d متاح"
                             % (sub["written"], sub.get("bank", sub["written"]),
                                sub["available"]))
        failed = self._failed_items(job)
        if failed:
            lines.append("⚠️ فصول فشلت: %d — %s" % (
                len(failed),
                "، ".join("فصل %s" % esc(f.get("seq")) for f in failed[:6])))
        lines.append("⏱ %s" % hhmmss(job.elapsed()))
        return self._notify_owner("\n".join(lines))

    # -------------------------------------------------------------- المشاكل
    def _on_problem(self, job, entry):
        """كل مشكلة من المحلّل: 3 أخطاء في نفس الفصل → تنبيه فوري للمالك.

        والفصل اللي فضل فاشل بعد جولات الإعادة الأوتوماتيك → تنبيه بالسبب الحرفي.
        """
        try:
            kind = entry.get("kind") or ""
            subj = entry.get("subject") or job.subject["label"]
            seq = entry.get("chapter_seq")
            reason = (entry.get("reason") or "").strip()
            if kind == "platform_drift":
                key = ("drift", entry.get("route"))
                if key in self._unresolved_seen:
                    return False
                self._unresolved_seen.add(key)
                lines = ["⚠️ <b>المسار اتغير</b>",
                         "الحساب: <code>%s</code>" % esc(job.uid),
                         "المسار: <code>%s</code>" % esc(entry.get("route") or "-")]
                if entry.get("status"):
                    lines.append("الرد: HTTP %s" % esc(entry.get("status")))
                if reason:
                    lines.append("التفاصيل: <code>%s</code>" % esc(reason[:200]))
                lines.append("الشغل وقف/كمّل باحتياط — شوف لو المنصة عدّلت حاجة.")
                return self._notify_owner("\n".join(lines))

            if kind == "chapter_unresolved":
                key = (job.uid, subj, seq)
                if key in self._unresolved_seen:
                    return False
                self._unresolved_seen.add(key)
                try:
                    import qureo_solver
                    rounds = int(qureo_solver.AUTO_RETRY_ROUNDS)
                except Exception:
                    rounds = 3
                lines = ["❗ <b>فصل لسه فاشل بعد %d جولة إعادة أوتوماتيك</b>" % rounds,
                         "الحساب: <code>%s</code>" % esc(job.uid),
                         "المادة: %s" % esc(subj),
                         "الفصل: %s %s" % (esc(seq),
                                          esc((entry.get("chapter_name") or "")[:50]))]
                if reason:
                    lines.append("السبب: <code>%s</code>" % esc(reason[:200]))
                if entry.get("attempts"):
                    lines.append("محاولات آخر جولة: %s" % esc(entry.get("attempts")))
                lines.append("باقي الفصول اتحلت، والفصل ده مش محسوب في النسبة.")
                return self._notify_owner("\n".join(lines))

            key = (job.uid, subj, seq)
            n = int(self._problem_counts.get(key, 0)) + 1
            self._problem_counts[key] = n
            if n != 3:
                return False
            lines = ["⚠️ <b>3 أخطاء في نفس الفصل</b>",
                     "الحساب: <code>%s</code>" % esc(job.uid),
                     "المادة: %s" % esc(subj),
                     "الفصل: %s %s" % (esc(seq),
                                      esc((entry.get("chapter_name") or "")[:50]))]
            if reason:
                lines.append("آخر سبب من المنصة: <code>%s</code>" % esc(reason[:200]))
            lines.append("الشغل مكمّل — جرّب تلقائي هيكرر الفصل في آخر التشغيل، "
                         "والتفاصيل في لوحة التحكم ⚠️ المشاكل.")
            return self._notify_owner("\n".join(lines))
        except Exception:
            return False

    def _failed_items(self, job):
        """كل الفصول اللي فشلت في العملية (من غير تكرار)."""
        out = []
        seen = set()
        report = getattr(job.solver, "chapter_report", None) if job.solver else None
        for item in list(report or job.report or []):
            if item.get("status") != "failed":
                continue
            key = (item.get("seq"), item.get("id"))
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
        return out

    def _notify_owner_failure(self, job, sub_name, item):
        """تنبيه فشل واحد لكل عملية: أول فشل يبعت رسالة، والباقي يتحدّث فيها.

        مفيش رسالة لكل فصل — عشان الشات ما يتغرقش برسائل.
        """
        key = (job.uid, sub_name, item.get("seq"))
        if key in self._failed_seen:
            return False
        self._failed_seen[key] = True
        if job.uid == self._owner_id():
            return False
        items = self._failed_items(job) or [item]
        lines = ["⚠️ <b>فشل %d فصل</b>" % len(items),
                 "الحساب: <code>%s</code>" % esc(job.uid),
                 "المادة: %s" % esc(sub_name)]
        for it in items[:8]:
            lines.append("• فصل %s: %s — %s" % (
                esc(it.get("seq")), esc((it.get("name") or "")[:50]),
                esc(it.get("detail") or "غير معروف")))
        text = "\n".join(lines)
        mid = getattr(job, "failure_msg_id", None)
        if mid:
            # نفس الرسالة بتتحدّث بدل ما نبعت واحدة جديدة
            try:
                self.tg.edit_message(self._owner_id(), mid, text, parse_mode="HTML")
                return True
            except bot_tg.TelegramError:
                pass
        owner = self._owner_id()
        if not owner:
            return False
        try:
            sent = self.tg.send_message(owner, text, parse_mode="HTML")
            if isinstance(sent, dict):
                job.failure_msg_id = sent.get("message_id")
            return True
        except bot_tg.TelegramError as e:
            log("إشعار الفشل فشل: %s" % e)
            return False

    def _scan_failures(self, job):
        """أي فصل فشل جديد أثناء الشغل → إشعار للمالك مرة واحدة."""
        report = None
        if job.solver is not None:
            report = getattr(job.solver, "chapter_report", None)
        if not report and job.report:
            report = job.report
        if not report:
            return
        sub_name = job.subject["label"]
        try:
            subs = job.subjects()
            if subs:
                sub_name = subs[0]["name"]
        except Exception:
            pass
        for item in list(report):
            if item.get("status") == "failed":
                self._notify_owner_failure(job, sub_name, item)

    # -------------------------------------------------------------- الإعادة التلقائية
    def _notify_owner_auto_resume(self, job):
        """بلاغ واحد للمالك: الشغل رجع لوحده، وليه."""
        info = getattr(job, "resume_info", None) or {}
        lines = ["🔄 <b>رجّعت الشغل لوحده</b>",
                 "الحساب: <code>%s</code>" % esc(job.uid),
                 "المادة: %s" % esc(job.subject["label"]),
                 "المحاولة: %s من %s" % (esc(info.get("attempt")),
                                        esc(info.get("max")))]
        reason = (info.get("reason") or "").strip()
        if reason:
            lines.append("السبب: <code>%s</code>" % esc(reason[:200]))
        if info.get("pending"):
            lines.append("فصول لسه ناقصة: %s" % esc(info.get("pending")))
        lines.append("هيبدأ لوحده بعد %d ثانية — مش محتاج تعمل حاجة."
                     % int(info.get("delay") or 0))
        return self._notify_owner("\n".join(lines))

    def _notify_owner_resume_gave_up(self, job):
        info = getattr(job, "resume_info", None) or {}
        lines = ["❗ <b>الشغل وقف ومقدرتش أكمّله لوحدي</b>",
                 "الحساب: <code>%s</code>" % esc(job.uid),
                 "المادة: %s" % esc(job.subject["label"]),
                 "جرّبت %s مرات إعادة تلقائية." % esc(info.get("attempt")
                                                     or bot_jobs.AUTO_RESUME_MAX)]
        reason = (info.get("reason") or "").strip()
        if reason:
            lines.append("السبب: <code>%s</code>" % esc(reason[:200]))
        if info.get("pending"):
            lines.append("فصول لسه ناقصة: %s" % esc(info.get("pending")))
        lines.append("محتاج تدخّل: /resume لتشغيله تاني، أو ابعت البيانات من جديد، "
                     "أو بص على ⚠️ المشاكل في اللوحة.")
        return self._notify_owner("\n".join(lines))

    def _notify_owner_resume_blocked(self, job):
        return self._notify_owner(
            "⚠️ <b>مقدرتش أرجّع الشغل لوحده</b>\n"
            "الحساب: <code>%s</code> · المادة: %s\n"
            "السبب: البوت متوقف مؤقتًا أو فيه عملية تانية شغالة.\n"
            "جرّب /resume بعد شوية." % (esc(job.uid), esc(job.subject["label"])))

    # -------------------------------------------------------------- الاستكمال
    def _resume_interrupted(self):
        """بعد إعادة تشغيل الموبايل/البوت: يكمّل الشغل اللي كان شغال.

        البنك محفوظ على القرص، والفصول اللي خلصت على المنصة بتتخطّى أو
        بتتستخرج إجاباتها — يعني مفيش شغل بيتعاد من الأول.
        """
        resumed = []
        now = time.time()
        max_age = float(os.environ.get("BOT_RESUME_MAX_HOURS") or 6) * 3600
        for uid, rec in bot_store.all_users().items():
            if rec.get("status") not in ("running", "queued"):
                continue
            # مفيش استكمال لعملية قديمة قوي (مثلاً البوت كان مقفول أسبوع)
            if now - float(rec.get("updated") or 0) > max_age:
                bot_store.set_user(int(uid), status=None)
                log("تخطّي استكمال عملية قديمة للحساب %s" % uid)
                continue
            if not rec.get("code") or not rec.get("password"):
                bot_store.set_user(int(uid), status=None)
                continue
            job, err = self.mgr.submit(int(uid), rec["code"], rec["password"],
                                       rec.get("subject") or "qureo")
            if job is None:
                continue
            resumed.append(int(uid))
            try:
                sent = self.tg.send_message(
                    int(uid),
                    "🔄 استكملت شغلك اللي كان متوقف بعد إعادة التشغيل — "
                    "الفصول اللي خلصت مش هتتعاد.",
                    parse_mode="HTML", reply_markup=kb_running())
                if isinstance(sent, dict):
                    job.message_id = sent.get("message_id")
            except bot_tg.TelegramError:
                pass
        if resumed:
            log("استكمال تلقائي لـ %d عملية: %s" % (len(resumed), resumed))
        return resumed

    # -------------------------------------------------------------- التوجيه
    def handle(self, up):
        if "message" in up:
            return self.on_message(up["message"])
        if "callback_query" in up:
            return self.on_callback(up["callback_query"])
        return None

    def _guard(self, uid, chat_id):
        """القائمة المسموحة: أول واحد بيبقى المالك، والباقي لازم يتضاف."""
        if bot_store.is_allowed(uid):
            if bot_store.claim_owner(uid):
                self.tg.send_message(
                    chat_id,
                    "👑 إنت بقت مالك البوت (أول واحد استخدمه).\n"
                    "أي حد تاني لازم تضيفه بـ /allow &lt;id&gt;.",
                    parse_mode="HTML")
            return True
        self.tg.send_message(
            chat_id,
            "⛔ مش مسموح لك تستخدم البوت.\n"
            "ابعت الـ id بتاعك للمالك يوافق عليه:\n<code>%s</code>" % esc(uid),
            parse_mode="HTML")
        owner = bot_store.load_allow().get("owner")
        if owner:
            try:
                self.tg.send_message(
                    owner,
                    "⚠️ حد حاول يستخدم البوت:\nالـ id: <code>%s</code>\n"
                    "للموافقة: <code>/allow %s</code>" % (esc(uid), esc(uid)),
                    parse_mode="HTML")
            except Exception:
                pass
        return False

    def on_message(self, msg):
        chat_id = (msg.get("chat") or {}).get("id")
        uid = (msg.get("from") or {}).get("id")
        text = clean_text(msg.get("text"))
        if chat_id is None or uid is None:
            return
        if not self._guard(uid, chat_id):
            return
        # أي أمر بيشتغل من أي حالة، وبيصفّر انتظار الكود/الباسورد
        if looks_like_command(text):
            rec = bot_store.get_user(uid)
            waiting_pass = rec.get("pending") == "wait_pass"
            # وإحنا مستنيين الباسورد، الكلمة الواحدة من غير "/" هي الباسورد
            if text.startswith("/") or not waiting_pass:
                self.clear_pending(uid)
                if not text.startswith("/"):
                    text = "/" + text.lstrip("/")
                return self.on_command(uid, chat_id, text, msg)
        if not text:
            self.set_pending(uid, "wait_code")
            return self.tg.send_message(chat_id, "ابعت الكود وكلمة المرور كنص.")
        return self.on_credentials(uid, chat_id, text, msg)

    # -------------------------------------------------------------- حالة الانتظار
    def set_pending(self, uid, state, code=None):
        """تسجيل إن البوت مستني حاجة من المستخدم (wait_code / wait_pass)."""
        bot_store.set_user(uid, pending=state or None,
                           pending_code=code if code else None)

    def clear_pending(self, uid):
        """مسح حالة الانتظار — أي أمر أو أي بيانات صحيحة بتنهيها."""
        rec = bot_store.get_user(uid)
        if rec.get("pending") or rec.get("pending_code"):
            bot_store.set_user(uid, pending=None, pending_code=None)
        return None

    def on_command(self, uid, chat_id, text, msg=None):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        arg = arg.strip()

        if cmd in ("/start", "/help"):
            if cmd == "/start":
                self.set_pending(uid, "wait_code")
            return self.tg.send_message(chat_id, WELCOME if cmd == "/start" else HELP,
                                        parse_mode="HTML")
        if cmd == "/id":
            return self.tg.send_message(chat_id, "الـ id بتاعك: <code>%s</code>" % esc(uid),
                                        parse_mode="HTML")
        if cmd == "/status":
            return self.tg.send_message(chat_id, self.status_text(uid), parse_mode="HTML")
        if cmd == "/stop":
            ok = self.mgr.stop(uid)
            return self.tg.send_message(
                chat_id, "⏹ طلبت الوقف — هحفظ اللي اكتمل." if ok else "مفيش عملية شغالة عندك.")
        if cmd == "/resume":
            return self.resume(uid, chat_id)
        if cmd == "/course":
            rec = bot_store.get_user(uid)
            if not rec.get("code") or not rec.get("password"):
                return self.tg.send_message(chat_id, "ابعت الكود وكلمة المرور الأول.")
            bot_store.set_user(uid, course_id="", course_name="")
            return self._probe_and_choose(uid, chat_id, "js_secondary", rec.get("code"),
                                          rec.get("password"), rec.get("lang") or "ar")
        if cmd == "/admin":
            # اللوحة بتظهر للأدمن بس — أي حد تاني بياخد نفس رد الأمر المجهول
            if self.panel.is_admin(uid):
                return self.panel.open(chat_id)
            return self.tg.send_message(chat_id, "أمر غير معروف. /help")
        if cmd == "/queue":
            if not self._is_admin(uid):
                return self.tg.send_message(chat_id, "أمر غير معروف. /help")
            return self.tg.send_message(chat_id, self.queue_text(), parse_mode="HTML")
        if cmd == "/users":
            if not self._is_admin(uid):
                return self.tg.send_message(chat_id, "أمر غير معروف. /help")
            allow = bot_store.load_allow()
            lines = ["👥 المسموح لهم (المالك: %s):" % allow.get("owner")]
            for i in allow["ids"]:
                lines.append("• <code>%s</code>" % esc(i))
            return self.tg.send_message(chat_id, "\n".join(lines), parse_mode="HTML")
        if cmd in ("/allow", "/deny", "/wipe"):
            if not self._is_admin(uid):
                return self.tg.send_message(chat_id, "أمر غير معروف. /help")
            target = re.sub(r"\D", "", arg or "")
            if not target:
                return self.tg.send_message(chat_id, "اكتب الـ id بعد الأمر، مثال: /allow 123456789")
            if cmd == "/allow":
                added = bot_store.add_user(int(target))
                return self.tg.send_message(
                    chat_id, "✅ اتضاف <code>%s</code>." % esc(target) if added
                    else "الـ id ده موجود بالفعل.")
            if cmd == "/deny":
                removed = bot_store.remove_user(int(target))
                return self.tg.send_message(
                    chat_id, "🚫 اتمنع <code>%s</code>." % esc(target) if removed
                    else "الـ id ده مش في القائمة.")
            bot_store.wipe_user(int(target))
            self.mgr.stop(int(target))
            return self.tg.send_message(chat_id, "🧹 اتمسحت بيانات <code>%s</code>." % esc(target))
        return self.tg.send_message(chat_id, "أمر غير معروف. /help")

    # -------------------------------------------------------------- بيانات الدخول
    def _parse_credentials(self, text):
        """يقبل: "code password" أو "code:password" أو سطرين."""
        raw = text.replace("\r", "").strip()
        if ":" in raw and "\n" not in raw:
            left, right = raw.split(":", 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
        parts = [p for p in re.split(r"[\s|,;]+", raw) if p]
        if len(parts) >= 2:
            return parts[0], "".join(parts[1:]) if len(parts) > 2 else parts[1]
        lines = [p.strip() for p in raw.split("\n") if p.strip()]
        if len(lines) == 2:
            return lines[0], lines[1]
        return None

    def on_credentials(self, uid, chat_id, text, msg):
        # شبكة أمان: أي نص بيبدأ بـ "/" هو أمر، مش كود ولا باسورد
        if clean_text(text).startswith("/"):
            self.clear_pending(uid)
            return self.tg.send_message(chat_id, "أمر غير معروف. /help")
        rec = bot_store.get_user(uid)
        waiting_pass = rec.get("pending") == "wait_pass"
        parsed = self._parse_credentials(text)
        # مسح الرسالة اللي فيها الباسورد على طول
        msg_id = msg.get("message_id")
        if msg_id:
            if not self.tg.delete_message(chat_id, msg_id):
                try:
                    self.tg.edit_message(chat_id, msg_id, "🔒 (اتمسحت بيانات الدخول)")
                except Exception:
                    self.tg.send_message(chat_id, "⚠️ امسح الرسالة اللي فيها الباسورد بنفسك.")
        # كنا مستنيين كلمة المرور بس، واللي وصل كلمة واحدة = كلمة المرور
        if waiting_pass and parsed is None:
            code = rec.get("pending_code") or ""
            password = text.strip()
            if code and password:
                bot_store.set_user(uid, code=code, password=password, subject=None,
                                   message_id=None, pending=None, pending_code=None)
                return self.tg.send_message(
                    chat_id,
                    "✅ استلمت البيانات (اتمسحت من الشات).\nاختار المادة:",
                    reply_markup=kb_subjects())
        if not parsed:
            # كلمة واحدة من غير مسافات: نفترض إنها الكود ونطلب كلمة المرور
            one = text.strip()
            if one and len(one.split()) == 1 and not re.search(r"[\s]", one):
                self.set_pending(uid, "wait_pass", code=one)
                return self.tg.send_message(
                    chat_id,
                    "تمام، استلمت الكود.\nابعت <b>كلمة المرور</b> في رسالة لوحدها.",
                    parse_mode="HTML")
            self.set_pending(uid, "wait_code")
            return self.tg.send_message(
                chat_id,
                "مقدرتش أقرا البيانات. ابعتهم كده:\n<code>الكود كلمة_المرور</code>\n"
                "ولو حابب: الكود في رسالة، وكلمة المرور في رسالة تانية.",
                parse_mode="HTML")
        code, password = parsed
        bot_store.set_user(uid, code=code, password=password, subject=None, message_id=None,
                           pending=None, pending_code=None)
        return self.tg.send_message(
            chat_id,
            "✅ استلمت البيانات (اتمسحت من الشات).\nاختار المادة:",
            reply_markup=kb_subjects())

    # -------------------------------------------------------------- الاختيار والبدء
    def on_callback(self, cb):
        uid = (cb.get("from") or {}).get("id")
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        msg_id = (cb.get("message") or {}).get("message_id")
        data = cb.get("data") or ""
        if uid is None or chat_id is None:
            return
        if not self._guard(uid, chat_id):
            return self.tg.answer_callback(cb.get("id"))

        if data.startswith("adm:"):
            return self.panel.handle(cb)

        if data == "menu":
            self.tg.answer_callback(cb.get("id"))
            return self.tg.send_message(chat_id, "اختار المادة:", reply_markup=kb_subjects())

        if data.startswith("subj:"):
            key = bot_jobs.normalize_key(data.split(":", 1)[1])
            if key not in bot_jobs.SUBJECTS:
                return self.tg.answer_callback(cb.get("id"), "مادة غير معروفة")
            sub = bot_jobs.SUBJECTS[key]
            self.tg.answer_callback(cb.get("id"))
            bot_store.set_user(uid, subject=key)
            if sub.get("needs_lang"):
                return self.tg.send_message(
                    chat_id, subject_line(key) + "\nاختار اللغة:",
                    parse_mode="HTML", reply_markup=kb_lang(key))
            return self.tg.send_message(
                chat_id, subject_line(key) + "\nجاهز أبدأ؟",
                parse_mode="HTML", reply_markup=kb_confirm(key))

        if data.startswith("lang:"):
            parts = data.split(":")
            key = bot_jobs.normalize_key(parts[1] if len(parts) > 1 else "")
            lang = parts[2] if len(parts) > 2 else "ar"
            if key not in bot_jobs.SUBJECTS or lang not in ("ar", "en"):
                return self.tg.answer_callback(cb.get("id"), "اختيار غير معروف")
            bot_store.set_user(uid, subject=key, lang=lang)
            self.tg.answer_callback(cb.get("id"))
            return self.tg.send_message(
                chat_id, subject_line(key, lang) + "\nجاهز أبدأ؟",
                parse_mode="HTML", reply_markup=kb_confirm(key))

        if data.startswith("crs:"):
            try:
                idx = int(data.split(":", 1)[1])
            except (IndexError, ValueError):
                idx = -1
            return self._choose_course(uid, chat_id, cb, idx)

        if data.startswith("go:"):
            self.tg.answer_callback(cb.get("id"))
            return self.start_job(uid, chat_id, data.split(":", 1)[1])

        if data == "stop":
            ok = self.mgr.stop(uid)
            self.tg.answer_callback(cb.get("id"), "تم" if ok else "مفيش عملية شغالة")
            if not ok:
                return self.tg.send_message(chat_id, "مفيش عملية شغالة عندك.")
            return None

        if data == "status":
            self.tg.answer_callback(cb.get("id"))
            return self.tg.send_message(chat_id, self.status_text(uid), parse_mode="HTML")

        if data == "resume":
            self.tg.answer_callback(cb.get("id"))
            return self.resume(uid, chat_id)

        return self.tg.answer_callback(cb.get("id"))

    def _course_line(self, profile, courses):
        """سطر حقول الحساب زي ما المنصة رجّعتها (من غير تفسير)."""
        bits = []
        for k, v in (profile or {}).items():
            lk = str(k).lower()
            if any(h in lk for h in ("stage", "grade", "year", "level", "section", "semester")):
                if isinstance(v, (str, int, float, bool)):
                    bits.append("%s=%s" % (k, v))
        line = ""
        if bits:
            line = "🎓 حقول الصف في حسابك (زي ما المنصة رجّعتها): " + " · ".join(bits)
        elif courses:
            names = ", ".join(str(e.get("course_code") or e.get("content_id") or "?")
                              for e in courses)
            line = ("🎓 المنصة مش بترجّع حقل صف للحساب ده — المسارات اللي عندك: " + names)
        return line

    def _probe_and_choose(self, uid, chat_id, key, code, password, lang):
        """يقرأ مسارات الحساب من المنصة قبل التشغيل، والمستخدم يختار لو أكتر من واحد."""
        self.tg.send_message(chat_id, "🔎 بقرأ مسارات حسابك من المنصة… (ثانية واحدة)")
        def work():
            import qureo_solver
            res = qureo_solver.probe_courses(code, password, lang=lang)
            try:
                self._after_probe(uid, chat_id, key, lang, res)
            except Exception as e:
                self.tg.send_message(chat_id, "⚠️ حصل خطأ وأنا بقرأ مساراتك: %s" % e)
        threading.Thread(target=work, daemon=True).start()
        return None

    def _after_probe(self, uid, chat_id, key, lang, res):
        res = res or {}
        if res.get("error"):
            return self.tg.send_message(
                chat_id, "⚠️ مقدرتش أقرأ مسارات حسابك: <code>%s</code>\n"
                         "مش هبدأ من غير ما أعرف أنا بحل أنهي مسار بالظبط."
                % esc(res["error"]), parse_mode="HTML")
        courses = res.get("courses") or []
        profile = res.get("profile") or {}
        js = bot_jobs.filter_courses(courses, "javascript", lang)
        head = self._course_line(profile, courses)
        if len(js) == 1:
            e = js[0]
            bot_store.set_user(uid, course_id=e.get("content_id") or "",
                               course_name=e.get("name") or e.get("course_code") or "")
            txt = "🎓 المسار اللي في حسابك: <b>%s</b> (%s)" % (
                esc(e.get("name") or e.get("course_code") or "؟"),
                esc(e.get("course_code") or e.get("content_id") or "؟"))
            if head:
                txt += "\n" + head
            return self.tg.send_message(chat_id, txt + "\n\n" + subject_line(key, lang) +
                                        "\nجاهز أبدأ؟", parse_mode="HTML",
                                        reply_markup=kb_confirm(key))
        if len(js) > 1:
            self._course_choices[int(uid)] = {"key": key, "lang": lang,
                                              "courses": js, "profile": profile}
            rows = []
            for i, e in enumerate(js):
                label = "%s — %s (%s)" % (e.get("name") or e.get("course_code") or "؟",
                                          e.get("course_code") or e.get("content_id") or "؟",
                                          e.get("lang") or "؟")
                rows.append([{"text": label[:60], "callback_data": "crs:%d" % i}])
            rows.append([{"text": "🔙 اختيار مادة تانية", "callback_data": "menu"}])
            txt = ("🎯 حسابك فيه <b>%d</b> مسار JavaScript — مين فيهم اللي عايزه؟\n"
                   "مش هختار أنا؛ اختار انت عشان مفيش تخمين." % len(js))
            if head:
                txt += "\n" + head
            return self.tg.send_message(chat_id, txt, parse_mode="HTML",
                                        reply_markup={"inline_keyboard": rows})
        names = "\n".join("• %s (%s)" % (esc(e.get("name") or e.get("course_code") or "؟"),
                                         esc(e.get("course_code") or e.get("content_id") or "؟"))
                          for e in courses) or "(مفيش مسارات)"
        return self.tg.send_message(
            chat_id, "⚠️ مش لاقي مسار JavaScript في حسابك. المسارات اللي المنصة رجّعتها:\n"
                     + names, parse_mode="HTML")

    def _choose_course(self, uid, chat_id, cb, idx):
        st = self._course_choices.get(int(uid))
        if not st or idx < 0 or idx >= len(st["courses"]):
            self.tg.answer_callback(cb.get("id"), "اختار من القايمة")
            return self.tg.send_message(chat_id, "اختار المسار من القايمة الأول:",
                                        reply_markup=kb_subjects())
        e = st["courses"][idx]
        bot_store.set_user(uid, course_id=e.get("content_id") or "",
                           course_name=e.get("name") or e.get("course_code") or "",
                           subject=st["key"])
        self._course_choices.pop(int(uid), None)
        self.tg.answer_callback(cb.get("id"), "تم")
        txt = "✅ اخترت: <b>%s</b> (%s)\nهفضل فاكره لك، ومش هسألك تاني." % (
            esc(e.get("name") or e.get("course_code") or "؟"),
            esc(e.get("course_code") or e.get("content_id") or "؟"))
        return self.tg.send_message(chat_id, txt + "\n\n" + subject_line(st["key"], st["lang"]) +
                                    "\nجاهز أبدأ؟", parse_mode="HTML",
                                    reply_markup=kb_confirm(st["key"]))

    def start_job(self, uid, chat_id, subject_key=None):
        rec = bot_store.get_user(uid)
        code = rec.get("code")
        password = rec.get("password")
        subject_key = bot_jobs.normalize_key(subject_key or rec.get("subject"))
        lang = rec.get("lang") or "ar"
        sub = bot_jobs.SUBJECTS.get(subject_key) or {}
        if not code or not password:
            self.set_pending(uid, "wait_code")
            return self.tg.send_message(
                chat_id, "محتاج الكود وكلمة المرور الأول.\nابعتهم كده:\n"
                         "<code>الكود كلمة_المرور</code>", parse_mode="HTML")
        if not subject_key:
            return self.tg.send_message(chat_id, "اختار المادة الأول:", reply_markup=kb_subjects())

        # المسار اللي بيتحل لازم يكون معروف: لو الحساب ممكن يكون فيه أكتر من
        # مسار، بنقرأهم من المنصة الأول والمستخدم يختار (مفيش تخمين)
        if subject_key == "js_secondary" and not rec.get("course_id"):
            return self._probe_and_choose(uid, chat_id, subject_key, code, password, lang)

        job, err = self.mgr.submit(uid, code, password, subject_key, lang)
        if job is None:
            if err.startswith("🎮"):
                return self.tg.send_message(chat_id, err, parse_mode="HTML")
            if err.startswith("⏸"):
                return self.tg.send_message(chat_id, err, parse_mode="HTML")
            return self.tg.send_message(chat_id, "⚠️ " + err)
        bot_store.set_user(uid, subject=subject_key, status="queued")
        sent = self.tg.send_message(chat_id, self.progress_text(job), parse_mode="HTML",
                                    reply_markup=kb_running())
        if isinstance(sent, dict):
            job.message_id = sent.get("message_id")
            bot_store.set_user(uid, message_id=job.message_id)
        return sent

    def resume(self, uid, chat_id):
        self.mgr._resume_counts.pop(int(uid), None)   # إعادة يدوية = عدّاد جديد
        rec = bot_store.get_user(uid)
        if not rec.get("code") or not rec.get("password"):
            return self.tg.send_message(chat_id, "مفيش بيانات محفوظة — ابعت الكود والباسورد من جديد.")
        job = self.mgr.get(uid)
        if job is not None and job.running:
            return self.tg.send_message(chat_id, "في عملية شغالة بالفعل.")
        return self.start_job(uid, chat_id, rec.get("subject"))

    # -------------------------------------------------------------- النصوص
    def _position_lines(self, job):
        pos = self.mgr.position(job.uid)
        snap = self.mgr.snapshot()
        if pos is None:
            return ""
        if pos == 0:
            return "▶️ شغال دلوقتي (%d من %d شغالين)" % (snap["active"], snap["max"])
        ahead = max(0, pos - 1)
        wait = hhmmss(time.time() - job.queued_at)
        st = job.stats()
        done_txt = ("اتعمل منه %d%%" % st["pct"]) if st["pct"] else "لسه ما بدأش"
        return ("⏳ في الانتظار — دورك: %d (فيه %d قبلك) · %s\n"
                "🔄 شغالين دلوقتي: %d من %d · مستني من %s"
                % (pos, ahead, done_txt, snap["active"], snap["max"], wait))

    def _bar(self, pct):
        pct = max(0, min(100, int(pct)))
        return "▓" * (pct // 10) + "░" * (10 - pct // 10)

    def _percent_lines(self, job):
        """سطر نسبة لكل مادة — نفس شكل شريط "نسبة الحل" بالظبط."""
        out = []
        for sub in job.subjects():
            if sub.get("missing"):
                reason = (sub.get("error") or "").strip()
                out.append("• %s: ⚠️ مفيش بيانات من التشغيل%s"
                           % (esc(sub["name"]), (" — " + esc(reason)) if reason else ""))
                continue
            if sub.get("total"):
                out.append("• %s: %s %d%% (فصول %d/%d)"
                           % (esc(sub["name"]), self._bar(sub["pct"]), sub["pct"],
                              sub["done"], sub["total"]))
            else:
                out.append("• %s: %s %d%%" % (esc(sub["name"]), self._bar(sub["pct"]), sub["pct"]))
            if sub.get("total") and sub.get("done") == sub.get("total") \
                    and not sub.get("written"):
                out.append("   ✅ مكتملة — مفيش حاجة محتاجة تتحل")
        missing_names = {x["name"] for x in job.subjects() if x.get("missing")}
        for part, error in (getattr(job.solver, "errors", None) or []):
            if part in missing_names:
                continue
            out.append("⚠️ %s فشلت: %s" % (esc(part), esc(error)))
        return out

    def _answers_line(self, job):
        subs = job.subjects()
        written = sum(int(x.get("written") or 0) for x in subs)
        avail = sum(int(x.get("available") or 0) for x in subs)
        if avail:
            return "✍️ إجابات: %d/%d (%d%%)" % (written, avail, int(written * 100 / avail))
        if written:
            return "✍️ إجابات: %d" % written
        return ""

    def progress_text(self, job):
        label = esc(job.subject["label"])
        head = "⏳ <b>%s</b>" % label
        if getattr(job, "resume_attempt", 0):
            head += " — 🔄 إعادة تلقائية %d من %d" % (job.resume_attempt,
                                                      bot_jobs.AUTO_RESUME_MAX)
        parts = [head]
        acc = (getattr(job, "account_info", None)
               or getattr(getattr(job, "solver", None), "account_info", None) or {})
        if acc.get("course_name") or acc.get("course_code"):
            line = "🎓 المسار اللي المنصة رجّعته: %s (%s)" % (
                esc(acc.get("course_name") or "؟"), esc(acc.get("course_code") or "؟"))
            st = acc.get("stage_fields") or {}
            if st:
                line += " · " + " · ".join("%s=%s" % (esc(k), esc(v)) for k, v in st.items())
            else:
                line += " · المنصة مش بترجّع حقل صف للحساب ده"
            parts.append(line)
        pos = self._position_lines(job)
        if pos:
            parts.append(pos)
        p = job.progress or {}
        if p.get("title") and job.state in ("running", "queued"):
            parts.append("📚 %s" % esc(p.get("title")))
        parts.append("📊 نسبة الحل:")
        parts.extend(self._percent_lines(job))
        ans = self._answers_line(job)
        if ans:
            parts.append(ans)
        parts.append("⏱ %s" % hhmmss(job.elapsed()))
        tail = job.tail(MAX_LOG_LINES)
        if tail:
            parts.append("<pre>" + esc("\n".join(tail)) + "</pre>")
        return "\n".join(parts)

    def final_text(self, job):
        label = esc(job.subject["label"])
        state = job.state
        if state == "done":
            head = "✅ <b>خلص الحل — %s</b>" % label
        elif state == "stopped":
            head = "⏹ <b>اتوقف — %s</b> (اتحفظ اللي اكتمل)" % label
        elif state == "failed":
            head = "❌ <b>فشل — %s</b>" % label
        else:
            head = "• <b>%s</b>" % label
        parts = [head, "⏱ %s" % hhmmss(job.elapsed())]
        if not job.summary_text:
            parts.append("📊 نسبة الحل:")
            parts.extend(self._percent_lines(job))
        if job.summary_text:
            parts.append("<pre>" + esc(job.summary_text) + "</pre>")
        elif job.report:
            parts.append("<pre>" + esc(bot_jobs._build_summary(job)) + "</pre>")
        if job.error:
            parts.append("الخطأ: <code>%s</code>" % esc(job.error))
        info = getattr(job, "resume_info", None)
        if info and info.get("gave_up"):
            parts.append("❗ وقفت بعد %s محاولة إعادة تلقائية — محتاج تدخّل: /resume"
                         % (int(info.get("attempt") or 0)))
        elif info:
            parts.append("🔄 هجرّب تلقائي تاني بعد %d ثانية (محاولة %s من %s) — "
                         "مش محتاج تعمل حاجة."
                         % (int(info.get("delay") or 0), esc(info.get("attempt")),
                            esc(info.get("max"))))
        return "\n".join(parts)

    def status_text(self, uid):
        pending = self.mgr.resume_pending(uid)
        if pending:
            left, attempt = pending
            return ("🔄 الشغل راجع لوحده — هيبدأ تاني بعد ~%d ثانية "
                    "(محاولة %d من %d). مش محتاج تكتب /resume."
                    % (left, attempt, bot_jobs.AUTO_RESUME_MAX))
        job = self.mgr.get(uid)
        if job is None:
            rec = bot_store.get_user(uid)
            if rec.get("subject"):
                return ("مفيش عملية شغالة.\nآخر مادة: <b>%s</b>\nاستخدم /resume لإعادة التشغيل."
                        % esc(bot_jobs.SUBJECTS.get(rec["subject"], {}).get("label", "")))
            return "مفيش عملية شغالة. ابعت الكود والباسورد للبدء."
        if job.running:
            return self.progress_text(job)
        return self.final_text(job)

    def queue_text(self):
        snap = self.mgr.snapshot()
        lines = ["🛠 <b>الطابور</b> — شغال: %d/%d · مستني: %d"
                 % (snap["active"], snap["max"], len(snap["queued"]))]
        if not snap["running"] and not snap["queued"]:
            lines.append("مفيش حاجة شغالة.")
        for job in snap["running"]:
            p = job.progress or {}
            chapter = ""
            if p.get("total"):
                chapter = " — فصل: %s (%s/%s)" % (p.get("title") or "", p.get("done"), p.get("total"))
            lines.append("▶️ <code>%s</code> — %s%s — %d%% — شغال من %s"
                         % (esc(job.uid), esc(job.subject["label"]), esc(chapter),
                            job.stats()["pct"], hhmmss(time.time() - job.started_at)))
        for i, job in enumerate(snap["queued"], 1):
            lines.append("⏳ %d) <code>%s</code> — %s — %d%% — مستني من %s"
                         % (i, esc(job.uid), esc(job.subject["label"]),
                            job.stats()["pct"], hhmmss(time.time() - job.queued_at)))
        return "\n".join(lines)

    # -------------------------------------------------------------- التحديث الحي
    def _ticker(self):
        while not self._stop.is_set():
            time.sleep(0.5)
            try:
                self._tick_once()
            except Exception:
                log("خطأ في التحديث الدوري:\n" + traceback.format_exc())

    def _tick_once(self):
        snap = self.mgr.snapshot()
        jobs = list(snap["running"]) + list(snap["queued"])
        for job in jobs:
            try:
                self._scan_failures(job)
            except Exception:
                pass
        # نسخة احتياطية يومية (مرة في اليوم بالكتير)
        now = time.time()
        if now - self._last_backup_check >= 3600:
            self._last_backup_check = now
            try:
                import backup
                backup.maybe_daily(log=log)
            except Exception:
                pass
        if now - self._last_notify >= NOTIFY_EVERY:
            self._last_notify = now
            try:
                bot_notify.update(bot_notify.status_text(self.mgr), log=log,
                                  min_interval=NOTIFY_EVERY - 1)
            except Exception:
                pass
        for job in jobs:
            if not job.message_id:
                continue
            now = time.time()
            with self._edit_lock:
                last = self._last_edit.get(job.uid, 0)
                if now - last < EDIT_EVERY:
                    continue
                self._last_edit[job.uid] = now
            try:
                self.tg.edit_message(job.uid, job.message_id, self.progress_text(job),
                                     parse_mode="HTML", reply_markup=kb_running())
            except bot_tg.TelegramError as e:
                # "message is not modified" طبيعي لما مفيش تغيير
                if "not modified" not in str(e).lower():
                    log("تعديل التقدّم فشل: %s" % e)

    def _send_final(self, job):
        text = self.final_text(job)
        bot_store.set_user(job.uid, status=job.state)
        try:
            if job.message_id:
                self.tg.edit_message(job.uid, job.message_id, text,
                                     parse_mode="HTML", reply_markup=kb_finished())
                return
        except bot_tg.TelegramError as e:
            log("تعديل الرسالة النهائية فشل: %s" % e)
        try:
            self.tg.send_message(job.uid, text, parse_mode="HTML", reply_markup=kb_finished())
        except bot_tg.TelegramError as e:
            log("إرسال الرسالة النهائية فشل: %s" % e)


# ------------------------------------------------------------------ main
def main(argv):
    if "--selfcheck" in argv:
        import bot_selfcheck
        return bot_selfcheck.main()

    bot_store.ensure_dirs()
    # أول سطر في اللوج: الملفات موجودة وسليمة؟ (قبل أي شغل)
    try:
        import preflight
        _ok, _line, _ = preflight.check(log=log)
        log(_line)
    except Exception as _e:
        log("🔎 فحص الملفات: مقدرتش أفحص (%s)" % str(_e)[:80])
    try:
        import backup
        backup.on_start(log=log)      # نسخة مع كل تشغيل
        backup.maybe_daily(log=log)   # ونسخة يومية
    except Exception:
        pass
    # سطر واضح عن لوحة التحكم — قبل أي حاجة تانية تمنع التشغيل
    try:
        log(bot_store.admin_status_line())
    except Exception as _e:
        log("🛠 لوحة التحكم: مقدرتش أفحص ملف الأدمن (%s)" % str(_e)[:80])
    token = bot_store.load_token()
    if not token:
        log("مفيش توكن.")
        log("حط التوكن في: %s" % bot_store.TOKEN_FILE)
        log("أو: export TELEGRAM_BOT_TOKEN=...")
        log("تجيب التوكن من @BotFather على تليجرام (/newbot).")
        return 2
    if not bot_tg.looks_like_token(token):
        log("⚠️ شكل التوكن غريب — هجرّب على أي حال (المصدر: %s)." % bot_store.token_hint())
    else:
        log("التوكن متقرا من: %s" % bot_store.token_hint())

    tg = bot_tg.Tg(token, log=log)
    try:
        me = tg.get_me()
        log("البوت: @%s" % (me or {}).get("username", "?"))
    except bot_tg.TelegramError as e:
        log("التوكن مرفوض من تليجرام: %s" % e)
        log("لو التوكن اتكتب في شات قبل كده: اعمله /revoke من BotFather وجيب واحد جديد.")
        return 2
    tg.delete_webhook()

    bot = Bot(tg)

    def _sig(signum, frame):
        log("استلام إشارة إيقاف (%s) — بقفل." % signum)
        bot.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _sig)
        except Exception:
            pass

    allow = bot_store.load_allow()
    log("الطابور: %d شغالين بالكتير · مسموح لهم: %d" % (bot.mgr.max_running, len(allow["ids"])))
    log("مجلد البيانات: %s" % bot_store.DATA_ROOT)
    bot.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
