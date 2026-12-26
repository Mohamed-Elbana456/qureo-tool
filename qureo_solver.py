import base64
import http.cookiejar
import unicodedata
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

try:
    from playwright.sync_api import sync_playwright
    _HAS_PLAYWRIGHT = True
except Exception:  # بيئات بدون Playwright (مثل Termux على الأندرويد) — نشتغل بجلسة urllib
    sync_playwright = None
    _HAS_PLAYWRIGHT = False

if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

PORTAL_URL = "https://me-portal.qureo.education/login"
PORTAL_HOME = "https://me-portal.qureo.education/"
BASE = "https://me-tp.qureo.education"
# دخول مباشر لمنصة me-tp بنفس بيانات بوابة المدرسة (أسرع بكتير — من غير بوابة)
TP_LOGIN = BASE + "/oauth2/password-login"
JSON_HEADERS = {"Content-Type": "application/json"}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import datastore  # كتابة/قراءة آمنة لملفات البيانات (ذرّية + قفل + نسخة احتياطية)

# بنك الإجابات: على Termux بيتحفظ في مجلد خاص (مش /sdcard) لأن التخزين
# المشترك على أندرويد مش ذرّي — وده اللي كان بيخلّي الملف يتقطع.
ANSWER_FILE = datastore.data_path(SCRIPT_DIR, "qureo_answers.json")
# خط أساس المسارات اللي اشتغلت قبل كده — أي 404/405 عليها بعد كده = المسار اتغير
DRIFT_FILE = os.path.join(os.path.dirname(ANSWER_FILE), "api_baseline.json")


def _clean_url(url):
    """رابط نضيف قبل ما يتبعت: // جوه المسار بتتحوّل لشرطة واحدة.

    مثال: https://me-tp.qureo.education/api/study//courses/javascript
        →  https://me-tp.qureo.education/api/study/courses/javascript
    """
    u = str(url or "")
    m = re.match(r"^(https?://)(.*)$", u, re.I)
    if not m:
        return u
    return m.group(1) + re.sub(r"/{2,}", "/", m.group(2))


class LoginError(RuntimeError):
    """بيانات الدخول نفسها غلط (مش مشكلة شبكة/حظر) — لا داعي للتحويل لمتصفح."""
    pass


class _HttpSession:
    """يغلّف جلسة Playwright API (من غير متصفح) ويعيد واجهة context.request المألوفة."""
    def __init__(self, api):
        self.request = api
        self._api = api

    def __getattr__(self, name):
        return getattr(self._api, name)


class _HttpResp:
    """استجابة بسيطة من طبقة urllib — بنفس شكل استجابة Playwright (status + json())."""
    def __init__(self, status, data, raw=None):
        self.status = status
        self.data = data
        self.raw = raw
        self._handled = True

    def json(self):
        if self.data is None:
            raise ValueError("لا توجد بيانات JSON")
        return self.data

    def text(self):
        if self.raw is not None:
            return str(self.raw)
        import json as _json
        try:
            return _json.dumps(self.data, ensure_ascii=False) if self.data is not None else ""
        except Exception:
            return ""

    def __repr__(self):
        return f"<_HttpResp {self.status}>"


class _UrllibRequest:
    """واجهة request مطابقة لجلسة Playwright لكن مبنية على urllib (بدون متصفح)."""

    def __init__(self, session):
        self._session = session

    def get(self, url, headers=None, **kwargs):
        return self._session.fetch("GET", url, None, headers)

    def post(self, url, data=None, headers=None, **kwargs):
        return self._session.fetch("POST", url, data, headers)

    def put(self, url, data=None, headers=None, **kwargs):
        return self._session.fetch("PUT", url, data, headers)


class _UrllibSession:
    """جلسة HTTP خالصة (urllib) تحلّ مكان جلسة Playwright — بدون متصفح ولا مكتبات خارجية.

    توفّر نفس الواجهة المستخدمة في الكود: context.request.get/post/put،
    وcontext.storage_state()، وcontext.dispose().
    """

    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.opener.addheaders = [("User-Agent", self.UA), ("Accept", "application/json")]
        self.request = _UrllibRequest(self)

    def _full(self, url):
        url = str(url or "")
        return url if url.startswith("http") else BASE + url

    def fetch(self, method, url, data=None, headers=None):
        body = None
        if data is not None and method != "GET":
            body = data.encode("utf-8") if isinstance(data, str) else data
        req = urllib.request.Request(self._full(url), data=body, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with self.opener.open(req, timeout=30) as r:
                raw = r.read()
                try:
                    parsed = json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    parsed = None
                return _HttpResp(r.status, parsed)
        except urllib.error.HTTPError as e:
            raw = ""
            try:
                raw = e.read().decode("utf-8", "replace")
            except Exception:
                raw = ""
            data = None
            if raw:
                try:
                    data = json.loads(raw)
                except Exception:
                    data = None
            return _HttpResp(e.code, data, raw=raw)
        except Exception:
            return _HttpResp(0, None)

    def storage_state(self):
        cookies = []
        for c in self.jar:
            cookies.append({
                "name": c.name, "value": c.value,
                "domain": c.domain, "path": c.path, "secure": c.secure,
            })
        return {"cookies": cookies}

    def dispose(self):
        pass


# عدد المحاولات — البوت بيغيّرها من لوحة التحكم، والقيم دي الافتراضية
MAX_CHAPTER_ATTEMPTS = 10     # كام محاولة للفصل الواحد
MAX_QUESTION_RETRIES = 5      # كام إعادة لسؤال واحد (رفض أو عدم تطابق)
ATTEMPT_BASE_DELAY = 0.8      # ثواني بين المحاولات (بتزيد شوية كل مرة)
AUTO_RETRY_ROUNDS = 3         # جولات إعادة الفصول الفاشلة أوتوماتيك في آخر التشغيل
RETRY_ROUND_DELAY = 2.0       # ثواني انتظار بين الجولات (بتزيد كل جولة)

# خطّاف المشاكل: البوت بيحطه عشان يسجّل كل رفض من المنصة وكل فصل فشل
PROBLEM = None   # دالة(entry) — البوت بيسجلها في سجل المشاكل ويبلّغ المالك


def emit_problem(kind, reason="", **fields):
    """تسجيل مشكلة واحدة (سؤال مرفوض / فصل فشل / فصل اتصلح) — من غير تعطيل الحل."""
    entry = {"kind": str(kind), "reason": str(reason or "")[:400]}
    entry.update(fields)
    if PROBLEM:
        try:
            PROBLEM(entry)
        except Exception:
            pass
    return entry


def _resp_text(resp):
    """نص رد المنصة كما هو (سبب الرفض الحرفي) — بيتقصّ عند 300 حرف."""
    if resp is None:
        return ""
    try:
        text = getattr(resp, "text", "")
        text = text() if callable(text) else text
        return str(text or "").strip()[:300]
    except Exception:
        return ""

STUDENT_ID = ""
PASSWORD = ""
COURSES = ["Python", "JavaScript"]

# خطّافات اختيارية تستخدمها الواجهة: التقدّم + طلب الإيقاف
PROGRESS = None      # دالة(course, done, total, label)
SHOULD_STOP = None   # دالة() -> bool


def probe_courses(student_id, password, lang=None, use_playwright=False):
    """تسجيل دخول مرة واحدة (من غير حل) وقراءة مسارات الحساب زي ما المنصة رجّعتها.

    بيرجّع {"courses": [...], "profile": {...}, "error": ""} — مفيش أي تفسير،
    اللي المنصة بترجّعه هو اللي بيتعرض.
    """
    s = None
    try:
        s = QureoSolver(turbo=not use_playwright, lang=lang)
        s.start()
        s.login(student_id, password)
        courses = s.available_courses()
        profile = {}
        try:
            data = s._student_courses()
            entries = s._course_entries_from(data)
            if entries:
                profile = entries[0]
        except Exception:
            profile = {}
        try:
            s._capture_account(profile)
        except Exception:
            pass
        return {"courses": courses, "profile": profile if isinstance(profile, dict) else {},
                "error": ""}
    except Exception as e:
        return {"courses": [], "profile": {}, "error": "%s: %s" % (type(e).__name__, e)}
    finally:
        if s is not None:
            for nm in ("dispose", "close"):
                fn = getattr(s, nm, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass


def _log(message):
    """رسالة تشغيلية واحدة — بتظهر في سجل الحساب (السيرفر بيوجّه print)."""
    try:
        print(str(message), flush=True)
    except Exception:
        pass


def emit_progress(course, done, total, label=""):
    if PROGRESS:
        try:
            PROGRESS(course, done, total, label)
        except Exception:
            pass


def stop_requested():
    if SHOULD_STOP:
        try:
            return bool(SHOULD_STOP())
        except Exception:
            return False
    return False


class CourseChoiceNeeded(RuntimeError):
    """الحساب فيه أكتر من مسار مطابق — لازم المستخدم يختار (مفيش تخمين)."""

    def __init__(self, name, courses):
        self.name = name
        self.courses = courses or []
        lines = []
        for e in self.courses:
            lines.append("• %s — %s (%s)" % (e.get("name") or e.get("course_code") or "؟",
                                             e.get("course_code") or e.get("content_id") or "؟",
                                             e.get("lang") or "؟"))
        super().__init__("فيه أكتر من مسار %s في حسابك — اختار واحد:\n%s"
                         % (name, "\n".join(lines)))


class CourseMismatch(RuntimeError):
    """المسار اللي المستخدم اختاره مش موجود في حساب الكود — ممنوع نحل حاجة.

    الرسالة بتسمّي الطرفين من بيانات المنصة نفسها: اللي الحساب مسجل عليه
    فعلًا، واللي المستخدم اختاره.
    """

    def __init__(self, chosen, courses, actual=""):
        self.chosen = str(chosen or "").strip() or "(مش محدد)"
        self.courses = [c for c in (courses or []) if isinstance(c, dict)]
        self.actual = str(actual or "")
        have = "، ".join(
            "%s (%s)" % (e.get("name") or e.get("course_code") or "؟",
                         e.get("course_code") or e.get("content_id") or "؟")
            for e in self.courses) or "مفيش أي مسار في الحساب"
        if self.actual:
            msg = ("⛔ المنصة فتحت مسار %s — انت اخترت %s.\n"
                   "مش هحل حاجة قبل ما المسار يطابق اختيارك." % (self.actual, self.chosen))
        else:
            msg = ("⛔ الكود ده بتاع %s — انت اخترت %s.\n"
                   "مش هبدأ حل قبل ما المسار يطابق اختيارك." % (have, self.chosen))
        super().__init__(msg)


class QureoSolver:
    def __init__(self, headless=False, courses=None, turbo=False, lang=None, answer_file=None):
        self.headless = headless
        self.courses = courses or COURSES
        self.turbo = bool(turbo)  # وضع السرعة القصوى: جلسة HTTP من غير متصفح
        # لغة المحتوى المطلوبة (ar / en) — تُستخدم في الخيار الثاني لاختيار
        # مسار JavaScript العربي أو الإنجليزي بدقة حتى لو الحساب فيه الاثنان.
        self.lang = str(lang or "").strip().lower()
        # مسار بنك الإجابات: افتراضيًا نفس البنك القديم (لا نلمس بياناته)،
        # ويمكن تمرير ملف منفصل لأي خيار جديد.
        self.answer_file = os.path.abspath(answer_file) if answer_file else ANSWER_FILE
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        self.answers = self._load_answers()
        self.current_course = ""
        self._opener_cache = None
        self._turbo_courses = set()
        self._course_code = ""
        self._section_id = None
        # اختيار صريح لمسار معيّن (content_id) — بيتحدد لما الحساب فيه أكتر من
        # مسار مطابق، وممنوع البوت يخمّن في الحالة دي
        self.content_id = ""
        self.chosen_label = ""       # اسم المسار اللي المستخدم اختاره (لرسالة الرفض)
        self.chosen_course = {}      # المسار اللي اتختار + سبب الاختيار
        self.choice_reason = ""
        # RLock: الحفظ بينده نفسه من داخل _save_key (قفل واحد قابل لإعادة الدخول)
        self._bank_lock = threading.RLock()  # يحمي كتابة البنك عند حل الفصول بالتوازي
        self._parallel = False  # يُفعَّل فقط أثناء حل الفصول بالتوازي في وضع السرعة
        self._drift_seen = set()     # مسارات اتبلّغ عنها إنها اتغيرت (مرة لكل تشغيل)
        self._last_reject_reason = ""  # آخر سبب رفض من المنصة (لرسالة الفصل الفاشل)
        self.current_chapter = {}    # سياق الفصل الحالي (لرسائل المشاكل)
        self._last_attempts = 0      # كام محاولة خدها آخر فصل
        self._in_retry = False       # إحنا جوه جولة إعادة فصول فاشلة
        self._retry_was_done = False  # الفصل اللي بنعيده كان محسوب خلص
        self._last_skip_reason = ""  # سبب تخطّي آخر فصل (بيظهر في تقرير الفصول)
        self._last_written = 0       # عدد الإجابات اللي اتكتبت في آخر فصل
        self._last_failed = False    # آخر فصل فشل (مش بيتحسب في نسبة الإنجاز)
        self.chapter_report = []     # ملخص كل فصل (للبوت/الواجهة)
        # عدّادات النسبة المئوية (للتقدّم والملخص)
        self.chapters_total = 0      # عدد فصول القسم
        self.chapters_done = 0       # كام فصل اتخلص
        self.answers_written = 0     # كام إجابة اتكتبت فعلاً في البنك
        self.questions_available = 0  # مجموع أسئلة الفصول (المتاح)
        # إحصاءات لكل مادة على حدة (النسبة بتتحسب لكل مادة مش للكل)
        self.subject_stats = {}
        self.current_subject = ""
        # حقول الحساب زي ما المنصة رجّعتها بالحرف (بدون تفسير) — بتتطبع في اللوج
        # وبتظهر في أول سطر من رسالة التقدّم وفي الملخص
        self.account_info = {}

    # ---------------------------------------------------------- كشف تغيّر المسار
    def _route_key(self, method, path):
        """مفتاح المسار من غير أرقام (المعرّفات بتتغير لكل طالب)."""
        norm = re.sub(r"/\d+", "/{id}", str(path or ""))
        return "%s %s" % (str(method or "GET").upper(), norm)

    def _load_baseline(self):
        data = datastore.read_json(DRIFT_FILE, {})
        return data if isinstance(data, dict) else {}

    def _note_route(self, method, path, status):
        """تسجيل مسار اشتغل، وتنبيه لو مسار معروف بقى 404/405."""
        if getattr(self, "_suppress_drift", False):
            return          # نداءات مساعدة (زي قراءة أسماء المسارات) مش جزء من الحل
        try:
            status = int(status or 0)
            key = self._route_key(method, path)
            if status in (200, 201, 204):
                base = self._load_baseline()
                if key not in base:
                    base[key] = {"first_ok": time.time()}
                    datastore.write_json(DRIFT_FILE, base)
                return True
            if status in (404, 405) and key in self._load_baseline() \
                    and key not in self._drift_seen:
                self._drift_seen.add(key)
                msg = ("⚠️ المسار اتغير: %s رجع %s — كان شغال قبل كده. "
                       "يمكن المنصة عدّلت الـ API." % (key, status))
                _log(msg)
                fields = dict(self._chapter_fields())
                fields.update({"route": key, "status": status})
                emit_problem("platform_drift", msg, **fields)
            return False
        except Exception:
            return False

    def _check_shape(self, route, obj, required):
        """الرد فيه الحقول المتوقعة؟ لو ناقص = شكل الرد اتغير."""
        missing = []
        for key in required:
            if not isinstance(obj, dict) or key not in obj:
                missing.append(key)
        if not missing:
            return True
        msg = "⚠️ المسار اتغير: %s رجع رد ناقص (%s)" % (route, "، ".join(missing))
        _log(msg)
        if route not in self._drift_seen:
            self._drift_seen.add(route)
            fields = dict(self._chapter_fields())
            fields.update({"route": route, "status": 0})
            emit_problem("platform_drift", msg, **fields)
        return False

    def dispose(self):
        """يقفل الجلسة/المتصفح ويرمي الكوكيز — البوت بيناديها بعد كل تشغيل."""
        try:
            if self.browser is not None:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.context is not None:
                self.context.dispose()
        except Exception:
            pass
        try:
            if self.playwright is not None:
                self.playwright.stop()
        except Exception:
            pass
        for attr in ("browser", "context", "playwright", "page", "_opener_cache"):
            try:
                setattr(self, attr, None)
            except Exception:
                pass
        try:
            self.jar = {}
        except Exception:
            pass
        return True

    def _chapter_fields(self):
        """بيانات الفصل الحالي اللي بتتربط بأي مشكلة (للّوحة والتقرير)."""
        ch = self.current_chapter or {}
        return {"subject": self.current_course,
                "chapter_seq": ch.get("seq"), "chapter_id": ch.get("id"),
                "chapter_name": ch.get("name", "")}

    def _subject_stat(self):
        st = self.subject_stats.get(self.current_subject)
        if st is None:
            st = {"chapters_total": 0, "chapters_done": 0,
                  "answers_written": 0, "questions_available": 0}
            self.subject_stats[self.current_subject] = st
        return st

    def _add_written(self, n):
        """تسجيل إجابات اتكتبت فعلاً (للكل وللمادة الحالية)."""
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            return
        if n <= 0:
            return
        self.answers_written += n
        self._subject_stat()["answers_written"] += n

    # ------------------------------------------------------------------ setup
    def start(self):
        if self.turbo or not _HAS_PLAYWRIGHT:
            # وضع السرعة القصوى: كل الشغل طلبات API من غير متصفح — تشغيل فوري
            # (ولو Playwright غير متاح أصلًا — زي Termux — نستخدم جلسة urllib)
            print("🚀 وضع السرعة القصوى: جلسة HTTP سريعة (بدون متصفح)...", flush=True)
            self.turbo = True
            self.context = _UrllibSession()
            self.page = None
            return
        self.playwright = sync_playwright().start()
        print("🚀 جاري تشغيل المتصفح...", flush=True)
        self._launch_browser()

    def _launch_browser(self):
        """يشغّل متصفحًا مثبّتًا على الجهاز (Chrome ثم Edge ثم Chromium المدمج)."""
        if not _HAS_PLAYWRIGHT:
            raise RuntimeError("تشغيل المتصفح غير متاح في هذه البيئة (Playwright غير مثبّت).")
        # لو إحنا في الوضع السريع واتحوّلنا للمتصفح: نتخلّص من جلسة HTTP أولاً
        if self.context is not None and self.browser is None:
            try:
                self.context.dispose()
            except Exception:
                pass
        # وضع السرعة لا يشغّل Playwright أصلًا — لازم نبدأه هنا قبل أي محاولة
        # تحويل للمتصفح، وإلا كان التحويل بيفشل دايمًا.
        if self.playwright is None:
            self.playwright = sync_playwright().start()
        last_err = None
        for channel in ("chrome", "msedge", None):
            try:
                if channel:
                    self.browser = self.playwright.chromium.launch(
                        headless=self.headless, channel=channel
                    )
                else:
                    self.browser = self.playwright.chromium.launch(headless=self.headless)
                break
            except Exception as e:
                last_err = e
        if self.browser is None:
            raise RuntimeError(
                "تعذّر تشغيل المتصفح — تأكد من تثبيت Google Chrome أو Microsoft Edge "
                "(أو شغّل drive.bat لتنزيل Chromium)."
            ) from last_err
        self.context = self.browser.new_context(viewport={"width": 1280, "height": 800})
        self.page = self.context.new_page()

    def login(self, student_id=None, password=None):
        """تسجيل الدخول تلقائيًا بالبيانات المُمرَّرة (أو الافتراضية)."""
        student_id = student_id or STUDENT_ID
        password = password or PASSWORD
        if not student_id or not password:
            raise RuntimeError("لازم تدخل اسم المستخدم وكلمة المرور.")
        if self.turbo:
            self._turbo_login(student_id, password)
            print("✅ تم تسجيل الدخول.", flush=True)
            return
        self._native_login(student_id, password)

    def _native_login(self, student_id, password):
        """دخول عادي عبر صفحات البوابة (بيستخدم في الوضع العادي أو بعد التحويل للمتصفح)."""
        print("🔑 جاري تسجيل الدخول تلقائيًا...", flush=True)
        self.page.goto(PORTAL_URL, wait_until="domcontentloaded")
        # صفحة البوابة تطلب أولاً اختيار نوع الحساب لإظهار حقول الدخول
        self.page.locator(".portal-selection-button-secondary").first.click()
        self.page.wait_for_selector("#student_id", timeout=30000)
        self.page.fill("#student_id", student_id)
        self.page.fill("#password", password)
        self.page.locator("button.login-button").first.click()

        # نتحقق من النجاح باختفاء نموذج الدخول (الموقع مش بيغيّر الرابط بعد الدخول)
        try:
            self.page.wait_for_selector("#student_id", state="detached", timeout=30000)
        except Exception:
            raise RuntimeError("فشل تسجيل الدخول — تأكد من اسم المستخدم وكلمة المرور.")
        time.sleep(0.4)
        print("✅ تم تسجيل الدخول.", flush=True)

    def _turbo_login(self, student_id, password):
        """دخول سريع مباشرة لمنصة me-tp (نفس بيانات بوابة المدرسة — من غير متصفح)."""
        try:
            r = self.context.request.post(
                TP_LOGIN,
                headers={"Content-Type": "application/json"},
                data=json.dumps({"student_id": student_id, "password": password}),
            )
        except Exception:
            r = None
        if r is None or r.status not in (200, 201, 204, 302):
            if r is not None and r.status in (400, 401, 422):
                # بيانات غلط — التحويل لمتصفح مش هيفيد وهيكلّف وقت
                raise LoginError("فشل تسجيل الدخول — تحقق من الكود وكلمة المرور.")
            raise RuntimeError("فشل تسجيل الدخول السريع — تحقق من الكود وكلمة المرور (أو جرّب الوضع العادي).")
        # التأكد إن التوكينات فعلاً اتسجّلت وكوكي الهوية وصل
        if not self._id_token():
            raise RuntimeError("تعذّر تأكيد جلسة المنصة السريعة — جرّب الوضع العادي.")

    def _id_token(self):
        """يفكّ كوكيegy_student_id_token ويعيد محتوى الـ JWT (متاح للقراءة والتوجيه)."""
        try:
            cookies = (self.context.storage_state() or {}).get("cookies") or []
        except Exception:
            return {}
        for c in cookies:
            if c.get("name") == "egy_student_id_token":
                parts = str(c.get("value") or "").split(".")
                if len(parts) >= 2:
                    pad = parts[1] + "=" * (-len(parts[1]) % 4)
                    try:
                        raw = base64.urlsafe_b64decode(pad).decode("utf-8", "replace")
                        return json.loads(raw)
                    except Exception:
                        return {}
        return {}

    def available_courses(self):
        """قايمة المسارات اللي الحساب شايفها — زي ما هي في id_token، بكل حقولها.

        بترجّع لكل مسار: course_code و content_id واللغة، وأي حقل تاني جاي في
        الرد زي ما هو (مش بنفسّره)، واسم من /api/study/courses/{code} لو متاح.
        """
        payload = self._id_token() or {}
        courses = payload.get("available_courses") or []
        out = []
        for e in courses:
            if not isinstance(e, dict):
                continue
            item = dict(e)
            item["course_code"] = str(e.get("course_code") or "")
            item["content_id"] = str(e.get("content_id") or "")
            item["lang"] = str(e.get("course_lang_code") or "")
            own = ""
            for key in ("course_name", "name", "title", "course_title"):
                if e.get(key):
                    own = str(e.get(key))
                    break
            item["name"] = (own or self._course_name_from_courses(item["course_code"])
                            or self._course_name_for(item["course_code"])
                            or item["course_code"] or item["content_id"])
            out.append(item)
        return out

    def _course_name_from_courses(self, code):
        """اسم المسار من رد /students/courses (نفس اللي التطبيق بيستخدمه)."""
        try:
            want = self._ids_of_entry({"course_code": code, "content_id": code})
            if not want:
                return ""
            for e in self._course_entries_from(self._student_courses()):
                if want & self._ids_of_entry(e):
                    for k in ("name", "course_name", "title", "course_title"):
                        if e.get(k):
                            return str(e.get(k))
        except Exception:
            pass
        return ""

    def _course_name_for(self, code):
        """اسم المسار من المنصة (زي ما هي)، ولو مش متاح نرجّع فاضي.

        النتيجة بتتحفظ لكل كود: النداء ده شكلي (اسم للعرض بس)، ومش محتاج
        يتكرر في نفس التشغيل — والمنصة بترجّع صفحة بدل JSON على المسار ده.
        """
        code = str(code or "").strip()
        if not code:
            return ""
        cache = getattr(self, "_course_names", None)
        if cache is None:
            cache = self._course_names = {}
        if code in cache:
            return cache[code]
        name = ""
        try:
            self._suppress_drift = True
            try:
                # قراءة اسم المسار نداء مساعد: أي فشل هنا مش خطأ في الحل،
                # وبنرجع لكود المسار زي ما هو بدل ما نزعّق في اللوج
                course = self.api_get_json(f"/api/study/courses/{code}", {},
                                           retries=0,
                                           quiet_nonjson=True,
                                           quiet={400, 403, 404, 405, 500, 502, 503}) or {}
            finally:
                self._suppress_drift = False
            if isinstance(course, dict):
                for key in ("name", "title", "course_name", "course_title"):
                    v = course.get(key)
                    if v:
                        name = str(v)
                        break
        except Exception:
            name = ""
        cache[code] = name
        return name

    def match_courses(self, name):
        """كل المسارات المطابقة لاسم مادة (مش أول واحد بس) — بعد فلتر اللغة."""
        norm = self._norm_name(name)
        lang = (self.lang or "").lower()
        hits = []
        for e in self.available_courses():
            cc = str(e.get("course_code") or "").lower()
            cid = str(e.get("content_id") or "").lower()
            elang = str(e.get("lang") or "").lower()
            if lang and elang != lang and not cid.endswith("_" + lang):
                continue
            if norm in ("python",) and ("python" in cc or "python" in cid):
                hits.append(e)
            elif norm in ("javascript", "js") and ("javascript" in cc or "javascript" in cid):
                hits.append(e)
            elif norm and (norm == cc or norm == cid):
                hits.append(e)
        # الأولوية: غير التجريبي ثم اللغة المطلوبة (أو العربي افتراضيًا)
        hits.sort(key=lambda e: (
            "trial" in str(e.get("course_code") or "").lower(),
            str(e.get("lang") or "") != (lang or "ar"),
        ))
        return hits

    def _pick_course(self, name):
        """يختار المسار: اختيار المستخدم، أو المسار الوحيد المطابق. مفيش تخمين.

        بيرجّع (content_id، السبب، بيانات المسار). لو المستخدم اختار مسار مش
        موجود في حساب الكود → CourseMismatch (مش بنكمل ومش بنطابق من الأول).
        """
        courses = self.available_courses()
        if self.content_id:
            for e in courses:
                if str(e.get("content_id") or "") == self.content_id:
                    return (self.content_id,
                            "اختيارك من قايمة حسابك (%s)"
                            % (e.get("name") or e.get("course_code") or self.content_id), e)
            raise CourseMismatch(self.chosen_label or self.content_id, courses)
        hits = self.match_courses(name)
        if len(hits) == 1:
            e = hits[0]
            return (str(e.get("content_id") or ""),
                    "المسار الوحيد المطابق في حسابك (%s)"
                    % (e.get("name") or e.get("course_code") or ""), e)
        if len(hits) > 1:
            raise CourseChoiceNeeded(name, hits)
        return "", "مفيش مسار مطابق", {}

    def _course_content_id(self, name):
        """يقابل اسم المادة المطلوب مع content_id المتاح في الحساب (من بيانات id_token).

        لو self.lang محدد (ar/en) نفلتر أولًا على لغة المحتوى، وبعدها نختار
        المسار المطابق. ده اللي يخلّي "الخيار الثاني" يفرّق بين JavaScript
        العربي والإنجليزي في نفس الحساب بدقة.
        """
        payload = self._id_token()
        courses = (payload or {}).get("available_courses") or []
        if not courses:
            return ""
        norm = self._norm_name(name)
        lang = (self.lang or "").lower()
        hits = []
        for e in courses:
            cc = str(e.get("course_code") or "").lower()
            cid = str(e.get("content_id") or "").lower()
            elang = str(e.get("course_lang_code") or "").lower()
            # فلترة اللغة إن طُلبت: إما course_lang_code أو لاحقة content_id
            if lang and elang != lang and not cid.endswith("_" + lang):
                continue
            if norm in ("python",) and ("python" in cc or "python" in cid):
                hits.append(e)
            elif norm in ("javascript", "js") and ("javascript" in cc or "javascript" in cid):
                hits.append(e)
            elif norm and (norm == cc or norm == cid):
                # فرع احتياطي صارم: تطابق كامل فقط — لا تطابق جزئي (حتى لا يلتبس "java" مع "javascript")
                hits.append(e)
        if not hits:
            return ""
        # الأولوية: غير التجريبي ثم اللغة المطلوبة (أو العربي افتراضيًا)
        hits.sort(key=lambda e: (
            "trial" in str(e.get("course_code") or "").lower(),
            str(e.get("course_lang_code") or "") != (lang or "ar"),
        ))
        return str(hits[0].get("content_id") or "")

    def _select_course(self, content_id):
        """يحدد المسار المطلوب في المنصة عبر زيارة /?content_id=... (يكتب كوكي الاختيار)."""
        r = self.context.request.get(BASE + "/?content_id=" + urllib.parse.quote(content_id))
        try:
            cookies = (self.context.storage_state() or {}).get("cookies") or []
        except Exception:
            cookies = []
        if not any(c.get("name") == "student_selected_content_id" for c in cookies):
            raise RuntimeError("تعذّر اختيار المسار في المنصة (جرّب الوضع العادي).")
        # مسار جديد = كعكات جديدة: نلغي كاش الـ opener المتوازي ونعيد بناؤه هنا (في الخيط الرئيسي)
        self._opener_cache = None
        self._turbo_opener()

    def enter_course(self, name):
        """اختيار مسار معيّن (سريع عبر API المنصة، أو عادي عبر صفحات البوابة)."""
        print(f"📥 جاري الدخول إلى مسار {name}...", flush=True)
        self._section_id = 0  # القسم خاص بالمسار — لازم يتعاد اكتشافه لكل مسار جديد
        self._course_code = ""
        if self.turbo:
            self._enter_course_fast(name)
            return
        self._enter_course_native(name)

    _SECRET_HINTS = ("token", "password", "passwd", "secret", "auth", "cookie")

    def _capture_account(self, me):
        """يحفظ ويطبع حقول الحساب زي ما المنصة رجّعتها بالحرف — من غير أي تفسير.

        الهدف: لو حد قال "دخلت كود تانية إعدادي وطلعلي أولى"، يبقى في اللوج
        والرسالة اللي المنصة نفسها رجّعته: اسم المسار، كود المسار، وأي حقل
        صف/مرحلة/سنة موجود في ردها.
        """
        me = me if isinstance(me, dict) else {}
        fields = {}
        for k, v in me.items():
            if not (isinstance(v, (str, int, float, bool)) or v is None):
                continue
            if any(h in str(k).lower() for h in self._SECRET_HINTS):
                continue          # أسرار مالهاش لازمة في اللوج
            fields[str(k)] = v
        try:
            courses = (self._id_token() or {}).get("available_courses") or []
        except Exception:
            courses = []
        courses = [dict(c) for c in courses if isinstance(c, dict)]
        stage = {k: v for k, v in fields.items()
                 if any(h in k.lower() for h in
                        ("stage", "grade", "year", "level", "section", "semester"))}
        name = ""
        try:
            name = self._me_course_meta(me)
        except Exception:
            name = ""
        self.chosen_course = {"content_id": self.content_id or "",
                              "reason": self.choice_reason or "",
                              "name": name or ""}
        self.account_info = {"course_name": name or "", "course_code": self._course_code or "",
                             "fields": fields, "stage_fields": stage,
                             "available_courses": courses,
                             "chosen": dict(self.chosen_course)}
        print("🧾 الحساب من المنصة — المسار اللي رجّعته: %s | course_code: %s"
              % (self.account_info["course_name"] or "(فاضي)",
                 self._course_code or "(فاضي)"), flush=True)
        print("🧾 كل حقول الحساب اللي رجّعتها المنصة: %s"
              % (", ".join("%s=%s" % (k, v) for k, v in fields.items()) or "(مفيش)"),
              flush=True)
        if stage:
            print("🧾 حقول الصف/المرحلة: %s"
                  % ", ".join("%s=%s" % (k, v) for k, v in stage.items()), flush=True)
        else:
            print("🧾 مفيش أي حقل صف/مرحلة في رد المنصة — الحقول الموجودة: %s"
                  % (", ".join(fields.keys()) or "(مفيش)"), flush=True)
        print("🧾 المسارات المتاحة في الحساب (من id_token): %s"
              % (json.dumps(courses, ensure_ascii=False) if courses else "(مفيش)"), flush=True)
        return self.account_info

    def _enter_course_fast(self, name):
        """دخول سريع عبر API المنصة مباشرة (تحديد المسار ثم قراءة بياناته)."""
        cid, reason, chosen_entry = self._pick_course(name)
        if chosen_entry:
            all_names = "، ".join(
                "%s (%s)" % (e.get("name") or e.get("course_code") or "؟",
                             e.get("course_code") or e.get("content_id") or "؟")
                for e in self.available_courses())
            print("🎯 المختار: %s (%s) | المتاح في الحساب: %s"
                  % (chosen_entry.get("name") or chosen_entry.get("course_code") or "؟",
                     chosen_entry.get("course_code") or chosen_entry.get("content_id") or "؟",
                     all_names), flush=True)
        if not cid:
            lang_txt = ""
            if self.lang in ("ar", "en"):
                lang_txt = " باللغة " + ("العربية" if self.lang == "ar" else "الإنجليزية")
            raise RuntimeError(
                f"تعذّر تحديد مسار {name}{lang_txt} — لا يوجد مسار مطابق في حساب المنصة "
                f"(تأكد من اللغة المختارة أو جرّب الوضع العادي)."
            )
        self.choice_reason = reason
        print("🎯 المسار المختار: %s (%s) — السبب: %s" % (name, cid, reason), flush=True)
        self._select_course(cid)
        me = self._opened_course_entry(chosen_entry)
        last_me = me
        code = self._real_code(me.get("course_code"))
        if not code:
            raise RuntimeError(
                f"تعذّر تحديد مسار {name} — رد /api/study/students/courses مافيهوش كود للمسار (شوف مفاتيح الرد اللي فوق)."
            )
        self._course_code = code
        actual = self._me_course_meta(me)
        # تحقق صريح: المسار اللي المنصة فتحته لازم يكون هو نفسه اللي اخترناه.
        # لو مختلف: محاولة إعادة اختيار واحدة، وبعدها وقف بصراحة — ممنوع نحل
        # مسار تاني غير اللي المستخدم اختاره.
        expected_code = str((chosen_entry or {}).get("course_code") or "")

        # مسارات حسابك مرة واحدة — كل مسار بكوده وبـ content_id
        _course_entries = self.available_courses()

        def _norm_id(v):
            return re.sub(r"[^a-z0-9]", "", str(v or "").lower())

        def _ids_of(entry):
            ids = set()
            if isinstance(entry, dict):
                for _k in ("course_code", "content_id"):
                    _v = _norm_id(entry.get(_k))
                    if _v:
                        ids.add(_v)
            return ids

        def _entry_for(value):
            """المسار في حسابك اللي الكود ده بتاعه (course_code أو content_id)."""
            n = _norm_id(value)
            if not n:
                return None
            for _e in _course_entries:
                if n in _ids_of(_e):
                    return _e
            return None

        def _same_course(a, b):
            """نفس المسار؟ بنقارن بيانات المسار نفسه، مش نصين خام.

            المنصة بترجّع أحيانًا content_id في مكان course_code
            (زي python_short_ar بدل python_short) والاتنين لنفس المسار،
            فالمقارنة الحرفية كانت بتوقف الحل من غير سبب.
            """
            ea, eb = _entry_for(a), _entry_for(b) or chosen_entry
            if ea is not None and eb is not None:
                if _ids_of(ea) & _ids_of(eb):
                    return True
            na, nb = _norm_id(a), _norm_id(b)
            if na and nb and na == nb:
                return True
            return self._courses_match(actual, (chosen_entry or {}).get("name") or "")

        # لو المنصة رجّعت content_id مكان course_code، نكمّل بالكود الحقيقي
        _real = self._real_code(code)
        if _real:
            code = str(_real)
            self._course_code = code

        if expected_code and not _same_course(code, expected_code):
            print("⚠️ المنصة رجّعت مسار %s بدل %s — إعادة اختيار المسار..."
                  % (code, expected_code), flush=True)
            time.sleep(0.7)
            self._select_course(cid)
            me2 = self._opened_course_entry(chosen_entry)
            last_me = me2
            code = self._real_code(me2.get("course_code") or code)
            self._course_code = code
            actual = self._me_course_meta(me2) or actual
            if not _same_course(code, expected_code):
                raise CourseMismatch(
                    self.chosen_label or (chosen_entry or {}).get("name") or expected_code,
                    self.available_courses(),
                    actual="%s (%s)" % (actual or "؟", code or "؟"))
        elif actual and not self._courses_match(actual, name):
            print("⚠️ اسم المسار (%s) مختلف عن المطلوب (%s) — التحقق بالكود: %s"
                  % (actual, name, code), flush=True)
        section = self.resolve_section_id()
        suffix = f" ({actual})" if actual else ""
        print(f"✅ تم الدخول إلى مسار {name} (سريع){suffix}: القسم {section}", flush=True)
        try:
            self._capture_account(last_me)
        except Exception as e:
            print("⚠️ تعذّر تسجيل حقول الحساب: %s" % e, flush=True)

    def _enter_course_native(self, name):
        """دخول عادي عبر صفحات البوابة (اختيار المادة بالضغط عليها)."""
        self.page.goto(PORTAL_HOME, wait_until="domcontentloaded")
        self.page.wait_for_selector(f"text={name}", timeout=30000)
        self.page.locator(f"text={name}").first.click()
        self.page.wait_for_url("**/me-tp.qureo.education/**", timeout=30000)
        time.sleep(0.8)
        print(f"✅ تم الدخول إلى مسار {name}: {self.page.url}", flush=True)

    # ------------------------------------------------------- المسار السريع
    @staticmethod
    def _norm_name(s):
        return re.sub(r"[\s\-_/.()]", "", str(s or "")).lower()

    def _courses_match(self, a, b):
        na, nb = self._norm_name(a), self._norm_name(b)
        return bool(na and nb) and (na in nb or nb in na)

    def _me_course_meta(self, me):
        """يعيد اسم المسار الفعلي لكل الحساب (من بيانات /me أو بيانات المادة)."""
        for key in ("course_name", "name", "course_title", "title"):
            v = me.get(key)
            if v:
                return str(v)
        code = self._real_code(me.get("course_code"))
        if code:
            course = self.api_get_json(f"/api/study/courses/{code}", {},
                                       quiet_nonjson=True) or {}
            for key in ("name", "title"):
                v = course.get(key)
                if v:
                    return str(v)
        return ""

    def _enter_browser_mode(self, student_id, password):
        """لو الوضع السريع مينفعش: يحوّل الحساب لمتصفح حقيقي (نفس الأسلوب العادي)."""
        if not _HAS_PLAYWRIGHT:
            return False
        print("🖥️ هذا الحساب يتطلب متصفحًا — تحويل تلقائي...", flush=True)
        try:
            self._launch_browser()
        except RuntimeError as e:
            print(f"⚠️ تعذّر تحويل الحساب للمتصفح: {e}", flush=True)
            return False
        try:
            self._native_login(student_id, password)
        except Exception as e:
            print(f"⚠️ فشل الدخول عبر المتصفح بعد التحويل: {e}", flush=True)
            return False
        self.turbo = False
        self._course_code = ""
        self._section_id = None
        print("✅ تم التحويل لوضع المتصفح — سيتم الحل بالطريقة العادية.", flush=True)
        return True

    # -------------------------------------------------------------------- api
    def _req(self, method, path, body=None):
        url = _clean_url(BASE + path)
        req = self.context.request
        if method == "GET":
            return req.get(url)
        data = json.dumps(body if body is not None else {})
        if method == "PUT":
            return req.put(url, data=data, headers=JSON_HEADERS)
        if method == "POST":
            return req.post(url, data=data, headers=JSON_HEADERS)
        raise ValueError(method)

    # طبقة HTTP خفيفة (urllib) آمنة للاستخدام من خيوط متعددة — للتوازي في وضع السرعة
    def _turbo_req(self, method, path, body=None):
        opener = self._turbo_opener()
        url = _clean_url(BASE + path)
        headers = {}
        if method == "GET":
            req = urllib.request.Request(url)
        else:
            data = json.dumps(body if body is not None else {}).encode("utf-8")
            req = urllib.request.Request(url, data=data, method=method)
            headers["Content-Type"] = "application/json"
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with opener.open(req, timeout=25) as r:
                raw = r.read()
                try:
                    data = json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    data = None
                return _HttpResp(r.status, data)
        except urllib.error.HTTPError as e:
            return _HttpResp(e.code, None)
        except Exception:
            return _HttpResp(0, None)

    def api_get_json(self, path, default=None, retries=2, quiet=None,
                     quiet_nonjson=False):
        """GET JSON مع إعادة محاولة للأخطاء المؤقتة، ولوج واضح لأي فشل.

        quiet = حالات HTTP متوقعة (زي 404 على "مفيش نتيجة محاولة من النوع ده")
        — بترجع default من غير تحذير ومن غير إعادة محاولة.
        """
        quiet = set(quiet or ())
        last = None
        for attempt in range(retries + 1):
            try:
                r = self._req("GET", path)
            except Exception as e:
                last = "استثناء: %s" % e
                r = None
            if r is not None:
                status = getattr(r, "status", 0)
                if status == 200:
                    self._note_route("GET", path, status)
                    try:
                        return r.json()
                    except Exception as e:
                        # نداء اسم المسار: 200 مش JSON = مفيش اسم، مش خطأ
                        if quiet_nonjson:
                            return default
                        _log(f"⚠️ رد غير مفهوم (مش JSON) من {path}: {e}")
                        return default
                last = "HTTP %s" % status
                if status in quiet:
                    # متوقع (زي 404 على نوع محاولة مش موجود) — مش خطأ ومش تغيّر مسار
                    return default
                # أي رفض غير متوقع: نشوف لو مسار كان شغال قبل كده (تغيّر API)
                self._note_route("GET", path, status)
                # 404/400/403 مش هتتحسن بإعادة المحاولة
                if status in (400, 401, 403, 404, 422, 405):
                    # نطبع رد المنصة نفسه (لو موجود) عشان السبب يبان
                    detail = ""
                    try:
                        body = r.json()
                        if isinstance(body, dict):
                            detail = str(body.get("message") or body.get("error")
                                         or body.get("detail") or "")[:160]
                    except Exception:
                        detail = ""
                    _log("⚠️ الطلب %s رجع %s%s — مفيش إعادة محاولة."
                         % (path, status, (": " + detail) if detail else ""))
                    return default
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
        _log(f"⚠️ فشل الطلب {path} بعد {retries + 1} محاولات ({last}).")
        return default

    # إرسال عدة طلبات متوازية من داخل الصفحة (أسرع بكتير من التسلسل)
    _FETCH_JS = """
    async (reqs) => {
        const out = new Array(reqs.length);
        await Promise.all(reqs.map(async (r, i) => {
            try {
                const opts = { method: r.method, credentials: 'include', headers: {} };
                if (r.body !== null && r.body !== undefined) {
                    opts.headers['Content-Type'] = 'application/json';
                    opts.body = JSON.stringify(r.body);
                }
                const res = await fetch(r.path, opts);
                let data = null;
                try { data = await res.json(); } catch (e) {}
                out[i] = { status: res.status, data: data };
            } catch (e) {
                out[i] = { status: 0, data: null, error: String(e) };
            }
        }));
        return out;
    }
    """

    def fetch_many(self, reqs):
        """يرسل قائمة طلبات متوازية ويعيد النتائج بنفس الترتيب."""
        if not reqs:
            return []
        if self.page is not None:
            return self.page.evaluate(self._FETCH_JS, reqs)
        # الوضع السريع: موازاة خفيفة عبر خيوط (نفس الكعكات من الجلسة)
        return self._fast_fetch_many(reqs)

    def _turbo_opener(self):
        """فاتح HTTP بكعكات جلسة الدخول الحالية (للموازاة في وضع السرعة)."""
        if self._opener_cache is not None:
            return self._opener_cache
        if isinstance(self.context, _UrllibSession):
            # الجلسة نفسها urllib — نعيد فاتحها مباشرة حتى تتشارك الكعكات
            self._opener_cache = self.context.opener
            return self._opener_cache
        cj = http.cookiejar.CookieJar()
        try:
            cookies = (self.context.storage_state() or {}).get("cookies") or []
            for c in cookies:
                try:
                    cj.set_cookie(http.cookiejar.Cookie(
                        version=0,
                        name=c.get("name", ""),
                        value=c.get("value", ""),
                        port=None, port_specified=False,
                        domain=c.get("domain", ""),
                        domain_specified=bool(c.get("domain", "")),
                        domain_initial_dot=str(c.get("domain", "")).startswith("."),
                        path=c.get("path", "/"), path_specified=True,
                        secure=bool(c.get("secure", False)),
                        expires=None, discard=False,
                        comment=None, comment_url=None, rest={}, rfc2109=False,
                    ))
                except Exception:
                    continue
        except Exception:
            pass
        self._opener_cache = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        self._opener_cache.addheaders = [
            ("User-Agent",
             "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
            ("Accept", "application/json"),
        ]
        return self._opener_cache

    def _fast_fetch_many(self, reqs):
        opener = self._turbo_opener()

        def _one(item):
            url = _clean_url(BASE + str(item.get("path", "")))
            try:
                with opener.open(url, timeout=20) as r:
                    raw = r.read().decode("utf-8", "replace")
                    try:
                        data = json.loads(raw)
                    except Exception:
                        data = None
                    return {"status": r.status, "data": data}
            except Exception as e:
                return {"status": 0, "data": None, "error": str(e)}

        try:
            with ThreadPoolExecutor(max_workers=6) as ex:
                return list(ex.map(_one, reqs))
        except Exception:
            return [_one(it) for it in reqs]  # fallback تسلسلي

    # -------------------------------------------------------------- discovery
    def _real_code(self, code):
        """كود المسار الحقيقي: المنصة ساعات بترجّع content_id مكان course_code.

        بنقابل الكود على مسارات حسابك مرة واحدة: لو ده content_id بنرجّع
        الـ course_code بتاعه (نفس المسار، اسم تاني)، وإلا بنرجّع زي ما هو.
        """
        raw = str(code or "")
        n = re.sub(r"[^a-z0-9]", "", raw.lower())
        if not n:
            return code
        entries = getattr(self, "_courses_cache", None)
        if entries is None:
            try:
                entries = self.available_courses()
            except Exception:
                entries = []
            self._courses_cache = entries
        for _e in entries or []:
            if not isinstance(_e, dict):
                continue
            ids = set()
            for _k in ("course_code", "content_id"):
                _v = re.sub(r"[^a-z0-9]", "", str(_e.get(_k) or "").lower())
                if _v:
                    ids.add(_v)
            if n in ids:
                return str(_e.get("course_code") or raw)
        return code

    @staticmethod
    def _as_section_id(v):
        """معرّف قسم من قيمة ممكن تكون رقم أو نص رقمي أو قاموس فيه id."""
        if isinstance(v, dict):
            for k in ("id", "section_id", "basic_section_id"):
                if v.get(k) not in (None, ""):
                    return QureoSolver._as_section_id(v.get(k))
            return None
        if isinstance(v, bool):
            return None
        if isinstance(v, int):
            return v if v > 0 else None
        if isinstance(v, str) and v.strip().isdigit():
            n = int(v.strip())
            return n if n > 0 else None
        return None

    @staticmethod
    def _describe_shape(data):
        """وصف مختصر لشكل الرد: مفاتيحه، ومفاتيح أول عنصر في أي قايمة جواه."""
        if isinstance(data, list):
            keys = list(data[0].keys()) if data and isinstance(data[0], dict) else "(مفيش عناصر)"
            return "قايمة (%d) · مفاتيح أول عنصر: %s" % (len(data), keys)
        if isinstance(data, dict):
            if not data:
                return "مفيش بيانات (الرد فاضي أو صفحة مش JSON)"
            extra = ""
            for k, v in data.items():
                if isinstance(v, list) and v:
                    extra = " · %s: قايمة (%d) · مفاتيح أول عنصر: %s" % (
                        k, len(v), list(v[0].keys()) if isinstance(v[0], dict) else type(v[0]).__name__)
                    break
                if isinstance(v, dict) and v:
                    for k2, v2 in v.items():
                        if isinstance(v2, list) and v2:
                            extra = " · %s.%s: قايمة (%d) · مفاتيح أول عنصر: %s" % (
                                k, k2, len(v2),
                                list(v2[0].keys()) if isinstance(v2[0], dict) else type(v2[0]).__name__)
                            break
                    if extra:
                        break
            return "مفاتيح: %s%s" % (", ".join(list(data.keys())[:15]), extra)
        return type(data).__name__

    @staticmethod
    def _course_entries_from(data):
        """قايمة مسارات الطالب من رد /students/courses بأي شكل معقول."""
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for k in ("courses", "data", "results", "items", "student_courses"):
                v = data.get(k)
                if isinstance(v, list):
                    return [x for x in v if isinstance(x, dict)]
                if isinstance(v, dict):
                    inner = QureoSolver._course_entries_from(v)
                    if inner:
                        return inner
            if any(k in data for k in ("course_code", "content_id")):
                return [data]
        return []

    def _student_courses(self, force=False):
        """مسارات الطالب من المسار اللي التطبيق نفسه بيستخدمه."""
        cached = getattr(self, "_student_courses_cache", None)
        if cached is not None and not force:
            return cached
        kw = {}
        try:
            import inspect
            params = inspect.signature(self.api_get_json).parameters
            if "quiet_nonjson" in params:
                kw["quiet_nonjson"] = True
            if "quiet" in params:
                kw["quiet"] = {400, 403, 404, 405}
        except Exception:
            pass
        data = self.api_get_json("/api/study/students/courses", None, **kw)
        if data is None:
            data = {}
        self._student_courses_cache = data
        if not getattr(self, "_student_courses_keys_shown", False):
            self._student_courses_keys_shown = True
            print("🧾 /api/study/students/courses → %s" % self._describe_shape(data), flush=True)
        return data

    @staticmethod
    def _ids_of_entry(entry):
        """كود المسار و content_id بتوعه، منضّفين."""
        ids = set()
        if isinstance(entry, dict):
            for k in ("course_code", "content_id", "code", "slug", "id"):
                n = re.sub(r"[^a-z0-9]", "", str(entry.get(k) or "").lower())
                if n:
                    ids.add(n)
        return ids

    def _matches_choice(self, entry):
        """المسار ده هو اللي المستخدم اختاره؟ (بالكود أو الـ content_id)"""
        if not isinstance(entry, dict):
            return False
        want = self._ids_of_entry({"course_code": self._course_code,
                                   "content_id": self.content_id})
        label = re.sub(r"[^a-z0-9]", "", str(getattr(self, "chosen_label", "") or "").lower())
        if label:
            want.add(label)
        return bool(want & self._ids_of_entry(entry))

    def _opened_course_entry(self, chosen_entry=None):
        """المسار المفتوح حسب رد /students/courses — من غير تخمين."""
        data = self._student_courses(force=True)
        entries = self._course_entries_from(data)
        marked = [e for e in entries
                  if any(e.get(f) for f in ("selected", "is_selected", "current",
                                            "is_current", "active", "is_active"))]
        if len(marked) == 1:
            self._opened_entry = marked[0]
            return marked[0]
        want = self._ids_of_entry(chosen_entry) | self._matches_choice_ids()
        for e in entries:
            if want & self._ids_of_entry(e):
                self._opened_entry = e
                return e
        if len(entries) == 1:
            self._opened_entry = entries[0]
            return entries[0]
        self._opened_entry = {}
        return {}

    def _matches_choice_ids(self):
        ids = self._ids_of_entry({"course_code": self._course_code,
                                  "content_id": self.content_id})
        label = re.sub(r"[^a-z0-9]", "", str(getattr(self, "chosen_label", "") or "").lower())
        if label:
            ids.add(label)
        return ids

    def _section_candidates(self, srcs):
        """أماكن القسم في رد المنصة — مرتبة، ومن غير تخمين.

        srcs: [(اسم المكان، الداتا)] — بناخد القسم لو المنصة قالته صريح
        (basic_section / section / section_id)، أو لو فيه قسم واحد بس في
        القايمة، أو لو فيه واحد متعلّم كالحالي.
        """
        found = []
        for label, src in srcs:
            if not isinstance(src, dict):
                continue
            for key in ("basic_section", "current_section", "section",
                        "basic_section_id", "current_section_id", "section_id"):
                if key in src:
                    sid = self._as_section_id(src.get(key))
                    if sid:
                        found.append(("%s · %s" % (label, key), sid))
            for key in ("sections", "student_sections", "basic_sections"):
                lst = src.get(key)
                if not isinstance(lst, list) or not lst:
                    continue
                marked = [x for x in lst if isinstance(x, dict)
                          and any(x.get(f) for f in ("current", "is_current", "active",
                                                     "selected", "is_active"))]
                if len(marked) == 1:
                    sid = self._as_section_id(marked[0])
                    if sid:
                        found.append(("%s · %s (الحالي)" % (label, key), sid))
                elif len(lst) == 1:
                    sid = self._as_section_id(lst[0])
                    if sid:
                        found.append(("%s · %s (الوحيد)" % (label, key), sid))
        seen, out = set(), []
        for label, sid in found:
            if sid in seen:
                continue
            seen.add(sid)
            out.append((label, sid))
        return out

    def _section_from_course(self):
        """القسم من رد /api/study/students/courses — نفس المسار اللي التطبيق بيستخدمه.

        بندوّر على القسم في المسار المختار الأول، وبعدها في الرد كله. لو مفيش
        قسم واضح بنطبع مفاتيح الرد وبنرجّع None — والحل بيوقف برسالة صريحة
        بدل ما يحل قسم غلط.
        """
        data = self._student_courses()
        entries = self._course_entries_from(data)
        chosen = getattr(self, "_opened_entry", None) or {}
        if not chosen:
            for e in entries:
                if self._matches_choice(e):
                    chosen = e
                    break
        srcs = []
        if chosen:
            srcs.append(("مسارك في /students/courses", chosen))
        if isinstance(data, dict) and data:
            srcs.append(("رد /students/courses", data))
        for label, sid in self._section_candidates(srcs):
            print("📍 القسم الحالي: %s — من %s" % (sid, label), flush=True)
            return sid
        print("🧾 مفيش قسم واضح في رد /students/courses — %s"
              % self._describe_shape(data), flush=True)
        return None

    def resolve_section_id(self, force=False):
        """معرّف القسم الحالي. force=True بيتجاهل الكاش ويقرا من المنصة من جديد."""
        if force:
            self._section_id = None
        if self._section_id:
            return self._section_id
        deadline = time.time() + 120
        while time.time() < deadline:
            sid = self._section_from_course()
            if sid:
                self._section_id = sid
                return sid
            if self.page is None:
                break
            m = re.search(r"/section/(\d+)", self.page.url)
            if m:
                self._section_id = int(m.group(1))
                return self._section_id
            m = re.search(r"/chapter/(\d+)", self.page.url)
            if m:
                data = self.api_get_json(f"/api/study/chapters/{m.group(1)}")
                if data and data.get("section"):
                    self._section_id = data["section"]["id"]
                    return self._section_id
            time.sleep(1)
        raise RuntimeError("تعذّر تحديد القسم الحالي — رد /api/study/students/courses مافيهوش أي قسم (شوف مفاتيح الرد فوق).")

    # --------------------------------------------------------------- lectures
    def complete_lecture(self, lid):
        self._req("PUT", f"/api/study/students/lectures/{lid}")
        r = self._req("PUT", f"/api/study/students/lectures/{lid}/complete")
        return r.status == 200

    def complete_chapter_lectures(self, cid, chapter=None, progress=None):
        if progress is None:
            progress = self.api_get_json(f"/api/study/students/chapters/{cid}/lectures", []) or []
            if isinstance(progress, dict):
                progress = progress.get("data") or []
        if chapter is None:
            chapter = self.api_get_json(f"/api/study/chapters/{cid}", {}) or {}
            if isinstance(chapter, dict) and isinstance(chapter.get("data"), dict):
                chapter = chapter["data"]
        done = {p.get("lecture_id") for p in progress if p.get("completed_at")}
        todo = [lec for lec in chapter.get("lectures", []) if lec["id"] not in done]
        if not todo:
            total_lec = len(chapter.get("lectures", []) or [])
            if total_lec:
                print(f"   ⏭️ محاضرات الفصل {cid}: كلها ({total_lec}) مُكتملة بالفعل — "
                      f"مفيش حاجة تتكتب (المحاضرات مالهاش إجابات)", flush=True)
            return
        if done:
            print(f"   ℹ️ محاضرات مُكتملة بالفعل: {len(done)} — هيتعمل الباقي ({len(todo)}).",
                  flush=True)
        # المحاضرات لها ترتيب إجباري على السيرفر: start ثم complete لكل واحدة بالتتابع
        for lec in todo:
            if stop_requested():
                raise RuntimeError("تم إيقاف التشغيل بواسطة المستخدم")
            self._req("PUT", f"/api/study/students/lectures/{lec['id']}", {})
            r = self._req("PUT", f"/api/study/students/lectures/{lec['id']}/complete", {})
            if r.status in (200, 204):
                print(f"   📗 محاضرة {lec.get('seq')}: {lec.get('title', '')} — تم", flush=True)
            elif r.status in (400, 404):
                # المحاضرة مُكتملة مسبقًا في المنصة ولا تحتاج إعادة
                print(f"   ⏭️ محاضرة {lec.get('seq')}: مُكتملة مسبقًا في المنصة — مفيش حاجة تتكتب",
                      flush=True)
            else:
                print(f"   ⚠️ تعذّر إكمال المحاضرة {lec['id']} ({r.status})", flush=True)

    # ------------------------------------------------------------------ tests
    def _start_test(self, cid):
        status = self._req("PUT", f"/api/study/students/chapters/{cid}/test").status
        if status not in (200, 201, 204):
            _log(f"⚠️ تعذّر بدء اختبار الفصل {cid} — HTTP {status}")
        return status

    def _result_path(self, cid, test_type):
        if test_type == "test":
            return f"/api/study/students/chapters/{cid}/test/result"
        return f"/api/study/students/chapters/{cid}/review/result"

    def _answer_base(self, test_type):
        return "test-questions" if test_type == "test" else "review-questions"

    @staticmethod
    def _extract_key(result):
        key = {}
        for cr in (result or {}).get("choice_results", []) or []:
            qid = cr.get("question_id")
            correct = [c["choice"]["id"] for c in (cr.get("choices") or []) if c.get("correct")]
            if qid and correct:
                key[qid] = ("choice", correct[0])
        for dr in (result or {}).get("description_results", []) or []:
            qid = dr.get("question_id")
            if qid and dr.get("model_answer") is not None:
                key[qid] = ("description", dr["model_answer"])
        return key

    # ------------------------------------------------------------ answer bank
    def _load_answers(self):
        # قراءة محصّنة: لو الملف تالف بترجّع آخر نسخة سليمة وتصلّح الملف
        data = datastore.read_json(self.answer_file, {}, log=lambda m: print(m, flush=True))
        return data if isinstance(data, dict) else {}

    def _save_answers(self):
        """حفظ البنك بشكل ذرّي: ملف مؤقت باسم فريد + fsync + استبدال، تحت قفل.

        القفل بيغطي القراءة والدمج والكتابة مع بعض، فمفيش حفظ بيمسح إجابات
        حفظ تاني شغال في نفس اللحظة (حساب تاني أو نسخة تانية من التطبيق).
        """
        def _merge(disk):
            if not isinstance(disk, dict):
                disk = {}
            for _cid, _qs in list(self.answers.items()):
                if _cid not in disk:
                    disk[_cid] = _qs
                elif isinstance(_qs, dict) and isinstance(disk.get(_cid), dict):
                    for _q, _kv in _qs.items():
                        disk[_cid].setdefault(_q, _kv)
            return disk

        try:
            with self._bank_lock:
                fresh = datastore.update_json(
                    self.answer_file, _merge, {}, indent=1,
                    log=lambda m: print(m, flush=True),
                )
            if isinstance(fresh, dict):
                for _cid, _qs in fresh.items():
                    if isinstance(_qs, dict):
                        tgt = self.answers.get(_cid)
                        if isinstance(tgt, dict):
                            tgt.update(_qs)
                        else:
                            self.answers[_cid] = _qs
                    else:
                        self.answers[_cid] = _qs
        except Exception as e:
            print(f"⚠️ تعذّر حفظ بنك الإجابات ({self.answer_file}): {e}", flush=True)

    def _stored_key(self, cid):
        """الإجابات المحفوظة لفصل معيّن بصيغة {qid: (kind, value)}.

        متسامحة مع أي مدخل مش على الشكل المتوقع (بنك قديم/جزئي): بنتخطاه بدل
        ما نرمي استثناء يوقف الحل كله.
        """
        raw = self.answers.get(str(cid), {})
        if not isinstance(raw, dict):
            return {}
        out = {}
        for q, v in raw.items():
            if not isinstance(v, (list, tuple)) or len(v) < 2:
                continue
            try:
                out[int(q)] = (v[0], v[1])
            except (TypeError, ValueError):
                continue
        return out

    def _save_key(self, cid, key):
        if not key:
            return
        with self._bank_lock:
            merged = self.answers.get(str(cid), {})
            merged.update({str(q): [k, v] for q, (k, v) in key.items()})
            self.answers[str(cid)] = merged
            self._save_answers()

    def _bank_covers(self, ch):
        """هل بنك الإجابات يغطّي كل أسئلة الفصل؟"""
        qc = ch.get("question_count", 0)
        return bool(qc) and len(self.answers.get(str(ch["id"]), {})) >= qc

    def _harvest_chapter(self, cid, test_type=None):
        """يقرأ نتيجة المحاولة السابقة لفصل واحد ويحدّث البنك.

        مهم: الفصل ليه محاولة من نوع واحد بس — إما review أو test. طلب النوع
        التاني بيرجع 404 لأن مفيش محاولة من النوع ده، وده **مش خطأ**: معناه
        "مفيش حاجة هنا". عشان كده بنطلب النوع الصح الأول (من test_type بتاع
        الفصل)، والنوع التاني بنجرّبه بهدوء بدون تحذير وبدون إعادة محاولة.
        """
        review = f"/api/study/students/chapters/{cid}/review/result"
        test = f"/api/study/students/chapters/{cid}/test/result"
        if test_type == "test":
            paths = [test, review]
        elif test_type == "review":
            paths = [review, test]
        else:
            paths = [review, test]
        key = {}
        for i, path in enumerate(paths):
            data = self.api_get_json(path, None, retries=1 if i == 0 else 0,
                                     quiet=(404, 400, 403))
            if not isinstance(data, dict):
                continue
            if isinstance(data.get("result"), dict):
                data = data["result"]
            key.update(self._extract_key(data))
        if key:
            self._save_key(cid, key)
            self._add_written(len(key))
        return len(key)

    def harvest_course(self):
        """يحدّث البنك من نتائج المحاولات السابقة، للفصول غير المغطّاة فقط."""
        section_id, section, chapters, progress, index = self._load_section_and_chapters()
        found = 0
        skipped = []
        for ch in chapters:
            cid = ch.get("id")
            if self._bank_covers(ch):
                skipped.append("فصل %s: البنك مغطّيه بالكامل" % ch.get("seq"))
                continue
            entry, _how = self._find_progress(ch, index)
            best = (entry or {}).get("best_correct_count", 0) or 0
            try:
                best = int(best)
            except (TypeError, ValueError):
                best = 0
            if best <= 0:
                skipped.append("فصل %s: مفيش محاولة سابقة نستخرج منها" % ch.get("seq"))
                continue
            found += self._harvest_chapter(cid, ch.get("test_type"))
        print(f"🗄️ بنك الإجابات: تم تحديث {found} إجابة.", flush=True)
        for reason in skipped:
            print(f"   ⏭️ {reason}", flush=True)

    def _answer_q(self, base, qid, kind, payload, retries=None):
        """إرسال إجابة سؤال، مع إعادة محاولة لو المنصة رفضتها أو الشبكة وقعت.

        بيرجّع الحالة النهائية (200/201/204 = اتسجلت).
        """
        tries = MAX_QUESTION_RETRIES if retries is None else int(retries)
        tries = max(1, tries)
        status = 0
        r = None
        for attempt in range(1, tries + 1):
            try:
                r = self._req("PUT",
                              f"/api/study/students/{base}/{qid}/answer/{kind}", payload)
                status = getattr(r, "status", 0)
            except Exception as e:
                status = 0
                if attempt == 1 or attempt == tries:
                    _log(f"⚠️ تعذّر إرسال إجابة السؤال {qid}: {str(e)[:100]}")
            self._note_route("PUT", f"/api/study/students/{{id}}/{qid}/answer/{kind}", status)
            if status in (200, 201, 204):
                if attempt > 1:
                    _log(f"   ↻ السؤال {qid}: نجحت في المحاولة {attempt} من {tries}.")
                return r if status else None
            if attempt < tries:
                wait = min(6.0, ATTEMPT_BASE_DELAY * attempt)
                reason = _resp_text(r) if status else "الشبكة وقعت"
                self._last_reject_reason = reason
                _log(f"   ↻ السؤال {qid}: المنصة رفضت ({status or 'شبكة'}) — "
                     f"إعادة {attempt} من {tries} بعد {wait:.1f}ث")
                emit_problem("question_rejected", reason or ("HTTP %s" % status),
                             question_id=str(qid), answer_kind=kind,
                             status=int(status or 0), attempts=attempt,
                             **self._chapter_fields())
                time.sleep(wait)
        _log(f"⚠️ السؤال {qid} فشل بعد {tries} محاولات — هنكمّل ونرجّع له في المحاولة الجاية.")
        return None

    def _submit_attempt(self, cid, questions, base, result_path, key):
        """يبدأ محاولة جديدة ويرسل الإجابات بالترتيب (السيرفر يشترط ترتيب الأسئلة).

        مهم جدًا: لازم نوع الإجابة المحفوظة يطابق نوع السؤال الحالي. لو الأنواع
        متبدّلة (بنك قديم) السيرفر يرفض الإجابة بخطأ 400، وبكده المحاولة كلها
        تتعطّل ومش بنتعلّم الإجابات الصح. فلو النوع مش مطابق نستخدم إجابة افتراضية
        صحيحة الشكل عشان المحاولة تكتمل والنتيجة ترجّع الإجابات الصح.
        """
        self._start_test(cid)
        for item in questions:
            if not isinstance(item, dict) or not isinstance(item.get("question"), dict):
                continue
            qid = item["question"].get("id")
            if qid is None:
                continue
            choices = item.get("choices")
            stored = key.get(qid)
            if choices:
                valid = {c["id"] for c in choices}
                if stored and stored[0] == "choice" and stored[1] in valid:
                    val = stored[1]
                else:
                    val = choices[0]["id"]
                self._answer_q(base, qid, "choice", {"choice_id": val})
            else:
                if stored and stored[0] == "description":
                    val = stored[1]
                else:
                    val = "print(1)"
                self._answer_q(base, qid, "description", {"answer_code": val})
        result = self.api_get_json(result_path, {}) or {}
        if isinstance(result.get("result"), dict):
            result = result["result"]
        if isinstance(result, dict) and "correct_count" not in result:
            self._check_shape(self._route_key("GET", result_path), result,
                              ["correct_count", "choice_results"])
        return result

    def _fix_mismatched(self, questions, base, key, result):
        """أي سؤال إجابته مش مطابقة للنتيجة: نعيد إرسال الإجابة الصح له.

        لكل سؤال لحد MAX_QUESTION_RETRIES محاولة، بانتظار متزايد بينهم.
        بيرجّع عدد الأسئلة اللي اتصلحت.
        """
        correct = {}
        for cr in (result or {}).get("choice_results", []) or []:
            qid = cr.get("question_id")
            for c in (cr.get("choices") or []):
                if c.get("correct") and isinstance(c.get("choice"), dict):
                    correct[qid] = c["choice"].get("id")
        fixed = 0
        for item in questions:
            q = item.get("question") if isinstance(item, dict) else None
            qid = (q or {}).get("id")
            if qid is None or qid not in correct:
                continue
            stored = key.get(qid)
            if stored and stored[0] == "choice" and stored[1] == correct[qid]:
                continue
            for attempt in range(1, MAX_QUESTION_RETRIES + 1):
                r = self._answer_q(base, qid, "choice", {"choice_id": correct[qid]}, retries=1)
                if r is not None and getattr(r, "status", 0) in (200, 201, 204):
                    key[qid] = ("choice", correct[qid])
                    fixed += 1
                    break
                if attempt < MAX_QUESTION_RETRIES:
                    time.sleep(min(4.0, ATTEMPT_BASE_DELAY * attempt))
        if fixed:
            _log(f"   ✳️ اتصلّح {fixed} سؤال مش مطابق.")
        return fixed

    def solve_test(self, cid, test_type="review"):
        raw = self.api_get_json(f"/api/study/chapters/{cid}/test", [])
        if isinstance(raw, dict):
            raw = raw.get("questions") or raw.get("data") or []
        if not isinstance(raw, list):
            self._check_shape("/api/study/chapters/{id}/test", {"questions": raw},
                              ["questions"])
            _log(f"⚠️ رد أسئلة الفصل {cid} مش قائمة ({type(raw).__name__}) — تخطّي.")
            return {"ok": False, "reason": "رد المنصة غير متوقع", "attempts": 0}
        # نفلتر أي سؤال ناقص الشكل بدل ما الحل كله يقع بـ KeyError
        questions = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("question"), dict) \
                    and item["question"].get("id") is not None:
                questions.append(item)
            else:
                _log(f"⚠️ سؤال بشكل غير متوقع في الفصل {cid} — اتخطّى: {str(item)[:80]}")
        if not questions:
            return {"ok": False, "reason": "لا توجد أسئلة", "attempts": 0}

        base = self._answer_base(test_type)
        result_path = self._result_path(cid, test_type)
        total = len(questions)

        key = self._stored_key(cid)
        written = 0
        cached_complete = all(item["question"]["id"] in key for item in questions)

        result = self._submit_attempt(cid, questions, base, result_path, key)
        last_correct = result.get("correct_count", 0)
        _before = len(key)
        key.update(self._extract_key(result))
        written += len(key) - _before
        self._save_key(cid, key)

        max_attempts = max(1, int(MAX_CHAPTER_ATTEMPTS))
        if cached_complete:
            if last_correct >= total:
                print(f"      💎 محاولة 1 من {max_attempts}: كاملة {last_correct}/{total}",
                      flush=True)
            else:
                print(f"      ⚠️ البنك غير مطابق — محاولة 1 من {max_attempts}: "
                      f"{last_correct}/{total}", flush=True)
        else:
            print(f"      🔁 محاولة 1 من {max_attempts}: {last_correct}/{total}", flush=True)

        attempt = 1
        while last_correct < total and attempt < max_attempts:
            # سؤال إجابته مش مطابقة: نعيد إرسال الصح له قبل المحاولة الجاية
            self._fix_mismatched(questions, base, key, result)
            attempt += 1
            wait = min(6.0, ATTEMPT_BASE_DELAY * attempt)
            time.sleep(wait)
            result = self._submit_attempt(cid, questions, base, result_path, key)
            last_correct = result.get("correct_count", 0)
            _before = len(key)
            key.update(self._extract_key(result))
            written += len(key) - _before
            self._save_key(cid, key)
            print(f"      🔁 محاولة {attempt} من {max_attempts}: {last_correct}/{total}",
                  flush=True)
        if last_correct < total:
            print(f"      ⚠️ وقفنا عند المحاولة {attempt} من {max_attempts} — "
                  f"{total - last_correct} سؤال لسه مش مظبوط.", flush=True)

        self._add_written(written)
        self._last_attempts = attempt
        return {"ok": True, "correct": last_correct, "total": total,
                "perfect": last_correct >= total, "written": written,
                "attempts": attempt}

    # ------------------------------------------------------------- مطابقة الفصول
    @staticmethod
    def _id_key(value):
        """مفتاح موحّد للمعرّفات: 123 و "123" و "123.0" كلهم نفس المفتاح."""
        if value is None:
            return ""
        s = str(value).strip()
        if s.endswith(".0") and s[:-2].isdigit():
            s = s[:-2]
        return s

    @staticmethod
    def _norm_title(text):
        """تطبيع اسم الفصل للمقارنة: تشكيل، تطويل، ألف/يا/تاء، ترقيم ومسافات."""
        if not text:
            return ""
        s = unicodedata.normalize("NFKD", str(text))
        s = "".join(c for c in s if not unicodedata.combining(c))
        s = s.replace(chr(0x640), "")                    # تطويل
        s = (s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
              .replace("ى", "ي").replace("ة", "ه"))
        s = re.sub(r"[\u064b-\u065f]", "", s)            # تشكيل
        s = re.sub(r"^[\s\d\.\-_\)\(\]]+", "", s)        # أرقام/ترقيم في أول الاسم
        s = re.sub(r"[^\w\u0600-\u06ff]+", " ", s)
        return " ".join(s.split()).lower()

    def _progress_index(self, progress):
        """فهرس تقدّم الطالب بالمُعرّف (كنص) وبالاسم المطبَّع.

        الفهرسة بالاتنين مقصودة: المنصة بترجّع أحيانًا المعرّف رقم في مكان
        ونص في مكان تاني، واسم الفصل ممكن ييجي بمسافات/تشكيل/ترقيم مختلف.
        """
        by_id, by_name = {}, {}
        for p in progress or []:
            if not isinstance(p, dict):
                continue
            for key in ("chapter_id", "id", "chapterId"):
                k = self._id_key(p.get(key))
                if k:
                    by_id.setdefault(k, p)
            for key in ("chapter_name", "name", "title"):
                n = self._norm_title(p.get(key))
                if n:
                    by_name.setdefault(n, p)
        return {"by_id": by_id, "by_name": by_name}

    def _find_progress(self, chapter, index):
        """يرجّع (بيانات التقدّم, طريقة المطابقة) أو (None, سبب عدم التطابق)."""
        cid = self._id_key(chapter.get("id"))
        hit = index["by_id"].get(cid)
        if hit is not None:
            return hit, "id"
        for key in ("name", "title"):
            n = self._norm_title(chapter.get(key))
            if n and n in index["by_name"]:
                return index["by_name"][n], "name"
        return None, "مفيش تطابق بالمعرّف ولا بالاسم"

    def _load_section_and_chapters(self):
        """يقرا القسم وفصوله وتقدّم الطالب ويتأكد إن الفصول متطابقة مع التقدّم.

        لو مفيش أي فصل متطابق: بيطبع المعرّفات اللي اتقارنت (من المنصة ومن
        التقدّم) ويعيد قراءة القسم من جديد مرة واحدة — لأن أول قراءة بعد
        الدخول أو بعد تغيير المسار ممكن ترجّع قسم قديم.
        """
        section_id, section = None, {}
        chapters, progress, index = [], [], {"by_id": {}, "by_name": {}}
        for attempt in (1, 2):
            section_id = self.resolve_section_id(force=(attempt == 2))
            section = self.api_get_json(f"/api/study/sections/{section_id}", {}) or {}
            if not isinstance(section, dict):
                section = {}
            chapters = section.get("chapters") or []
            if isinstance(chapters, dict):
                chapters = chapters.get("data") or []
            if not isinstance(chapters, list):
                _log(f"⚠️ فصول القسم {section_id} بشكل غير متوقع ({type(chapters).__name__}).")
                chapters = []
            progress = self.api_get_json(
                f"/api/study/students/sections/{section_id}/chapters", []) or []
            if isinstance(progress, dict):
                progress = progress.get("data") or []
            if not isinstance(progress, list):
                progress = []
            index = self._progress_index(progress)
            matched = sum(1 for ch in chapters if self._find_progress(ch, index)[0] is not None)
            if not chapters or not progress or matched:
                if progress and matched:
                    print(f"🔗 مطابقة الفصول: {matched}/{len(chapters)} فصل متطابق مع تقدّم الطالب.",
                          flush=True)
                return section_id, section, chapters, progress, index
            print(f"⚠️ فصول القسم {section_id} مش متطابقة مع تقدّم الطالب — إعادة قراءة القسم...",
                  flush=True)
            print("   معرّفات الفصول من المنصة: %s" % ", ".join(
                self._id_key(c.get("id")) for c in chapters)[:400], flush=True)
            print("   معرّفات التقدّم: %s" % ", ".join(
                self._id_key(p.get("chapter_id")) for p in progress)[:400], flush=True)
            self._section_id = None
        return section_id, section, chapters, progress, index

    # ----------------------------------------------------------------- course
    def solve_course(self):
        section_id, section, chapters, progress, index = self._load_section_and_chapters()
        print(f"📚 القسم الحالي: {section_id} — عدد الفصول: {len(chapters)}\n", flush=True)

        total_ch = len(chapters)
        self.chapters_total = total_ch
        self.chapters_done = 0
        self.questions_available = 0
        for _ch in chapters:
            try:
                self.questions_available += int(_ch.get("question_count") or 0)
            except (TypeError, ValueError):
                continue
        self.current_subject = self.current_course or "المادة"
        _sub = self._subject_stat()
        _sub["chapters_total"] = total_ch
        _sub["chapters_done"] = 0
        _sub["questions_available"] = self.questions_available
        emit_progress(self.current_course, 0, total_ch, "")
        state = {"done": 0, "solved": [], "report": []}

        def _note(ch, status, detail):
            entry = {
                "seq": ch.get("seq"), "name": ch.get("name", ""),
                "id": self._id_key(ch.get("id")), "status": status, "detail": detail,
                "attempts": int(self._last_attempts or 0),
                "max_attempts": int(MAX_CHAPTER_ATTEMPTS),
                "correct": None, "total": None,
            }
            state["report"].append(entry)
            entry["last_reason"] = self._last_reject_reason
            if status == "failed":
                emit_problem("chapter_failed", detail, subject=self.current_course,
                             chapter_seq=ch.get("seq"),
                             chapter_id=self._id_key(ch.get("id")),
                             chapter_name=ch.get("name", ""),
                             attempts=int(self._last_attempts or 0))
            return entry

        def do_chapter(ch):
            """غلاف: أي خطأ في فصل واحد بيتسجل والفصل بيتعلّم فاشل، والمسار بيكمل."""
            try:
                return _chapter_work(ch)
            except Exception as e:
                cid = ch.get("id")
                _log("⚠️ تعذّر إكمال الفصل %s (%s): %s — هنكمّل باقي الفصول."
                     % (ch.get("seq"), cid, str(e)[:150]))
                _note(ch, "failed", "خطأ غير متوقع: %s" % str(e)[:120])
                with self._bank_lock:
                    state["done"] += 1
                    emit_progress(self.current_course, state["done"], total_ch,
                                  ch.get("name", ""))
                print("", flush=True)
                return None

        def _chapter_work(ch):
            """يجهّز فصل واحد (محاضراته بالترتيب ثم اختباره) — تسلسليًا بالترتيب."""
            cid, name = ch["id"], ch.get("name", "")
            qcount, test_type = ch.get("question_count", 0), ch.get("test_type", "review")
            self.current_chapter = {"seq": ch.get("seq"), "id": self._id_key(cid),
                                    "name": name, "subject": self.current_course}
            self._last_attempts = 0
            self._last_reject_reason = ""
            print(f"▶️ الفصل {ch.get('seq')}: {name} ({cid}) — أسئلة: {qcount} [{test_type}]",
                  flush=True)
            entry, how = self._find_progress(ch, index)
            best = (entry or {}).get("best_correct_count", 0) or 0
            try:
                best = int(best)
            except (TypeError, ValueError):
                best = 0
            done_before = bool(qcount) and best >= int(qcount or 0)
            if entry is None and progress:
                print("   ⚠️ الفصل مش موجود في تقدّم الطالب — هنحاول نحله على أي حال.", flush=True)
                print("      اللي اتقارن: id=%s، name=%r" % (self._id_key(cid), name), flush=True)

            if done_before:
                # مُكتمل على المنصة: المطلوب إن إجاباته تتكتب في البنك من نتيجته
                if self._bank_covers(ch):
                    print("   ⏭️ مُكتمل بالفعل والبنك مغطّي كل أسئلته — مفيش حاجة جديدة تتكتب",
                          flush=True)
                    _note(ch, "skipped", "مُكتمل والبنك مغطّي %d/%d إجابة" % (
                        len(self.answers.get(str(cid), {})), qcount))
                    row = (name, qcount, qcount)
                else:
                    wrote = self._harvest_chapter(cid, test_type)
                    if wrote:
                        print(f"   💾 مُكتمل بالفعل — اتكتبت {wrote} إجابة من نتيجته السابقة في البنك",
                              flush=True)
                        _note(ch, "written", "مُكتمل — اتكتبت %d إجابة من نتيجته" % wrote)
                    else:
                        print("   ⏭️ مُكتمل بالفعل ومفيش نتيجة متاحة نستخرج منها إجابات — تخطّي",
                              flush=True)
                        _note(ch, "skipped", "مُكتمل ومفيش نتيجة متاحة للاستخراج")
                    row = (name, qcount, qcount)
            else:
                # البنك ناقص وعنده محاولة سابقة: نستخرج إجاباتها الأول (طلب أو اثنان)
                if not self._bank_covers(ch) and best > 0:
                    got = self._harvest_chapter(cid, test_type)
                    if got:
                        print(f"   💾 اتكتبت {got} إجابة من محاولة سابقة.", flush=True)
                row = self._solve_chapter(ch, None, None)
                if row:
                    extra = ("اتكتبت %d إجابة" % self._last_written) if self._last_written \
                        else "مفيش إجابات جديدة (البنك مغطّي)"
                    _entry = _note(ch, "written",
                                   "اتحل — الاختبار %d/%d — %s" % (row[1], row[2], extra))
                    _entry["correct"], _entry["total"] = row[1], row[2]
                    if row[1] < row[2]:
                        _entry["last_reason"] = self._last_reject_reason
                        # فصل ناقص = مشكلة بتتعاد في الجولات الجاية
                        emit_problem("chapter_failed",
                                     "الاختبار وقف عند %d/%d بعد %d محاولة"
                                     % (row[1], row[2], int(self._last_attempts or 0)),
                                     subject=self.current_course,
                                     chapter_seq=ch.get("seq"),
                                     chapter_id=self._id_key(ch.get("id")),
                                     chapter_name=name,
                                     attempts=int(self._last_attempts or 0))
                elif self._last_failed:
                    # فشل حقيقي: الفصل ده مش بيتحسب في نسبة الإنجاز
                    _note(ch, "failed", self._last_skip_reason or "فشل بدون سبب واضح")
                else:
                    _note(ch, "skipped", self._last_skip_reason or "مفيش حاجة تتكتب")
            # نسبة الإنجاز بتتحسب من الشغل اللي خلص فعلاً: فصل اتكتب أو اتخطّى
            # لسبب حقيقي (مفيش أسئلة/مُكتمل). الفصل اللي فشل ما بيتحسبش.
            last = state["report"][-1] if state["report"] else {}
            if last.get("status") in ("written", "skipped") and not self._retry_was_done:
                self.chapters_done += 1
                self._subject_stat()["chapters_done"] += 1
            with self._bank_lock:
                if not self._in_retry:
                    state["done"] += 1
                    emit_progress(self.current_course, state["done"], total_ch, name)
            if row:
                state["solved"].append(row)
            print("", flush=True)
            return row

        # المنصة تشترط ترتيبًا صارمًا: الفصل لا يُفتح إلا بعد إتمام الفصل السابق،
        # وكل محاضرة لازم تتعمل بالترتيب كمان — فالحل لازم يكون تسلسليًا بالترتيب.
        for ch in chapters:
            do_chapter(ch)

        # ------------------------------------------------------ إعادة أوتوماتيك
        # الفصل اللي فشل أو وقف ناقص بيتعاد لوحده في آخر التشغيل: 3 جولات
        # كاملة بانتظار بينها، من غير ما حد يضغط حاجة. اللي ينجح في جولة
        # بيتحسب خلص والنسبة بتتحدّث، واللي يفضل فاشل بعد التلاتة بيتسجل
        # ويتقال للمالك بالسبب.
        def _bad_entries():
            bad = []
            for r in state["report"]:
                if r.get("status") == "failed":
                    bad.append(r)
                elif r.get("status") == "written":
                    c, t = r.get("correct"), r.get("total")
                    if isinstance(c, int) and isinstance(t, int) and c < t:
                        bad.append(r)
            return bad

        _by_id = {}
        for _ch in chapters:
            _by_id[self._id_key(_ch.get("id"))] = _ch

        _rounds = max(0, int(AUTO_RETRY_ROUNDS))
        if _bad_entries() and _rounds:
            print("🔁 عندنا %d فصل محتاج إعادة — %d جولة إعادة أوتوماتيك."
                  % (len(_bad_entries()), _rounds), flush=True)
        for _rnd in range(1, _rounds + 1):
            _bad = _bad_entries()
            if not _bad or stop_requested():
                break
            _wait = float(RETRY_ROUND_DELAY) * _rnd
            print("🔁 جولة إعادة %d من %d: %d فصل — بعد %.0fث"
                  % (_rnd, _rounds, len(_bad), _wait), flush=True)
            time.sleep(_wait)
            for _entry in _bad:
                if stop_requested():
                    break
                _ch = _by_id.get(_entry.get("id"))
                if _ch is None:
                    continue
                self._in_retry = True
                self._retry_was_done = _entry.get("status") in ("written", "skipped")
                _mark = len(state["report"])
                try:
                    _chapter_work(_ch)
                except Exception as _e:
                    print("   ⚠️ إعادة الفصل %s وقعت: %s"
                          % (_entry.get("seq"), str(_e)[:120]), flush=True)
                finally:
                    self._in_retry = False
                    self._retry_was_done = False
                if len(state["report"]) > _mark:
                    _new = state["report"].pop()
                    if _entry.get("status") == "written" and _new.get("status") == "failed":
                        # كان محسوب خلص وبقى فاشل — نشيله من عدّاد الإنجاز
                        self.chapters_done = max(0, self.chapters_done - 1)
                        _st = self._subject_stat()
                        _st["chapters_done"] = max(0, int(_st.get("chapters_done") or 0) - 1)
                    _entry.clear()
                    _entry.update(_new)
                state["done"] = min(state["done"], total_ch)
                _c, _t = _entry.get("correct"), _entry.get("total")
                _ok_now = _entry.get("status") in ("written", "skipped") and not (
                    isinstance(_c, int) and isinstance(_t, int) and _c < _t)
                if _ok_now:
                    _entry["fixed_by_retry"] = _rnd
                    print("   ✅ فصل %s اتحل في جولة الإعادة %d — اتسجل خلص"
                          % (_entry.get("seq"), _rnd), flush=True)
                    emit_problem("chapter_fixed",
                                 "اتصلح أوتوماتيك في جولة الإعادة %d" % _rnd,
                                 subject=self.current_course,
                                 chapter_seq=_entry.get("seq"),
                                 chapter_id=_entry.get("id"),
                                 chapter_name=_entry.get("name", ""),
                                 attempts=int(_entry.get("attempts") or 0))
                    emit_progress(self.current_course, state["done"], total_ch,
                                  _entry.get("name", ""))
        for _entry in _bad_entries():
            _c, _t = _entry.get("correct"), _entry.get("total")
            if isinstance(_c, int) and isinstance(_t, int) and _c < _t:
                _reason = "الاختبار %d/%d — سؤال لسه مش مظبوط" % (_c, _t)
            else:
                _reason = _entry.get("detail") or "فشل بدون سبب واضح"
            _why = (_entry.get("last_reason") or self._last_reject_reason or "").strip()
            if _why:
                _reason += " — آخر سبب من المنصة: %s" % _why[:200]
            _entry["needs_owner"] = True
            if _entry.get("status") in ("written", "skipped"):
                # الفصل ما وصلش لكامل الإجابات: مش بيتحسب خلص (زي أي فصل فاشل)
                self.chapters_done = max(0, self.chapters_done - 1)
                _st = self._subject_stat()
                _st["chapters_done"] = max(0, int(_st.get("chapters_done") or 0) - 1)
            _entry["status"] = "failed"
            _entry["detail"] = "%s — لسه فاشل بعد %d جولة إعادة أوتوماتيك" % (
                _reason, _rounds)
            print("   ❗ فصل %s لسه فاشل بعد %d جولات إعادة: %s"
                  % (_entry.get("seq"), _rounds, _reason), flush=True)
            emit_problem("chapter_unresolved", _reason, subject=self.current_course,
                         chapter_seq=_entry.get("seq"), chapter_id=_entry.get("id"),
                         chapter_name=_entry.get("name", ""),
                         attempts=int(_entry.get("attempts") or 0))

        # تقرير لكل فصل: اتكتب إيه واتخطّى ليه
        if state["report"]:
            print("📋 ملخص الفصول:", flush=True)
            icons = {"written": "💾", "skipped": "⏭️", "failed": "⚠️"}
            for r in state["report"]:
                print("   %s فصل %s: %s — %s" % (
                    icons.get(r["status"], "•"), r["seq"], (r["name"] or "")[:40], r["detail"]),
                    flush=True)
            written = sum(1 for r in state["report"] if r["status"] == "written")
            skipped = sum(1 for r in state["report"] if r["status"] == "skipped")
            fixed = sum(1 for r in state["report"] if r.get("fixed_by_retry"))
            left = sum(1 for r in state["report"] if r.get("needs_owner"))
            print("   الإجمالي: %d فصل اتكتب، %d فصل اتخطّى." % (written, skipped), flush=True)
            if fixed:
                print("   ✅ اتصلح أوتوماتيك في جولات الإعادة: %d فصل." % fixed, flush=True)
            if left:
                print("   ❗ لسه محتاج تدخّل بعد %d جولات: %d فصل." % (
                    int(AUTO_RETRY_ROUNDS), left), flush=True)
        self.chapter_report = list(state["report"])
        # كام إجابة موجودة فعلاً في البنك لفصول المادة (مش اللي اتكتب في التشغيل بس)
        try:
            _bank_have = 0
            for _ch in chapters:
                _qs = self.answers.get(str(_ch.get("id")))
                if isinstance(_qs, dict):
                    _bank_have += len(_qs)
            self._subject_stat()["bank_answers"] = min(
                _bank_have, self.questions_available or _bank_have)
        except Exception:
            pass
        for _name, _st in self.subject_stats.items():
            _t = int(_st.get("chapters_total") or 0)
            _d = int(_st.get("chapters_done") or 0)
            _pct = int(_d * 100 / _t) if _t else 0
            if _t and _d < _t:
                _pct = min(_pct, 99)
            _av = int(_st.get("questions_available") or 0)
            _wr = int(_st.get("answers_written") or 0)
            _pa = int(_wr * 100 / _av) if _av else 0
            _bn = int(_st.get("bank_answers") or _wr)
            _pb = int(_bn * 100 / _av) if _av else 0
            print("📊 مادة %s: %d%% من الفصول (%d/%d) — اتكتب في التشغيل: %d · "
                  "البنك فيه %d من %d متاح (%d%%)"
                  % (_name, _pct, _d, _t, _wr, _bn, _av, _pb), flush=True)
        return state["solved"]


    def _solve_chapter(self, ch, chapter_details, lecture_progress):
        """يكمل محاضرات فصل واحد ثم يحل اختباره."""
        if stop_requested():
            raise RuntimeError("تم إيقاف التشغيل بواسطة المستخدم")
        cid, name = ch["id"], ch.get("name", "")
        qcount, test_type = ch.get("question_count", 0), ch.get("test_type", "review")
        self._last_skip_reason = ""
        self._last_written = 0
        self._last_failed = False
        self.complete_chapter_lectures(cid, chapter_details, lecture_progress)
        if qcount:
            res = self.solve_test(cid, test_type)
            if res.get("ok"):
                mark = "💎" if res["perfect"] else "✔️"
                self._last_attempts = int(res.get("attempts") or 0)
                written = res.get("written", 0)
                self._last_written = written
                note = (f" — اتكتبت {written} إجابة جديدة في البنك" if written
                        else " — البنك كان مغطّي الفصل، مفيش إجابات جديدة تتكتب")
                print(f"   {mark} الاختبار: {res['correct']}/{res['total']}{note}", flush=True)
                return (name, res["correct"], res["total"])
            reason = res.get("reason") or "لا توجد أسئلة"
            self._last_skip_reason = "مفيش أسئلة للفصل (%s)" % reason
            # "لا توجد أسئلة" = مفيش حاجة تتكتب (مش فشل). أي سبب تاني = فشل.
            self._last_failed = reason not in ("لا توجد أسئلة", "رد المنصة غير متوقع") \
                and "لا توجد أسئلة" not in str(reason)
            print(f"   {'⚠️ فشل' if self._last_failed else '⏭️ تخطّي'} الاختبار: "
                  f"{self._last_skip_reason}", flush=True)
            return None
        self._last_skip_reason = "الفصل مالوش اختبار (question_count=0) — مفيش إجابات تتكتب"
        print("   ℹ️ لا يوجد اختبار لهذا الفصل — مفيش إجابات تتكتب", flush=True)
        return None

    # ------------------------------------------------------------------ main
    def run(self, student_id=None, password=None, courses=None, close_pause=5):
        if courses:
            self.courses = courses
        # حالة نظيفة لكل تشغيل: مفيش قسم أو مسار أو جلسة متكاشة من تشغيل سابق،
        # عشان أول تشغيل يتصرف بالظبط زي التاني.
        self._section_id = None
        self._course_code = ""
        self._opener_cache = None
        self._turbo_courses = set()
        self._last_skip_reason = ""
        self.start()
        try:
            try:
                self.login(student_id, password)
            except RuntimeError as e:
                # بيانات غلط: مفيش فايدة من المتصفح — نرجّع الخطأ فورًا.
                if isinstance(e, LoginError):
                    raise
                # فشل الدخول السريع → محاولة بمتصفح حقيقي قبل إعلان الفشل
                if not self.turbo or not self._enter_browser_mode(student_id, password):
                    raise
            for name in self.courses:
                try:
                    self.enter_course(name)
                except RuntimeError:
                    # المسار السريع معرفش يحدّد/يختار المادة → ندخل عبر المتصفح.
                    # لكن لو محددين لغة (الخيار الثاني) منقدرش نضمن إن بوابة Qureo
                    # هتفتح نفس نسخة المسار (عربي/إنجليزي)، فالأفضل نفشل برسالة
                    # واضحة بدل ما نحل مسار بلغة تانية بالغلط.
                    if self.lang or not self.turbo or not self._enter_browser_mode(student_id, password):
                        raise
                    self._enter_course_native(name)
                if self.turbo and self._course_code:
                    if self._course_code in self._turbo_courses:
                        print(f"⏭️ مسار {name}: نفس المسار ({self._course_code}) — تم حله من قبل.", flush=True)
                        continue
                    self._turbo_courses.add(self._course_code)
                print("\n" + "=" * 60, flush=True)
                self.current_course = name
                solved = self.solve_course()
                _uniq = {}
                for _row in solved:
                    _uniq[_row[0]] = _row
                solved = list(_uniq.values())
                perfect = sum(1 for _, c, t in solved if t and c == t)
                print("=" * 60, flush=True)
                print(f"✨ اكتمل مسار {name}! الفصول المنجزة: {len(solved)} (كاملة: {perfect})", flush=True)
                print("=" * 60, flush=True)
        finally:
            if close_pause and self.browser is not None:
                print(f"\n🖐️ سيتم إغلاق المتصفح خلال {close_pause} ثوانٍ...", flush=True)
                time.sleep(close_pause)
            try:
                if self.browser is not None:
                    self.browser.close()
            except Exception:
                pass
            try:
                if self.context is not None and self.browser is None:
                    self.context.dispose()
            except Exception:
                pass
            try:
                self.playwright.stop()
            except Exception:
                pass


if __name__ == "__main__":
    QureoSolver(headless=False).run()