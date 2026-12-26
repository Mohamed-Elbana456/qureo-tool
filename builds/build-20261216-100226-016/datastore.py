# -*- coding: utf-8 -*-
"""كتابة وقراءة آمنة لملفات بيانات الأدوات (JSON).

ليه الملف ده موجود؟
-------------------
الطريقة القديمة كانت: `open(path + ".tmp", "w")` ثم `json.dump` ثم `os.replace`.
شكلها آمنة، لكن فيها أربع ثغرات اتسببت في إن ملفات البيانات تتلف:

1) اسم الملف المؤقت ثابت ومشترك (`qureo_answers.json.tmp` لكل العمليات).
   لو عمليتين كتبوا في نفس الوقت (حسابين بيحلوا بالتوازي، أو نسختين من التطبيق)،
   الاتنين بيفتحوا نفس الملف المؤقت، وواحدة بتستبدله في مكان الملف الأساسي
   والتانية لسه بتكتب فيه. بعد الاستبدال، مقبض الملف (fd) بتاع التانية بقى
   بيشاور على الملف الأساسي نفسه — فأول ما تكمّل كتابة، بتكتب جوه الملف
   الأساسي وتخلّيه تالف أو ناقص.
2) مفيش fsync. الاستبدال بيتسجل، لكن البيانات نفسها ممكن ما تكون وصلتش للقرص،
   فلو التطبيق اتقتل (أو الموبايل قفل) بيفضل ملف بحجم صفر أو نص بيانات.
3) مفيش قفل بين العمليات، فالحفظ بيقرأ الملف ويضيف عليه ويكتب — قراءتين
   متوازيتين بيمسحوا إجابات بعض (فقدان صامت).
4) مفيش نسخة احتياطية ولا إصلاح: أي ملف تالف بيتقرأ كـ {} وبيتكتب فاضي في
   الحفظ اللي بعده، فتضيع الإجابات نهائيًا.

الحل هنا:
- ملف مؤقت باسم فريد لكل عملية/خيط (مستحيل يتصادم).
- fsync للملف وللمجلد قبل وبعد الاستبدال.
- تحقق من صحة المحتوى قبل الاستبدال (مفيش ملف تالف بيتحط مكان السليم).
- قفل flock لكل ملف (بين العمليات) + قفل داخل العملية، بيتغلّف حوالين
  القراءة والتعديل والكتابة كلهم.
- نسخة احتياطية `*.bak` لآخر نسخة سليمة، والقراءة بتصلّح نفسها منها.
- البيانات بتتخزن في مجلد خاص بـ Termux بدل /sdcard لو التطبيق متفوّت هناك
  (التخزين المشترك على أندرويد مش ذرّي أصلاً).

الاستخدام:
    import datastore
    data = datastore.read_json(path, {})                  # قراءة بتصلّح نفسها
    datastore.write_json(path, data)                      # كتابة ذرّية
    datastore.update_json(path, lambda d: d, {})          # قراءة+تعديل+كتابة مقفولة
"""
import errno
import json
import os
import random
import shutil
import threading
import time

try:
    import fcntl
except ImportError:  # ويندوز أو بيئة بدون fcntl
    fcntl = None

__all__ = [
    "read_json", "write_json", "update_json", "file_lock",
    "data_dir", "data_path", "startup_check", "check_file",
]

LOCK_TIMEOUT = 25.0      # ثواني — بعدها نكمل من غير قفل أحسن ما التطبيق يعلّق
KEEP_CORRUPT = 3         # كام نسخة من الملفات التالفة نحتفظ بها للفحص
_FSYNC_WARNED = set()

_guard = threading.Lock()
_locks = {}              # path -> RLock (قفل داخل العملية)
_tls = threading.local()  # مسار الملفات المقفولة حاليًا في الخيط ده


# ------------------------------------------------------------------ أدوات مساعدة
def _thread_lock(path):
    with _guard:
        lk = _locks.get(path)
        if lk is None:
            lk = threading.RLock()
            _locks[path] = lk
        return lk


def _held_paths():
    if not hasattr(_tls, "held"):
        _tls.held = {}
    return _tls.held


def _dir_of(path):
    return os.path.dirname(os.path.abspath(path)) or "."


def _fsync_dir(directory):
    """تثبيت مجلد على القرص بعد الاستبدال (مش مدعوم على كل أنظمة الملفات)."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _fsync_file(f):
    try:
        os.fsync(f.fileno())
    except OSError as e:
        # على التخزين المشترك في أندرويد ممكن fsync يرفض — بنكمل ونطبع تحذير مرة واحدة
        if str(e) not in _FSYNC_WARNED:
            _FSYNC_WARNED.add(str(e))
            print("[data] تحذير: fsync مش مدعوم هنا (%s) — البيانات هتتحفظ بالطريقة العادية." % e)


def _unique_tmp(path):
    base = os.path.basename(path)
    return os.path.join(
        _dir_of(path),
        ".%s.%d.%d.%06d.tmp" % (base, os.getpid(), threading.get_ident(), random.randrange(1000000)),
    )


def _loads(raw):
    """يفك JSON ويتأكد إنه مش فاضي. بيرمي استثناء لو الملف تالف."""
    if raw is None:
        raise ValueError("لا توجد بيانات")
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else str(raw)
    if not text.strip():
        raise ValueError("الملف فاضي (0 بايت)")
    return json.loads(text)


def _read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


# ------------------------------------------------------------------ القفل
class file_lock(object):
    """قفل ملف: RLock داخل العملية + flock بين العمليات. قابل لإعادة الدخول."""

    def __init__(self, path, timeout=LOCK_TIMEOUT):
        self.path = os.path.abspath(path)
        self.timeout = timeout
        self._rl = None
        self._fd = None
        self._nested = False

    def __enter__(self):
        held = _held_paths()
        if held.get(self.path):
            held[self.path] += 1
            self._nested = True
            return self
        self._rl = _thread_lock(self.path)
        self._rl.acquire()
        held[self.path] = 1
        if fcntl is None:
            return self
        try:
            os.makedirs(_dir_of(self.path), exist_ok=True)
            self._fd = os.open(self.path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
        except OSError:
            self._fd = None
            return self
        deadline = time.time() + self.timeout
        while True:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                    return self
                if time.time() > deadline:
                    # عمليه تانية ماسكة الملف من زمان — نكمل بالكتابة الذرّية وحدها
                    return self
                time.sleep(0.05)

    def __exit__(self, *exc):
        held = _held_paths()
        if self._nested:
            held[self.path] = max(0, held.get(self.path, 1) - 1)
            return False
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        held[self.path] = 0
        if self._rl is not None:
            try:
                self._rl.release()
            except RuntimeError:
                pass
            self._rl = None
        return False


# ------------------------------------------------------------------ كتابة
def _atomic_write_bytes(path, raw):
    directory = _dir_of(path)
    os.makedirs(directory, exist_ok=True)
    tmp = _unique_tmp(path)
    try:
        with open(tmp, "wb") as f:
            f.write(raw)
            f.flush()
            _fsync_file(f)
        os.replace(tmp, path)
        _fsync_dir(directory)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _backup(path, raw):
    """بيحفظ نسخة احتياطية من المحتوى السليم الحالي قبل الاستبدال."""
    if raw is None:
        return
    try:
        _loads(raw)          # نتأكد إن اللي بنحفظه سليم فعلاً
    except Exception:
        return               # الملف الحالي تالف — منلمسش النسخة الاحتياطية السليمة
    try:
        _atomic_write_bytes(path + ".bak", raw)
    except OSError:
        pass


def write_json(path, obj, indent=1, compact=False, log=None, skip_if_same=True):
    """كتابة ذرّية آمنة. بيرجع True لو الملف اتكتب فعلاً.

    indent=1 هو نفس تنسيق الملفات القديمة (qureo_answers.json / spx_game_results.json)،
    و compact=True للبنوك اللي كانت بتتكتب في سطر واحد (spx_api_bank*.json).
    """
    path = os.path.abspath(path)
    if compact:
        text = json.dumps(obj, ensure_ascii=False)
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=indent)
    raw = text.encode("utf-8")
    _loads(raw)              # تحقق أخير: مفيش محتوى تالف بيتكتب

    with file_lock(path):
        if skip_if_same and os.path.exists(path):
            try:
                if _read_bytes(path) == raw:
                    return False
            except OSError:
                pass
        old = None
        if os.path.exists(path):
            try:
                old = _read_bytes(path)
            except OSError:
                old = None
        _backup(path, old)
        _atomic_write_bytes(path, raw)
    return True


def update_json(path, mutator, default=None, indent=1, compact=False, log=None):
    """قراءة + تعديل + كتابة تحت قفل واحد — مفيش فقدان تحديثات من عملية تانية."""
    path = os.path.abspath(path)
    with file_lock(path):
        current = read_json(path, default, log=log)
        new = mutator(current)
        if new is None:
            new = current
        write_json(path, new, indent=indent, compact=compact, log=log)
        return new


# ------------------------------------------------------------------ قراءة وإصلاح
def _quarantine(path, log=None):
    """بيحفظ نسخة من الملف التالف للفحص (آخر KEEP_CORRUPT نسخ فقط)."""
    try:
        raw = _read_bytes(path)
    except OSError:
        return None
    if not raw:
        return None
    dest = "%s.corrupt-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    n = 2
    while os.path.exists(dest):
        dest = "%s.corrupt-%s-%d" % (path, time.strftime("%Y%m%d-%H%M%S"), n)
        n += 1
    try:
        _atomic_write_bytes(dest, raw)
    except OSError:
        return None
    _prune_corrupt(path)
    return dest


def _prune_corrupt(path):
    directory = _dir_of(path)
    prefix = os.path.basename(path) + ".corrupt-"
    try:
        names = sorted(n for n in os.listdir(directory) if n.startswith(prefix))
    except OSError:
        return
    for name in names[:-KEEP_CORRUPT]:
        try:
            os.remove(os.path.join(directory, name))
        except OSError:
            pass


def check_file(path):
    """(سليم؟, رسالة, البيانات) — بدون أي تعديل على الملفات."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        return False, "الملف غير موجود", None
    try:
        data = _loads(_read_bytes(path))
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e), None
    if not isinstance(data, dict):
        return False, "نوع غير متوقع (%s)" % type(data).__name__, None
    return True, "سليم", data


def read_json(path, default=None, log=None, repair=True):
    """قراءة JSON. لو الملف تالف بيرجّع النسخة الاحتياطية ويصلّح الملف الأساسي."""
    path = os.path.abspath(path)
    if default is None:
        default = {}
    bak = path + ".bak"

    ok, err, data = check_file(path)
    if ok:
        return data
    if not os.path.exists(path) and not os.path.exists(bak):
        return default          # أول تشغيل — مفيش ملف لسه

    # الملف موجود لكن تالف (أو فاضي)
    if os.path.exists(path):
        saved = _quarantine(path, log)
        if log:
            log("⚠️ ملف البيانات تالف (%s): %s%s" % (
                os.path.basename(path), err,
                " — اتحفظت نسخة منه في %s" % os.path.basename(saved) if saved else ""))

    ok_bak, err_bak, bak_data = check_file(bak)
    if ok_bak and repair:
        try:
            with file_lock(path):
                _atomic_write_bytes(path, _read_bytes(bak))
            if log:
                log("✅ تم استرجاع %s من النسخة الاحتياطية (%d عنصر)." % (
                    os.path.basename(path), len(bak_data) if hasattr(bak_data, "__len__") else 0))
            return bak_data
        except OSError as e:
            if log:
                log("⚠️ تعذّر استرجاع النسخة الاحتياطية: %s" % e)
            return bak_data
    if ok_bak:
        return bak_data

    if log:
        log("⛔ %s تالف ومفيش نسخة احتياطية سليمة (%s) — هنبدأ من جديد." % (
            os.path.basename(path), err_bak))
    return default


# ------------------------------------------------------------------ مكان البيانات
_SHARED_PREFIXES = (
    "/sdcard", "/storage/emulated", "/storage/sdcard", "/mnt/sdcard", "/mnt/media_rw", "/storage/self",
)


def is_shared_storage(path):
    """هل المسار على التخزين المشترك بتاع أندرويد (/sdcard)؟"""
    try:
        real = os.path.realpath(os.path.abspath(path))
    except OSError:
        real = os.path.abspath(path)
    ext = os.environ.get("EXTERNAL_STORAGE") or ""
    for prefix in _SHARED_PREFIXES:
        if real == prefix or real.startswith(prefix + os.sep):
            return True
    if ext and (real == ext or real.startswith(ext + os.sep)):
        return True
    return False


def _home():
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    if not home or home == "~" or not os.path.isdir(home):
        return None
    return home


_migrated = set()
_migrate_guard = threading.Lock()


def data_dir(app_dir):
    """مجلد البيانات: متغير البيئة QURESOLVE_DATA_DIR، وإلا مجلد خاص لو إحنا على /sdcard."""
    env = os.environ.get("QURESOLVE_DATA_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    app_dir = os.path.abspath(app_dir)
    if is_shared_storage(app_dir):
        home = _home()
        if home:
            return os.path.join(home, ".qureo_solver_data")
    return app_dir


def data_path(app_dir, name, log=None):
    """مسار ملف بيانات، مع نقل تلقائي من /sdcard لأول تشغيل بعد التحديث."""
    app_dir = os.path.abspath(app_dir)
    target_dir = data_dir(app_dir)
    if target_dir == app_dir:
        return os.path.join(app_dir, name)
    dest = os.path.join(target_dir, name)
    key = dest
    with _migrate_guard:
        if key in _migrated:
            return dest
        _migrated.add(key)
    src = os.path.join(app_dir, name)
    if not os.path.exists(src):
        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError:
            pass
        return dest
    # نقل أول مرة: بنقرا الملف القديم (بإصلاح لو تالف) ونكتبه في المكان الجديد.
    # القفل + إعادة الفحص جوه القفل ضروريين: لو نسختين من التطبيق بدأوا مع
    # بعض، التانية كانت بتكتب النسخة القديمة فوق أول حفظ للنسخة الأولى.
    try:
        with file_lock(dest):
            if os.path.exists(dest):
                # الملف موجود في المكان الجديد — بس لو تلف ومفيش نسخة احتياطية
                # سليمة، بنرجّعه من النسخة القديمة (أول تشغيل بعد التحديث).
                ok, _err, _d = check_file(dest)
                if ok or os.path.exists(dest + ".bak"):
                    return dest
                ok_src, _e2, _d2 = check_file(src)
                if ok_src:
                    if log:
                        log("🩹 %s في المجلد الجديد تالف — استرجاعه من النسخة القديمة." % name)
                    data = read_json(src, {}, log=log)
                    write_json(dest, data, log=log)
                return dest
            data = read_json(src, {}, log=log)
            write_json(dest, data, log=log)
        if log:
            log("📦 تم نقل بيانات %s إلى %s (المكان القديم اتساب زي ما هو)." % (name, target_dir))
    except Exception as e:
        if log:
            log("⚠️ تعذّر نقل %s: %s — هنشتغل على الملف القديم." % (name, e))
        return src
    return dest


def cleanup_stale_temps(path, max_age=3600):
    """بيشيل الملفات المؤقتة القديمة اللي سابتها عملية اتقتلت في نص الكتابة.

    أسماء الملفات المؤقتة فريدة، فمفيش خطر إن واحدة منها تتستخدم تاني — بس
    بننضّفها عشان المجلد ما يتكوّمش بملفات ميتة.
    """
    directory = _dir_of(path)
    prefix = ".%s." % os.path.basename(path)
    removed = 0
    try:
        names = os.listdir(directory)
    except OSError:
        return 0
    now = time.time()
    for name in names:
        if not (name.startswith(prefix) and name.endswith(".tmp")):
            continue
        full = os.path.join(directory, name)
        try:
            if now - os.path.getmtime(full) > max_age:
                os.remove(full)
                removed += 1
        except OSError:
            pass
    return removed


def startup_check(paths, log=None):
    """فحص سريع لكل ملفات البيانات عند بدء التشغيل + إصلاح من النسخة الاحتياطية."""
    report = []
    for path in paths:
        try:
            cleanup_stale_temps(path)
        except Exception:
            pass
        name = os.path.basename(path)
        if not os.path.exists(path) and not os.path.exists(path + ".bak"):
            report.append((name, "جديد"))
            continue
        ok, err, _ = check_file(path)
        if ok:
            report.append((name, "سليم"))
            continue
        read_json(path, {}, log=log)      # بيصلّح من .bak
        ok2, err2, _ = check_file(path)
        report.append((name, "اتصلّح من النسخة الاحتياطية" if ok2 else "تالف (%s)" % err))
    if log:
        if paths:
            log("🗂️ مجلد البيانات: %s" % _dir_of(paths[0]))
        for name, state in report:
            if state not in ("سليم", "جديد"):
                log("   %s: %s" % (name, state))
    return report
