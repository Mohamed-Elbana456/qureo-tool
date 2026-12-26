# -*- coding: utf-8 -*-
"""حالة البوت: التوكن، القائمة المسموحة، حالة كل مستخدم، وملفات كل مستخدم.

كل الكتابة بتمر على datastore (ذرّية + قفل + نسخة احتياطية)، وكل ملف فيه
أسرار بيتكتب بصلاحية 0600.
"""
import json
import os
import re
import threading
import time

import datastore

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_ROOT = datastore.data_dir(APP_DIR)

TOKEN_FILE = os.path.join(DATA_ROOT, "bot_token.txt")
ADMIN_FILE = os.path.join(DATA_ROOT, "bot_admin.txt")
SETTINGS_FILE = os.path.join(DATA_ROOT, "bot_settings.json")
STATS_FILE = os.path.join(DATA_ROOT, "bot_stats.json")
STATE_FILE = os.path.join(DATA_ROOT, "bot_state.json")
ALLOW_FILE = os.path.join(DATA_ROOT, "bot_allow.json")

_lock = threading.RLock()


def ensure_dirs():
    try:
        os.makedirs(DATA_ROOT, exist_ok=True)
        os.chmod(DATA_ROOT, 0o700)
    except OSError:
        pass
    users = os.path.join(DATA_ROOT, "users")
    try:
        os.makedirs(users, exist_ok=True)
    except OSError:
        pass


def _chmod_private(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# ------------------------------------------------------------------ التوكن
def load_token():
    """التوكن من متغير البيئة أو من bot_token.txt في أي مكان معروف. مفيش توكن في الكود."""
    env = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    if env:
        return env
    value, _path = _find_file("bot_token.txt")
    return value


def save_token(token):
    """يحفظ التوكن (لو جاي من الـ vault) بصلاحية 0600."""
    ensure_dirs()
    token = (token or "").strip()
    with _lock:
        tmp = TOKEN_FILE + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (token + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, TOKEN_FILE)
        _chmod_private(TOKEN_FILE)


def token_hint():
    """وصف مختصر لمصدر التوكن — للوج، بدون أي جزء من التوكن."""
    if (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip():
        return "متغير البيئة TELEGRAM_BOT_TOKEN"
    if os.path.exists(TOKEN_FILE):
        try:
            size = os.path.getsize(TOKEN_FILE)
            mode = oct(os.stat(TOKEN_FILE).st_mode & 0o777)
        except OSError:
            return TOKEN_FILE
        return "%s (%d بايت، %s)" % (TOKEN_FILE, size, mode)
    return "مش موجود"


# ------------------------------------------------------------------ القائمة المسموحة
def load_allow():
    data = datastore.read_json(ALLOW_FILE, {"owner": 0, "ids": []})
    if not isinstance(data, dict):
        data = {"owner": 0, "ids": []}
    ids = [int(x) for x in (data.get("ids") or []) if str(x).strip().lstrip("-").isdigit()]
    owner = int(data.get("owner") or 0)
    env_ids = os.environ.get("BOT_ALLOW_IDS") or ""
    for part in re.split(r"[,\s]+", env_ids):
        if part.strip().lstrip("-").isdigit():
            ids.append(int(part))
    if owner and owner not in ids:
        ids.insert(0, owner)
    return {"owner": owner, "ids": sorted(set(ids))}


def save_allow(data):
    ensure_dirs()
    with _lock:
        datastore.write_json(ALLOW_FILE, data)
        _chmod_private(ALLOW_FILE)


def is_allowed(uid):
    allow = load_allow()
    if not allow["ids"]:
        # أول مستخدم يستخدم البوت بيبقى المالك — يسهّل الإعداد الأول
        return True
    return int(uid) in allow["ids"]


def claim_owner(uid):
    """أول واحد يتكلم بيبقى المالك (لو لسه مفيش قائمة)."""
    allow = load_allow()
    if not allow["ids"]:
        save_allow({"owner": int(uid), "ids": [int(uid)]})
        return True
    return False


def add_user(uid):
    allow = load_allow()
    ids = list(allow["ids"])
    if int(uid) not in ids:
        ids.append(int(uid))
        save_allow({"owner": allow["owner"] or int(uid), "ids": sorted(ids)})
        return True
    return False


def remove_user(uid):
    allow = load_allow()
    ids = [i for i in allow["ids"] if i != int(uid)]
    if len(ids) != len(allow["ids"]):
        save_allow({"owner": allow["owner"], "ids": ids})
        return True
    return False


def is_owner(uid):
    return int(uid) == int(load_allow().get("owner") or 0)


# ------------------------------------------------------------------ حالة المستخدمين
EMPTY_STATE = {"users": {}}


def load_state():
    data = datastore.read_json(STATE_FILE, {"users": {}})
    if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
        data = {"users": {}}
    return data


def get_user(uid):
    with _lock:
        return dict(load_state()["users"].get(str(uid)) or {})


def set_user(uid, **fields):
    """تحديث حقول مستخدم — كتابة ذرّية تحت قفل."""
    ensure_dirs()

    def _merge(state):
        if not isinstance(state, dict):
            state = {"users": {}}
        users = state.setdefault("users", {})
        rec = users.setdefault(str(uid), {})
        rec["updated"] = time.time()
        for k, v in fields.items():
            if v is None:
                rec.pop(k, None)
            else:
                rec[k] = v
        return state

    with _lock:
        datastore.update_json(STATE_FILE, _merge, {"users": {}})
        _chmod_private(STATE_FILE)


def all_users():
    with _lock:
        return dict(load_state()["users"])


# ------------------------------------------------------------------ ملفات كل مستخدم
def user_dir(uid):
    """مجلد بيانات مستخدم — بنك إجاباته لوحده، منفصل عن أي حد تاني."""
    d = os.path.join(DATA_ROOT, "users", str(int(uid)))
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def user_bank(uid, name="qureo_answers.json"):
    return os.path.join(user_dir(uid), name)


def wipe_user(uid):
    """مسح بيانات مستخدم (لو طلب) — الإجابات والحالة."""
    import shutil
    d = os.path.join(DATA_ROOT, "users", str(int(uid)))
    shutil.rmtree(d, ignore_errors=True)
    with _lock:

        def _merge(state):
            if isinstance(state, dict) and isinstance(state.get("users"), dict):
                state["users"].pop(str(uid), None)
            return state

        datastore.update_json(STATE_FILE, _merge, {"users": {}})


# ------------------------------------------------------------------ الأدمن
def data_roots():
    """كل الأماكن اللي ممكن تكون فيها ملفات البوت (مرتبة).

    مش كل الناس بتحط الملفات في نفس المكان: اللي بيشغّل من مجلد التطبيق،
    واللي من ~/.qureo_solver_data، واللي من QURESOLVE_DATA_DIR. بنبص في
    التلاتة، عشان ملف التوكن أو الأدمن ما يضيعش.
    """
    roots = []
    for path in (DATA_ROOT, APP_DIR,
                 os.path.join(os.path.expanduser("~"), ".qureo_solver_data"),
                 os.environ.get("QURESOLVE_DATA_DIR") or ""):
        if not path:
            continue
        try:
            full = os.path.abspath(os.path.expanduser(str(path)))
        except Exception:
            continue
        if full not in roots:
            roots.append(full)
    return roots


def _find_file(name):
    """أول ملف بالاسم ده في أي مكان من أماكن البيانات: (محتوى, مسار) أو ("", "")."""
    for root in data_roots():
        path = os.path.join(root, name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                value = f.read().strip()
            if value:
                return value, path
        except OSError:
            continue
    return "", ""


def admin_paths():
    """كل المسارات اللي بندوّر فيها على ملف الأدمن."""
    return [os.path.join(root, "bot_admin.txt") for root in data_roots()]


def admin_source():
    """(المعرّف, المسار أو "BOT_ADMIN_ID") — صفر لو اللوحة مقفولة."""
    env = (os.environ.get("BOT_ADMIN_ID") or "").strip()
    if env.lstrip("-").isdigit():
        return int(env), "BOT_ADMIN_ID"
    value, path = _find_file("bot_admin.txt")
    if value and value.lstrip("-").isdigit():
        return int(value), path
    return 0, ""


def admin_id():
    """معرّف المالك/الأدمن — من متغير البيئة أو من bot_admin.txt في أي مكان معروف.

    مفيش قيمة ثابتة في الكود. لو مش موجود: لوحة التحكم بتفضل مقفولة خالص.
    """
    return admin_source()[0]


def admin_status_line():
    """سطر واحد يتطبع أول التشغيل: اللوحة شغالة (وبأي معرّف) ولا مقفولة وفين دوّرنا."""
    uid, path = admin_source()
    if uid:
        return "🛠 لوحة التحكم: شغالة ✅ — الأدمن %d (من %s)" % (uid, path)
    return ("🛠 لوحة التحكم: مقفولة — مفيش bot_admin.txt فيه رقم. دوّرت في: %s "
            "(أو حط BOT_ADMIN_ID في البيئة)" % "، ".join(admin_paths()))


def save_admin(uid):
    ensure_dirs()
    with _lock:
        with open(ADMIN_FILE, "w", encoding="utf-8") as f:
            f.write("%d\n" % int(uid))
        _chmod_private(ADMIN_FILE)


# ------------------------------------------------------------------ الإعدادات
DEFAULT_SETTINGS = {"max_running": 3, "paused": False,
                    "chapter_attempts": 10, "question_retries": 5}


def load_settings():
    data = datastore.read_json(SETTINGS_FILE, dict(DEFAULT_SETTINGS))
    if not isinstance(data, dict):
        data = dict(DEFAULT_SETTINGS)
    out = dict(DEFAULT_SETTINGS)
    try:
        out["max_running"] = max(1, min(6, int(data.get("max_running") or 3)))
    except (TypeError, ValueError):
        out["max_running"] = 3
    out["paused"] = bool(data.get("paused"))
    try:
        out["chapter_attempts"] = max(1, min(20, int(data.get("chapter_attempts") or 10)))
    except (TypeError, ValueError):
        out["chapter_attempts"] = 10
    try:
        out["question_retries"] = max(1, min(10, int(data.get("question_retries") or 5)))
    except (TypeError, ValueError):
        out["question_retries"] = 5
    return out


def save_settings(**fields):
    ensure_dirs()

    def _merge(cur):
        if not isinstance(cur, dict):
            cur = dict(DEFAULT_SETTINGS)
        for k, v in fields.items():
            cur[k] = v
        return cur

    with _lock:
        datastore.update_json(SETTINGS_FILE, _merge, dict(DEFAULT_SETTINGS))
        _chmod_private(SETTINGS_FILE)
    return load_settings()


# ------------------------------------------------------------------ إحصائيات اليوم
def _today():
    return time.strftime("%Y-%m-%d")


def load_stats():
    data = datastore.read_json(STATS_FILE, {})
    if not isinstance(data, dict) or data.get("day") != _today():
        return {"day": _today(), "runs": 0, "failed": 0, "seconds": 0}
    return data


def save_stats(stats):
    ensure_dirs()
    stats = dict(stats or {})
    stats["day"] = _today()
    with _lock:
        datastore.write_json(STATS_FILE, stats)
        _chmod_private(STATS_FILE)
    return stats
