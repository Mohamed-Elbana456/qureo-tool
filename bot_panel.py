# -*- coding: utf-8 -*-
"""لوحة تحكم المالك جوه البوت — للمالك بس، ومخفية تمامًا عن أي حد تاني.

المعرّف بييجي من متغير البيئة BOT_ADMIN_ID أو من ملف bot_admin.txt جنب
التوكن. لو مش موجود: اللوحة مقفولة خالص والبوت بيشتغل زي ما هو.
"""
import json
import os
import time

import bot_audit
import bot_jobs
import bot_notify
import bot_problems
import bot_store


def _esc(text):
    """تهريب HTML لأي نص جاي من المنصة (سبب الرفض)."""
    return (str(text if text is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _fmt(sec):
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%dس %02dد" % (h, m)
    if m:
        return "%dد %02dث" % (m, s)
    return "%dث" % s


class Panel:
    def __init__(self, bot):
        self.bot = bot

    # -------------------------------------------------------------- صلاحية
    @property
    def admin(self):
        return bot_store.admin_id()

    def enabled(self):
        return bool(self.admin)

    def is_admin(self, uid):
        return bool(self.admin) and int(uid) == int(self.admin)

    # -------------------------------------------------------------- واجهة
    def kb_home(self):
        return {"inline_keyboard": [
            [{"text": "👥 اللي شغال دلوقتي", "callback_data": "adm:running"}],
            [{"text": "📋 الطابور الكامل", "callback_data": "adm:queue"}],
            [{"text": "⚙️ عدد التشغيل المتزامن", "callback_data": "adm:workers"}],
            [{"text": "🔁 عدد المحاولات", "callback_data": "adm:attempts"}],
            [{"text": "⚠️ المشاكل", "callback_data": "adm:problems"}],
            [{"text": "📈 مشاكل اليوم", "callback_data": "adm:problemday"}],
            [{"text": "⏯ إيقاف/تشغيل البوت", "callback_data": "adm:pause"}],
            [{"text": "📊 إحصائيات اليوم", "callback_data": "adm:stats"}],
            [{"text": "👤 المستخدمون (تحكم كامل)", "callback_data": "adm:users"}],
            [{"text": "🚫 حظر / فك حظر", "callback_data": "adm:bans"}],
            [{"text": "🧹 الملفات وبنك الإجابات", "callback_data": "adm:files"}],
            [{"text": "📝 سجل الإدارة", "callback_data": "adm:audit"}],
            [{"text": "🔄 تحديث", "callback_data": "adm:home"}],
        ]}

    def home_text(self):
        snap = self.bot.mgr.snapshot()
        settings = bot_store.load_settings()
        state = "⏸ متوقف مؤقتًا" if settings.get("paused") else "▶️ شغال"
        users = len(bot_store.load_allow().get("ids") or [])
        return ("🛠 <b>لوحة التحكم</b>\n"
                "الحالة: %s\n"
                "شغال: %d/%d · في الانتظار: %d · مسموح لهم: %d\n"
                "المعرّف بتاعك: <code>%s</code>"
                % (state, snap["active"], snap["max"], len(snap["queued"]),
                   users, self.admin))

    def open(self, chat_id):
        return self.bot.tg.send_message(chat_id, self.home_text(), parse_mode="HTML",
                                        reply_markup=self.kb_home())

    # -------------------------------------------------------------- تنفيذ
    def handle(self, cb):
        """كل نداءات adm:* — بترجّع True لو اتعالجت."""
        uid = (cb.get("from") or {}).get("id")
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id")
        data = cb.get("data") or ""
        if not self.is_admin(uid):
            # مفيش أي إشارة إن فيه لوحة
            self.bot.tg.answer_callback(cb.get("id"))
            return True
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else "home"
        arg = parts[2] if len(parts) > 2 else ""
        self.bot.tg.answer_callback(cb.get("id"))

        if action == "home":
            return self.bot.tg.send_message(chat_id, self.home_text(), parse_mode="HTML",
                                            reply_markup=self.kb_home())
        if action == "running":
            return self.bot.tg.send_message(chat_id, self.running_text(), parse_mode="HTML",
                                            reply_markup=self.kb_running_list())
        if action == "queue":
            return self.bot.tg.send_message(chat_id, self.bot.queue_text(),
                                            parse_mode="HTML", reply_markup=self.kb_home())
        if action == "workers":
            return self.bot.tg.send_message(chat_id, self.workers_text(), parse_mode="HTML",
                                            reply_markup=self.kb_workers())
        if action == "workers_set":
            return self._set_workers(chat_id, arg)
        if action == "attempts":
            return self.bot.tg.send_message(chat_id, self.attempts_text(), parse_mode="HTML",
                                            reply_markup=self.kb_attempts())
        if action == "set_attempts":
            return self._set_attempts(chat_id, arg, parts[3] if len(parts) > 3 else "")
        if action == "problems":
            return self.bot.tg.send_message(chat_id, self.problems_text(), parse_mode="HTML",
                                            reply_markup=self.kb_problems())
        if action == "problemday":
            return self.bot.tg.send_message(chat_id, self.problemday_text(),
                                            parse_mode="HTML", reply_markup=self.kb_problems())
        if action == "pause":
            return self.toggle_pause(chat_id)
        if action == "stats":
            return self.bot.tg.send_message(chat_id, self.stats_text(), parse_mode="HTML",
                                            reply_markup=self.kb_home())
        if action == "bans":
            return self.bot.tg.send_message(chat_id, self.bans_text(), parse_mode="HTML",
                                            reply_markup=self.kb_bans())
        if action == "ban":
            return self._ban(chat_id, arg, True)
        if action == "unban":
            return self._ban(chat_id, arg, False)
        if action == "stop":
            return self._stop_one(chat_id, arg)
        if action == "resume":
            return self._resume_one(chat_id, arg)
        if action == "files":
            return self.bot.tg.send_message(chat_id, self.files_text(), parse_mode="HTML",
                                            reply_markup=self.kb_files())
        if action == "clean":
            return self._clean(chat_id)
        if action == "banks":
            return self.bot.tg.send_message(chat_id, self.banks_text(), parse_mode="HTML",
                                            reply_markup=self.kb_banks())
        if action == "clearbank":
            return self._clear_bank(chat_id, arg, confirm=False)
        if action == "clearbank_yes":
            return self._clear_bank(chat_id, arg, confirm=True)
        if action == "users":
            try:
                page = int(arg or 0)
            except (TypeError, ValueError):
                page = 0
            return self.bot.tg.send_message(chat_id, self.users_text(page), parse_mode="HTML",
                                            reply_markup=self.kb_users(page))
        if action == "u":
            return self._user_card(chat_id, arg)
        if action == "ustop":
            return self._stop_one(chat_id, arg)
        if action == "uresume":
            return self._resume_one(chat_id, arg)
        if action == "uban":
            return self._ban(chat_id, arg, True)
        if action == "uunban":
            return self._ban(chat_id, arg, False)
        if action == "uwipe":
            return self._wipe_user(chat_id, arg, confirm=False)
        if action == "uwipe_yes":
            return self._wipe_user(chat_id, arg, confirm=True)
        if action == "uhist":
            return self.bot.tg.send_message(chat_id, self.user_history_text(arg),
                                            parse_mode="HTML",
                                            reply_markup=self.kb_user(arg))
        if action == "audit":
            return self.bot.tg.send_message(chat_id, self.audit_text(), parse_mode="HTML",
                                            reply_markup=self.kb_audit())
        return self.bot.tg.send_message(chat_id, self.home_text(), parse_mode="HTML",
                                        reply_markup=self.kb_home())

    # -------------------------------------------------------------- نصوص
    def running_text(self):
        snap = self.bot.mgr.snapshot()
        if not snap["running"] and not snap["queued"]:
            return "مفيش أي حد شغال دلوقتي."
        lines = ["👥 <b>اللي شغال دلوقتي</b> — %d شغال · %d في الانتظار"
                 % (snap["active"], len(snap["queued"]))]
        for job in snap["running"]:
            st = job.stats()
            lines.append("▶️ <code>%s</code> — %s — %d%% (فصول %d/%d) — من %s"
                         % (job.uid, job.subject["label"], st["pct"], st["chapters_done"],
                            st["chapters_total"], _fmt(time.time() - job.started_at)))
        for i, job in enumerate(snap["queued"], 1):
            st = job.stats()
            lines.append("⏳ %d) <code>%s</code> — %s — %d%% — مستني من %s"
                         % (i, job.uid, job.subject["label"], st["pct"],
                            _fmt(time.time() - job.queued_at)))
        return "\n".join(lines)

    def kb_running_list(self):
        rows = []
        snap = self.bot.mgr.snapshot()
        for job in snap["running"]:
            rows.append([{"text": "⏹ وقف %s" % job.uid, "callback_data": "adm:stop:%s" % job.uid}])
        for job in snap["queued"]:
            rows.append([{"text": "⏹ إلغاء %s" % job.uid, "callback_data": "adm:stop:%s" % job.uid}])
        # إعادة تشغيل أي حد عنده بيانات محفوظة ومش شغال
        for uid, rec in bot_store.all_users().items():
            job = self.bot.mgr.get(int(uid))
            if (job is None or not job.running) and rec.get("code") and rec.get("password"):
                rows.append([{"text": "▶️ تشغيل %s" % uid,
                              "callback_data": "adm:resume:%s" % uid}])
        rows.append([{"text": "🔙 رجوع", "callback_data": "adm:home"}])
        return {"inline_keyboard": rows[:12]}

    def workers_text(self):
        m = self.bot.mgr
        return ("⚙️ <b>عدد التشغيل المتزامن</b>\n"
                "الحالي: <b>%d</b> (الحد الأقصى المسموح 6)\n"
                "شغال دلوقتي: %d · في الانتظار: %d\n"
                "التغيير بيتحفظ ويفضل بعد إعادة التشغيل."
                % (m.max_running, m.active, len(m.queue)))

    def kb_workers(self):
        row = [{"text": "− %d" % n, "callback_data": "adm:workers_set:%d" % n}
               for n in range(max(1, self.bot.mgr.max_running - 1),
                              min(6, self.bot.mgr.max_running + 1) + 1)]
        return {"inline_keyboard": [row, [{"text": "🔙 رجوع", "callback_data": "adm:home"}]]}

    def _set_workers(self, chat_id, arg):
        try:
            n = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "رقم غير صحيح.", reply_markup=self.kb_workers())
        n = max(1, min(6, n))
        before = self.bot.mgr.max_running
        self.bot.mgr.max_running = n
        bot_store.save_settings(max_running=n)
        bot_audit.log(self.admin, "workers", before=before, after=n)
        return self.bot.tg.send_message(
            chat_id, "✅ عدد التشغيل المتزامن بقى <b>%d</b> واتحفظ." % n,
            parse_mode="HTML", reply_markup=self.kb_workers())

    def attempts_text(self):
        st = bot_store.load_settings()
        return ("🔁 <b>عدد المحاولات</b>\n"
                "محاولات الفصل: <b>%d</b> (1–20)\n"
                "إعادة السؤال: <b>%d</b> (1–10)\n\n"
                "بين المحاولات انتظار قصير متزايد، والسؤال اللي المنصة ترفضه أو "
                "إجابته ما تطابقش بيتعاد لوحده.\n"
                "التغيير بيتحفظ ويفضل بعد إعادة التشغيل."
                % (st["chapter_attempts"], st["question_retries"]))

    def kb_attempts(self):
        st = bot_store.load_settings()
        ca, qr = st["chapter_attempts"], st["question_retries"]
        return {"inline_keyboard": [
            [{"text": "− فصل", "callback_data": "adm:set_attempts:chapter_attempts:%d" % (ca - 1)},
             {"text": "فصل %d" % ca, "callback_data": "adm:attempts"},
             {"text": "+ فصل", "callback_data": "adm:set_attempts:chapter_attempts:%d" % (ca + 1)}],
            [{"text": "− سؤال", "callback_data": "adm:set_attempts:question_retries:%d" % (qr - 1)},
             {"text": "سؤال %d" % qr, "callback_data": "adm:attempts"},
             {"text": "+ سؤال", "callback_data": "adm:set_attempts:question_retries:%d" % (qr + 1)}],
            [{"text": "🔙 رجوع", "callback_data": "adm:home"}],
        ]}

    def _set_attempts(self, chat_id, field, value):
        try:
            n = int(value)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "رقم غير صحيح.",
                                            reply_markup=self.kb_attempts())
        before = bot_store.load_settings().get(field)
        if field == "chapter_attempts":
            n = max(1, min(20, n))
            bot_store.save_settings(chapter_attempts=n)
            label = "محاولات الفصل"
        elif field == "question_retries":
            n = max(1, min(10, n))
            bot_store.save_settings(question_retries=n)
            label = "إعادة السؤال"
        else:
            return self.bot.tg.send_message(chat_id, "إعداد غير معروف.",
                                            reply_markup=self.kb_attempts())
        import bot_jobs
        bot_jobs._apply_attempt_settings()
        bot_audit.log(self.admin, "attempts", target=field, before=before, after=n,
                      note=label)
        return self.bot.tg.send_message(
            chat_id, "✅ <b>%s</b> بقى <b>%d</b> واتحفظ." % (label, n),
            parse_mode="HTML", reply_markup=self.kb_attempts())

    def toggle_pause(self, chat_id):
        settings = bot_store.load_settings()
        paused = not settings.get("paused")
        bot_store.save_settings(paused=paused)
        self.bot.mgr.paused = paused      # الإيقاف يسري فورًا مش بعد إعادة التشغيل
        bot_audit.log(self.admin, "pause", before=not paused, after=paused)
        if paused:
            self.bot.mgr.stop_all()
            text = ("⏸ <b>اتوقف البوت مؤقتًا</b>\n"
                    "كل العمليات الجارية اتوقف طلبها، ومفيش حد جديد هيقدر يبدأ.\n"
                    "(ده إيقاف مؤقت من تليجرام — لإيقاف البرنامج نفسه: bash stop_bot.sh)")
        else:
            text = "▶️ <b>البوت رجع شغال</b> — يقدر يستقبل عمليات جديدة."
        return self.bot.tg.send_message(chat_id, text, parse_mode="HTML",
                                        reply_markup=self.kb_home())

    # -------------------------------------------------------------- المشاكل
    def problems_text(self):
        """إيه اللي اتصلح لوحده وإيه اللي لسه محتاج تدخّل — بنص سبب المنصة."""
        rep = bot_problems.day_report()
        ev = bot_problems.events(limit=60)
        fixed = [e for e in ev if e.get("kind") == "chapter_fixed"]
        left = [e for e in ev if e.get("kind") == "chapter_unresolved"]
        lines = ["⚠️ <b>المشاكل</b> — النهارده: %d خطأ (%d رفض سؤال · %d فصل فشل)"
                 % (rep["errors"], rep["questions"], rep["chapters"])]
        if left:
            lines.append("")
            lines.append("❗ <b>لسه محتاج تدخّل (%d)</b>" % len(left))
            for e in left[:6]:
                lines.append("• فصل %s · %s — <code>%s</code>"
                             % (_esc(e.get("chapter_seq")), _esc(e.get("subject") or "-"),
                                _esc((e.get("reason") or "بدون سبب")[:150])))
        if fixed:
            lines.append("")
            lines.append("✅ <b>اتصلح أوتوماتيك (%d)</b>" % len(fixed))
            for e in fixed[:6]:
                lines.append("• فصل %s · %s — %s"
                             % (_esc(e.get("chapter_seq")), _esc(e.get("subject") or "-"),
                                _esc((e.get("reason") or "")[:120])))
        drift = [e for e in ev if e.get("kind") == "platform_drift"]
        if drift:
            lines.append("")
            lines.append("⚠️ <b>المسار اتغير (%d)</b>" % len(drift))
            for e in drift[:5]:
                lines.append("• <code>%s</code> — %s"
                             % (_esc(e.get("route") or "-"),
                                _esc((e.get("reason") or "")[:140])))
        rejected = [e for e in ev if e.get("kind") == "question_rejected"]
        if rejected:
            lines.append("")
            lines.append("🚫 <b>أسئلة رفضتها المنصة (%d)</b>" % len(rejected))
            for e in rejected[:5]:
                lines.append("• فصل %s · سؤال %s · HTTP %s — <code>%s</code>"
                             % (_esc(e.get("chapter_seq")), _esc(e.get("question_id")),
                                _esc(e.get("status") or "-"),
                                _esc((e.get("reason") or "")[:120])))
        if not (left or fixed or rejected or drift):
            lines.append("مفيش أي مشاكل مسجّلة — كل حاجة عدّت من أول مرة.")
        if not left:
            lines.append("")
            lines.append("مفيش حاجة محتاجة منك دلوقتي.")
        return "\n".join(lines)

    def kb_problems(self):
        rows = [[{"text": "📈 مشاكل اليوم", "callback_data": "adm:problemday"}]]
        rows.append([{"text": "🔄 تحديث", "callback_data": "adm:problems"}])
        rows.append([{"text": "🔙 رجوع", "callback_data": "adm:home"}])
        return {"inline_keyboard": rows}

    def problemday_text(self):
        rep = bot_problems.day_report()
        lines = ["📈 <b>مشاكل اليوم</b> (%s)" % _esc(rep["day"]),
                 "إجمالي الأخطاء: <b>%d</b>" % rep["errors"],
                 "رفض أسئلة: %d" % rep["questions"],
                 "فصول فشلت: %d" % rep["chapters"]]
        top = rep.get("top")
        if top:
            lines.append("الفصل الأكثر تكرارًا: فصل %s (%s) — %d مرة"
                         % (_esc(top["seq"]), _esc(top["subject"] or "-"), top["count"]))
        else:
            lines.append("الفصل الأكثر تكرارًا: مفيش")
        if rep["attempt_samples"]:
            lines.append("متوسط المحاولات لكل فصل: <b>%.1f</b> (من %d فصل)"
                         % (rep["avg_attempts"], rep["attempt_samples"]))
        else:
            lines.append("متوسط المحاولات لكل فصل: مفيش فصول اتسجلت النهارده")
        lines.append("عمليات النهارده: %d" % rep["runs"])
        return "\n".join(lines)

    def stats_text(self):
        st = bot_store.load_stats()
        runs = int(st.get("runs") or 0)
        secs = int(st.get("seconds") or 0)
        avg = int(secs / runs) if runs else 0
        return ("📊 <b>إحصائيات اليوم</b> (%s)\n"
                "عمليات: %d\nفصول فشلت: %d\n"
                "متوسط زمن العملية: %s\nإجمالي وقت الحل: %s"
                % (st.get("day") or "-", runs, int(st.get("failed") or 0),
                   _fmt(avg), _fmt(secs)))

    def bans_text(self):
        allow = bot_store.load_allow()
        ids = allow.get("ids") or []
        lines = ["🚫 <b>حظر / فك حظر</b>", "المسموح لهم: %d" % len(ids)]
        if not ids:
            lines.append("مفيش حد مسموح.")
        return "\n".join(lines)

    def kb_bans(self):
        allow = bot_store.load_allow()
        rows = []
        for uid in (allow.get("ids") or [])[:8]:
            rows.append([{"text": "🚫 احظر %s" % uid, "callback_data": "adm:ban:%s" % uid}])
        for uid, rec in list(bot_store.all_users().items())[:8]:
            if int(uid) not in (allow.get("ids") or []):
                rows.append([{"text": "✅ اسمح %s" % uid,
                              "callback_data": "adm:unban:%s" % uid}])
        rows.append([{"text": "🔙 رجوع", "callback_data": "adm:home"}])
        return {"inline_keyboard": rows[:10]}

    def _ban(self, chat_id, arg, ban):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.")
        if target == self.admin:
            return self.bot.tg.send_message(chat_id, "مش هتحظر نفسك 🙂")
        if ban:
            bot_store.remove_user(target)
            self.bot.mgr.stop(target)
            bot_audit.log(self.admin, "ban", target=target, before="مسموح", after="محظور")
            text = "🚫 <b>%s اتحظر</b> — اتوقف شغله ومش هيقدر يستخدم البوت." % target
        else:
            bot_store.add_user(target)
            bot_audit.log(self.admin, "unban", target=target, before="محظور", after="مسموح")
            text = "✅ <b>%s اتسمح له</b> يستخدم البوت." % target
        return self.bot.tg.send_message(chat_id, text, parse_mode="HTML",
                                        reply_markup=self.kb_bans())

    def _stop_one(self, chat_id, arg):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.")
        ok = self.bot.mgr.stop(target)
        if ok:
            bot_audit.log(self.admin, "stop", target=target, before="شغال", after="متوقف")
        return self.bot.tg.send_message(
            chat_id, ("⏹ <b>%s اتوقف</b> — هيتحفظ اللي اكتمل." % target) if ok
            else "مفيش عملية شغالة للمستخدم %s." % target,
            parse_mode="HTML", reply_markup=self.kb_running_list())

    def _resume_one(self, chat_id, arg):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.")
        rec = bot_store.get_user(target)
        if not rec.get("code") or not rec.get("password"):
            return self.bot.tg.send_message(
                chat_id, "المستخدم %s مفيش عنده بيانات محفوظة — لازم يبعت الكود والباسورد." % target)
        job, err = self.bot.mgr.submit(target, rec["code"], rec["password"],
                                       rec.get("subject") or "qureo", rec.get("lang"))
        if job is None:
            return self.bot.tg.send_message(chat_id, "⚠️ " + err)
        bot_audit.log(self.admin, "resume", target=target, before="متوقف", after="شغال",
                      note=job.subject["label"])
        return self.bot.tg.send_message(
            chat_id, "▶️ <b>%s بدأ</b> — %s" % (target, job.subject["label"]),
            parse_mode="HTML", reply_markup=self.kb_running_list())

    def files_text(self):
        return ("🧹 <b>الملفات وبنك الإجابات</b>\n"
                "• تنظيف الملفات: بيشيل الملفات المؤقتة الميتة والنسخ التالفة الزيادة.\n"
                "• بنك الإجابات: لكل مستخدم على حدة، وبيتطلب تأكيد قبل المسح.\n"
                "البنوك ما بتتمسحش لوحدها أبدًا.")

    def kb_files(self):
        return {"inline_keyboard": [
            [{"text": "🧹 نظّف الملفات المؤقتة", "callback_data": "adm:clean"}],
            [{"text": "🗄️ بنوك الإجابات", "callback_data": "adm:banks"}],
            [{"text": "🔙 رجوع", "callback_data": "adm:home"}],
        ]}

    def _clean(self, chat_id):
        import glob
        removed = 0
        freed = 0
        now = time.time()
        for root in (bot_store.DATA_ROOT, os.path.join(bot_store.DATA_ROOT, "users")):
            for pattern in ("*.tmp", ".*.tmp", "*/*.tmp", "*/*/*.tmp"):
                for path in glob.glob(os.path.join(root, pattern)):
                    try:
                        if now - os.path.getmtime(path) < 60:
                            continue
                        freed += os.path.getsize(path)
                        os.remove(path)
                        removed += 1
                    except OSError:
                        pass
        cleared = 0
        with self.bot.mgr.lock:
            for key, job in list(self.bot.mgr.jobs.items()):
                if not job.running:
                    self.bot.mgr.jobs.pop(key, None)
                    cleared += 1
        bot_audit.log(self.admin, "clean", before="%d ملف" % removed, after="اتنظّف")
        return self.bot.tg.send_message(
            chat_id,
            "🧹 <b>اتنظّف</b>\nملفات: %d (%.0f كيلوبايت)\nعمليات منتهية اتشالت من القائمة: %d\n"
            "البنوك وملفات <code>.bak</code> ما اتلمستش." % (removed, freed / 1024.0, cleared),
            parse_mode="HTML", reply_markup=self.kb_files())

    def banks_text(self):
        lines = ["🗄️ <b>بنوك الإجابات</b>"]
        rows = []
        for uid in (bot_store.load_allow().get("ids") or [])[:8]:
            path = bot_store.user_bank(uid)
            n = 0
            if os.path.exists(path):
                try:
                    import json
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    n = sum(len(v) for v in data.values()) if isinstance(data, dict) else 0
                except Exception:
                    n = -1
            lines.append("• <code>%s</code>: %s إجابة" % (uid, "تالف" if n < 0 else n))
            rows.append([{"text": "🗑 امسح بنك %s" % uid,
                          "callback_data": "adm:clearbank:%s" % uid}])
        if not rows:
            lines.append("مفيش مستخدمين.")
        rows.append([{"text": "🔙 رجوع", "callback_data": "adm:files"}])
        return {"inline_keyboard": rows[:10]}, "\n".join(lines)

    def _clear_bank(self, chat_id, arg, confirm):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.")
        if not confirm:
            return self.bot.tg.send_message(
                chat_id,
                "⚠️ هتمسح بنك إجابات المستخدم <code>%s</code> بالكامل. "
                "ده مش هيتمسح لوحده — أكد:" % target,
                parse_mode="HTML",
                reply_markup={"inline_keyboard": [
                    [{"text": "🗑 أيوه امسح", "callback_data": "adm:clearbank_yes:%s" % target}],
                    [{"text": "🔙 إلغاء", "callback_data": "adm:files"}]]})
        path = bot_store.user_bank(target)
        removed = 0
        for p in (path, path + ".bak"):
            try:
                if os.path.exists(p):
                    os.remove(p)
                    removed += 1
            except OSError:
                pass
        bot_audit.log(self.admin, "clearbank", target=target, before="فيه إجابات",
                      after="اتمسح", note="%d ملف" % removed)
        return self.bot.tg.send_message(
            chat_id, "🗑 <b>اتمسح بنك %s</b> (%d ملف)." % (target, removed),
            parse_mode="HTML", reply_markup=self.kb_files())

    # -------------------------------------------------------------- المستخدمون
    def _all_uids(self):
        allow = bot_store.load_allow()
        ids = []
        for u in (allow.get("ids") or []):
            try:
                u = int(u)
            except (TypeError, ValueError):
                continue
            if u not in ids:
                ids.append(u)
        for uid in (bot_store.all_users() or {}).keys():
            try:
                u = int(uid)
            except (TypeError, ValueError):
                continue
            if u not in ids:
                ids.append(u)
        return ids

    def _blocked(self, uid):
        try:
            return int(uid) not in [int(u) for u in (bot_store.load_allow().get("ids") or [])]
        except (TypeError, ValueError):
            return True

    def _count(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return 0
        if isinstance(data, dict):
            total = 0
            for v in data.values():
                if isinstance(v, list):
                    total += len(v)
            return total
        if isinstance(data, list):
            return len(data)
        return 0

    def _pct_of(self, uid):
        """النسبة: من العملية الشغالة لو فيه، وإلا من آخر عملية مسجّلة."""
        job = self.bot.mgr.get(int(uid))
        if job is not None:
            return job.stats()["pct"], "شغال دلوقتي — %s" % job.subject["label"]
        rs = bot_problems.runs(uid=int(uid), limit=1)
        if not rs:
            return None, "مفيش عمليات مسجّلة"
        r = rs[0]
        ch = r.get("chapters") or []
        total = len(ch)
        done = sum(1 for c in ch if c.get("status") in ("written", "skipped"))
        pct = int(round(100.0 * done / total)) if total else 0
        return pct, "آخر عملية: %s (%s)" % (r.get("subject") or "-", r.get("state") or "-")

    def users_text(self, page=0):
        uids = self._all_uids()
        page = max(0, int(page or 0))
        pages = max(1, (len(uids) + 7) // 8)
        page = min(page, pages - 1)
        lines = ["👤 <b>المستخدمون</b> — %d (صفحة %d من %d)" % (len(uids), page + 1, pages)]
        for uid in uids[page * 8:(page + 1) * 8]:
            pct, how = self._pct_of(uid)
            rec = bot_store.get_user(uid)
            lines.append("• <code>%s</code> — %s — %s%s"
                         % (uid, rec.get("subject") or "-",
                            ("%d%%" % pct) if pct is not None else "-",
                            " — ⛔ محظور" if self._blocked(uid) else ""))
        if not uids:
            lines.append("مفيش مستخدمين.")
        lines.append("")
        lines.append("اختار مستخدم تشوف كل حاجة عنه وتتحكم فيها.")
        return "\n".join(lines)

    def kb_users(self, page=0):
        uids = self._all_uids()
        page = max(0, int(page or 0))
        pages = max(1, (len(uids) + 7) // 8)
        page = min(page, pages - 1)
        rows = []
        for uid in uids[page * 8:(page + 1) * 8]:
            pct, _how = self._pct_of(uid)
            rows.append([{"text": "👤 %s — %s" % (uid, ("%d%%" % pct) if pct is not None else "-"),
                          "callback_data": "adm:u:%s" % uid}])
        nav = []
        if page > 0:
            nav.append({"text": "◀ السابق", "callback_data": "adm:users:%d" % (page - 1)})
        if page + 1 < pages:
            nav.append({"text": "التالي ▶", "callback_data": "adm:users:%d" % (page + 1)})
        if nav:
            rows.append(nav)
        rows.append([{"text": "📝 سجل الإدارة", "callback_data": "adm:audit"}])
        rows.append([{"text": "🔙 رجوع", "callback_data": "adm:home"}])
        return {"inline_keyboard": rows}

    def user_text(self, uid):
        uid = int(uid)
        rec = bot_store.get_user(uid)
        job = self.bot.mgr.get(uid)
        pct, how = self._pct_of(uid)
        pos = self.bot.mgr.position(uid)
        if job is not None:
            subject = job.subject["label"]
        else:
            subject = rec.get("subject") or "-"
        if pos is None:
            queue = "مش في الطابور"
        elif pos == 0:
            queue = "شغال دلوقتي"
        else:
            queue = "في الانتظار — رقم %d" % pos
        banks = []
        for name, label in (("qureo_answers.json", "Qureo"),
                            ("spx_api_bank.json", "الثقافة المالية"),
                            ("spx_game_results.json", "لعبة الأسهم")):
            banks.append("%s: %d" % (label, self._count(bot_store.user_bank(uid, name))))
        return ("👤 <b>المستخدم <code>%s</code></b>\n"
                "الحالة: %s\n"
                "المادة: %s\n"
                "النسبة: %s\n"
                "الطابور: %s\n"
                "المسار المختار: %s\n"
                "البنوك: %s\n"
                "آخر عملية: %s"
                % (uid, "⛔ محظور" if self._blocked(uid) else "✅ مسموح",
                   _esc(subject), ("%d%%" % pct) if pct is not None else "-",
                   _esc(queue),
                   _esc(rec.get("course_name") or rec.get("course_id") or "-"),
                   _esc(" · ".join(banks)), _esc(how)))

    def kb_user(self, uid):
        uid = int(uid)
        running = self.bot.mgr.get(uid) is not None
        rows = []
        if running:
            rows.append([{"text": "⏹ وقف شغله", "callback_data": "adm:ustop:%s" % uid}])
        else:
            rows.append([{"text": "▶️ شغّله", "callback_data": "adm:uresume:%s" % uid}])
        if self._blocked(uid):
            rows.append([{"text": "✅ اسمح له", "callback_data": "adm:uunban:%s" % uid}])
        else:
            rows.append([{"text": "🚫 احظره", "callback_data": "adm:uban:%s" % uid}])
        rows.append([{"text": "🗑 امسح بياناته", "callback_data": "adm:uwipe:%s" % uid}])
        rows.append([{"text": "📜 سجل عملياته", "callback_data": "adm:uhist:%s" % uid}])
        rows.append([{"text": "🔙 كل المستخدمين", "callback_data": "adm:users"}])
        return {"inline_keyboard": rows}

    def _user_card(self, chat_id, arg):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.",
                                            reply_markup=self.kb_users())
        return self.bot.tg.send_message(chat_id, self.user_text(target), parse_mode="HTML",
                                        reply_markup=self.kb_user(target))

    def user_history_text(self, uid):
        uid = int(uid)
        rs = bot_problems.runs(uid=uid, limit=10)
        lines = ["📜 <b>سجل عمليات <code>%s</code></b>" % uid]
        if not rs:
            lines.append("مفيش عمليات مسجّلة.")
        for r in rs:
            ch = r.get("chapters") or []
            total = len(ch)
            done = sum(1 for c in ch if c.get("status") in ("written", "skipped"))
            when = time.strftime("%d/%m %H:%M", time.localtime(float(r.get("ts") or 0)))
            lines.append("• %s — %s — %s — فصول %d/%d — فشل %d"
                         % (when, _esc(r.get("subject") or "-"), _esc(r.get("state") or "-"),
                            done, total, len(r.get("failed") or [])))
        acts = bot_audit.entries_for(uid, limit=5)
        if acts:
            lines.append("")
            lines.append("🛠 <b>آخر حركات المالك عليه</b>")
            for e in acts:
                lines.append("• %s — %s"
                             % (time.strftime("%d/%m %H:%M", time.localtime(float(e.get("ts") or 0))),
                                _esc(bot_audit.label(e.get("action")))))
        return "\n".join(lines)

    def _wipe_user(self, chat_id, arg, confirm):
        try:
            target = int(arg)
        except (TypeError, ValueError):
            return self.bot.tg.send_message(chat_id, "معرّف غير صحيح.")
        if not confirm:
            return self.bot.tg.send_message(
                chat_id,
                "⚠️ هتمسح <b>كل بيانات المستخدم <code>%s</code></b>: بنك إجابات Qureo، "
                "بنك الثقافة المالية، نتائج اللعبة، واختيار المسار.\n"
                "الكود والباسورد المحفوظين مش هيتمسحوا (محتاجين لـ /resume).\n"
                "ده مش بيترجع — أكد:" % target,
                parse_mode="HTML",
                reply_markup={"inline_keyboard": [
                    [{"text": "🗑 أيوه امسح", "callback_data": "adm:uwipe_yes:%s" % target}],
                    [{"text": "🔙 إلغاء", "callback_data": "adm:u:%s" % target}]]})
        if self.bot.mgr.get(target) is not None:
            return self.bot.tg.send_message(
                chat_id, "المستخدم شغال دلوقتي — أوقفه الأول وبعدين امسح بياناته.",
                reply_markup=self.kb_user(target))
        removed = 0
        for name in ("qureo_answers.json", "spx_api_bank.json", "spx_game_results.json"):
            base = bot_store.user_bank(target, name)
            for p in (base, base + ".bak", base + ".lock"):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                        removed += 1
                except OSError:
                    pass
        bot_store.set_user(target, course_id="", course_name="")
        bot_audit.log(self.admin, "wipe", target=target, before="فيه بيانات",
                      after="اتمسح (%d ملف)" % removed)
        return self.bot.tg.send_message(
            chat_id, "🗑 <b>اتمسحت بيانات %s</b> — %d ملف، والاختيار اتصفّر."
                     % (target, removed),
            parse_mode="HTML", reply_markup=self.kb_user(target))

    # -------------------------------------------------------------- سجل الإدارة
    def audit_text(self):
        items = bot_audit.entries(20)
        lines = ["📝 <b>سجل الإدارة</b> — آخر %d حركة" % len(items)]
        if not items:
            lines.append("مفيش حركات مسجّلة.")
        for e in items:
            when = time.strftime("%d/%m %H:%M", time.localtime(float(e.get("ts") or 0)))
            change = ""
            if e.get("before") is not None or e.get("after") is not None:
                change = " — %s → %s" % (_esc(e.get("before")), _esc(e.get("after")))
            target = (" · على <code>%s</code>" % _esc(e.get("target"))) if e.get("target") else ""
            note = (" · %s" % _esc(e.get("note"))) if e.get("note") else ""
            lines.append("• %s · <b>%s</b>%s%s%s · بواسطة <code>%s</code>"
                         % (when, _esc(bot_audit.label(e.get("action"))), target, change,
                            note, _esc(e.get("admin"))))
        return "\n".join(lines)

    def kb_audit(self):
        return {"inline_keyboard": [
            [{"text": "🔄 تحديث", "callback_data": "adm:audit"}],
            [{"text": "🔙 رجوع", "callback_data": "adm:home"}]]}

    # -------------------------------------------------------------- إحصائيات
    def record(self, job):
        try:
            st = bot_store.load_stats()
            st["runs"] = int(st.get("runs") or 0) + 1
            st["seconds"] = int(st.get("seconds") or 0) + int(job.elapsed())
            st["failed"] = int(st.get("failed") or 0) + len(self.bot._failed_items(job))
            bot_store.save_stats(st)
        except Exception:
            pass
