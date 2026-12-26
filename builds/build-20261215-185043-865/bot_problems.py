# -*- coding: utf-8 -*-
"""سجل المشاكل: كل سؤال رفضته المنصة، كل فصل فشل، وملخص كل عملية.

ملف واحد بيتكتب كتابة ذرّية (datastore.update_json) عشان ما يتلفش لو
الموبايل قطع البوت في نص الكتابة، وكل حاجة بتتحفظ بالتاريخ عشان تقرير اليوم.
"""
import os
import time

import bot_store
import datastore

MAX_EVENTS = 500
MAX_RUNS = 100

KIND_LABELS = {
    "question_rejected": "سؤال مرفوض",
    "chapter_failed": "فصل فشل",
    "run_failed": "العملية فشلت",
    "login_failed": "دخول فشل",
}


def path():
    return os.path.join(bot_store.DATA_ROOT, "problems.json")


def today(ts=None):
    return time.strftime("%Y-%m-%d", time.localtime(ts or time.time()))


def _load():
    data = datastore.read_json(path(), {"events": [], "runs": []})
    if not isinstance(data, dict):
        data = {}
    ev = data.get("events")
    runs = data.get("runs")
    return {"events": ev if isinstance(ev, list) else [],
            "runs": runs if isinstance(runs, list) else []}


def add(kind, reason="", **fields):
    """تسجيل مشكلة واحدة. بيرجع الإدخال اللي اتسجل."""
    entry = {"kind": str(kind), "ts": time.time(), "reason": str(reason or "")[:400]}
    entry["day"] = today(entry["ts"])
    for key in ("uid", "subject", "chapter_seq", "chapter_id", "chapter_name",
                "status", "attempts", "question_id", "answer_kind"):
        if fields.get(key) is not None:
            entry[key] = fields[key]
    entry.setdefault("uid", 0)
    entry.setdefault("subject", "")
    entry.setdefault("chapter_seq", None)

    def _mut(data):
        if not isinstance(data, dict):
            data = {}
        events = data.get("events") if isinstance(data.get("events"), list) else []
        events.append(entry)
        data["events"] = events[-MAX_EVENTS:]
        if not isinstance(data.get("runs"), list):
            data["runs"] = []
        return data

    datastore.update_json(path(), _mut, {"events": [], "runs": []})
    return entry


def save_run(run):
    """ملخص عملية واحدة (فصولها ومحاولاتها) — بيتكتب مرة واحدة في آخر الشغل."""
    run = dict(run or {})
    run["ts"] = run.get("ts") or time.time()
    run["day"] = today(run["ts"])

    def _mut(data):
        if not isinstance(data, dict):
            data = {}
        runs = data.get("runs") if isinstance(data.get("runs"), list) else []
        runs.append(run)
        data["runs"] = runs[-MAX_RUNS:]
        if not isinstance(data.get("events"), list):
            data["events"] = []
        return data

    datastore.update_json(path(), _mut, {"events": [], "runs": []})
    return run


def events(day=None, uid=None, limit=20):
    out = []
    for e in _load()["events"]:
        if not isinstance(e, dict):
            continue
        if day is not None and e.get("day") != day:
            continue
        if uid is not None and int(e.get("uid") or 0) != int(uid):
            continue
        out.append(e)
    out.reverse()
    return out[:max(1, int(limit or 20))]


def runs(day=None, uid=None, limit=20):
    out = []
    for r in _load()["runs"]:
        if not isinstance(r, dict):
            continue
        if day is not None and r.get("day") != day:
            continue
        if uid is not None and int(r.get("uid") or 0) != int(uid):
            continue
        out.append(r)
    out.reverse()
    return out[:max(1, int(limit or 20))]


def last_failed_run(uid):
    """آخر عملية لمستخدم فيها فصول فاشلة (اللي زرار الإعادة بيشتغل عليها)."""
    for r in runs(uid=uid, limit=MAX_RUNS):
        if r.get("failed"):
            return r
    return None


def users_with_failures():
    """لكل مستخدم عنده فصول فاشلة: آخر عملية فاشلة بتاعته."""
    out = {}
    for r in runs(limit=MAX_RUNS):
        uid = int(r.get("uid") or 0)
        if not uid or not r.get("failed") or uid in out:
            continue
        out[uid] = r
    return out


def day_report(day=None):
    """تقرير اليوم: عدد الأخطاء، الفصل الأكثر تكرارًا، متوسط المحاولات."""
    day = day or today()
    data = _load()
    ev = [e for e in data["events"] if isinstance(e, dict) and e.get("day") == day]
    runs_today = [r for r in data["runs"] if isinstance(r, dict) and r.get("day") == day]
    questions = sum(1 for e in ev if e.get("kind") == "question_rejected")
    chapters = sum(1 for e in ev if e.get("kind") == "chapter_failed")
    counts = {}
    for e in ev:
        if e.get("chapter_seq") is None:
            continue
        key = (str(e.get("subject") or ""), int(e.get("chapter_seq") or 0))
        counts[key] = counts.get(key, 0) + 1
    top = None
    if counts:
        (subj, seq), n = max(counts.items(), key=lambda kv: kv[1])
        top = {"subject": subj, "seq": seq, "count": n}
    attempts = []
    for r in runs_today:
        for ch in (r.get("chapters") or []):
            try:
                a = int(ch.get("attempts") or 0)
            except (TypeError, ValueError):
                a = 0
            if a > 0:
                attempts.append(a)
    avg = (sum(attempts) / float(len(attempts))) if attempts else 0.0
    return {"day": day, "errors": len(ev), "questions": questions,
            "chapters": chapters, "top": top, "avg_attempts": avg,
            "attempt_samples": len(attempts), "runs": len(runs_today)}
