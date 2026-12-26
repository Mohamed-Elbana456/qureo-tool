# -*- coding: utf-8 -*-
"""عميل Telegram Bot API بسيط (مكتبة قياسية فقط).

- كل نداء له مهلة وإعادة محاولة للأخطاء المؤقتة.
- التوكن ما بيتطبعش ولا بيتكتب في أي لوج: الرسائل بتتكلم عن "التوكن" بس.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")
USER_AGENT = "QureoBot/1.0 (+termux)"


class TelegramError(Exception):
    def __init__(self, message, code=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class Tg:
    """غلاف رقيق حوالين Bot API."""

    def __init__(self, token, api_base=None, log=None):
        self.token = (token or "").strip()
        self.api_base = (api_base or API_BASE).rstrip("/")
        self._log = log or (lambda m: None)

    # ---------------------------------------------------------------- نداء
    def call(self, method, _timeout=35, retries=2, **params):
        """نداء Bot API. _timeout = مهلة HTTP (منفصلة عن باراميتر timeout بتاع
        getUpdates اللي هو مدة الانتظار على السيرفر)."""
        url = "%s/bot%s/%s" % (self.api_base, self.token, method)
        body = json.dumps(params, ensure_ascii=False).encode("utf-8") if params else b"{}"
        last = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=body, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("User-Agent", USER_AGENT)
            try:
                with urllib.request.urlopen(req, timeout=_timeout) as r:
                    raw = r.read()
                data = json.loads(raw.decode("utf-8", "replace"))
                if data.get("ok"):
                    return data.get("result")
                desc = str(data.get("description") or "خطأ غير معروف")
                code = data.get("error_code")
                retry_after = (data.get("parameters") or {}).get("retry_after")
                # 429 / 5xx: نستنى ونعيد
                if code == 429 or (isinstance(code, int) and code >= 500):
                    last = TelegramError(desc, code, retry_after)
                    time.sleep(min(30, retry_after or (1 + attempt * 2)))
                    continue
                raise TelegramError(desc, code, retry_after)
            except urllib.error.HTTPError as e:
                try:
                    payload = json.loads(e.read().decode("utf-8", "replace"))
                except Exception:
                    payload = {}
                desc = str(payload.get("description") or ("HTTP %s" % e.code))
                retry_after = (payload.get("parameters") or {}).get("retry_after")
                last = TelegramError(desc, e.code, retry_after)
                if e.code == 429 or e.code >= 500:
                    time.sleep(min(30, retry_after or (1 + attempt * 2)))
                    continue
                raise last
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                last = TelegramError("شبكة: %s" % e)
                if attempt < retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last
        raise last or TelegramError("فشل الاتصال بتليجرام")

    # ---------------------------------------------------------------- أوامر
    def get_me(self):
        return self.call("getMe", _timeout=20)

    def delete_webhook(self):
        try:
            return self.call("deleteWebhook", _timeout=20, drop_pending_updates=False)
        except TelegramError as e:
            self._log("deleteWebhook: %s" % e)
            return None

    def get_updates(self, offset=None, timeout=25, limit=20):
        params = {"timeout": timeout, "limit": limit,
                  "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        return self.call("getUpdates", _timeout=timeout + 15, retries=1, **params) or []

    def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
        params = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        if parse_mode:
            params["parse_mode"] = parse_mode
        return self.call("sendMessage", **params)

    def edit_message(self, chat_id, message_id, text, reply_markup=None, parse_mode=None):
        params = {"chat_id": chat_id, "message_id": message_id, "text": text,
                  "disable_web_page_preview": True}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        if parse_mode:
            params["parse_mode"] = parse_mode
        return self.call("editMessageText", **params)

    def delete_message(self, chat_id, message_id):
        try:
            self.call("deleteMessage", chat_id=chat_id, message_id=message_id)
            return True
        except TelegramError as e:
            # الرسائل الأقدم من 48 ساعة مش بتتمسح
            self._log("deleteMessage فشل: %s" % e)
            return False

    def answer_callback(self, callback_id, text=None, show_alert=False):
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id,
                      text=text or "", show_alert=bool(show_alert))
        except TelegramError as e:
            self._log("answerCallbackQuery: %s" % e)


def mask_token(token):
    """شكل آمن للعرض في اللوج — أول 4 أرقام بس."""
    t = str(token or "")
    if ":" in t:
        return t.split(":", 1)[0][:4] + ":***"
    return "***"


def looks_like_token(token):
    t = str(token or "").strip()
    if ":" not in t:
        return False
    left, right = t.split(":", 1)
    return left.isdigit() and 5 <= len(left) <= 15 and 20 <= len(right) <= 60
