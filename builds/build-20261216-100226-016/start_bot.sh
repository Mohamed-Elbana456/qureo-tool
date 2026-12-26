#!/data/data/com.termux/files/usr/bin/bash
# تشغيل بوت تليجرام — أمر واحد.
#   bash start_bot.sh
# أول مرة: بيطلب منك توكن BotFather ويحفظه في ملف خاص (0600) ومش بيطبعه.
# بعد كده: بيشغّل البوت في الخلفية ويكتب لوج في مجلد البيانات.

set -u
cd "$(dirname "$0")" || exit 1

DATA="${QURESOLVE_DATA_DIR:-$HOME/.qureo_solver_data}"
mkdir -p "$DATA" 2>/dev/null
chmod 700 "$DATA" 2>/dev/null
TOKEN_FILE="$DATA/bot_token.txt"
PID_FILE="$DATA/bot.pid"
LOG_FILE="$DATA/bot.log"

PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت. اكتب: pkg install python -y"
  exit 1
fi

# نسخة شغالة بالفعل؟
if [ -f "$PID_FILE" ]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "${OLD_PID:-}" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "ℹ️ البوت شغال بالفعل (pid $OLD_PID)."
    echo "   لوقف: bash stop_bot.sh"
    exit 0
  fi
fi

# التوكن: من البيئة، أو من الملف، أو نطلبه مرة واحدة
if [ -z "${TELEGRAM_BOT_TOKEN:-}" ] && [ ! -s "$TOKEN_FILE" ]; then
  echo "============================================================"
  echo "  توكن البوت (من @BotFather على تليجرام)"
  echo "============================================================"
  echo "الصقه هنا واضغط Enter. مش هيظهر على الشاشة ومش بيتكتب في أي لوج."
  printf "التوكن: "
  if ! read -rs TOKEN; then
    echo ""
    echo "❌ مقدرتش أقرا التوكن."
    exit 1
  fi
  echo ""
  if [ -z "${TOKEN:-}" ]; then
    echo "❌ التوكن فاضي."
    exit 1
  fi
  umask 077
  printf '%s\n' "$TOKEN" > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE" 2>/dev/null
  unset TOKEN
  echo "✅ اتحفظ التوكن في: $TOKEN_FILE"
fi

# نسخة من البناء الحالي قبل أي تشغيل (عشان تقدر ترجع بـ bash rollback.sh)
"$PY" builds.py snapshot 2>/dev/null || true

# نسخة احتياطية مع كل تشغيل من بنك الإجابات والحالة (آخر 7 نسخ بداية + 7 يومية)
"$PY" backup.py start 2>/dev/null || true

# فحص الملفات: أول سطر بيقول لو فيه ملف ناقص أو تالف
"$PY" preflight.py 2>/dev/null | tail -n 1 | sed 's/^/   /' || true

# الفحص الذاتي للبوت (بدون إنترنت) — بيتأكد إن كل حاجة سليمة
if ! "$PY" bot.py --selfcheck >/dev/null 2>&1; then
  echo "⚠️ الفحص الذاتي للبوت فيه مشكلة — شغّله بالتفصيل: python bot.py --selfcheck"
fi

# منع نوم الجهاز أثناء الشغل (Termux)
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock 2>/dev/null || true
  echo "🔒 اتاخد wake-lock (الجهاز مش هينام والبوت شغال)."
else
  echo "ℹ️ termux-wake-lock مش متاح — لو الجهاز نام البوت ممكن يتوقف مؤقتًا."
fi

nohup "$PY" bot.py >> "$LOG_FILE" 2>&1 &
BOT_PID=$!
echo "$BOT_PID" > "$PID_FILE"

sleep 3
if kill -0 "$BOT_PID" 2>/dev/null; then
  echo "✅ البوت شغال في الخلفية (pid $BOT_PID)."
  echo ""
  echo "آخر سطور اللوج:"
  tail -n 6 "$LOG_FILE" 2>/dev/null | sed 's/^/   /'
  echo ""
  echo "افتح تليجرام وابعت للبوت: /start"
  echo "لوقف البوت: bash stop_bot.sh"
else
  echo "❌ البوت وقف فورًا. آخر سطور اللوج:"
  tail -n 15 "$LOG_FILE" 2>/dev/null | sed 's/^/   /'
  exit 1
fi
