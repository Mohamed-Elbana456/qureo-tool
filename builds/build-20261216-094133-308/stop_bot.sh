#!/data/data/com.termux/files/usr/bin/bash
# إيقاف بوت تليجرام
#   bash stop_bot.sh

set -u
cd "$(dirname "$0")" || exit 1

DATA="${QURESOLVE_DATA_DIR:-$HOME/.qureo_solver_data}"
PID_FILE="$DATA/bot.pid"

STOPPED=0
if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "${PID:-}" ] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.5
    done
    kill -9 "$PID" 2>/dev/null || true
    echo "⏹ اتوقف البوت (pid $PID)."
    STOPPED=1
  fi
  rm -f "$PID_FILE"
fi

# أي نسخة تانية شغالة؟
for P in $(pgrep -f "python.*bot.py" 2>/dev/null || true); do
  kill "$P" 2>/dev/null || true
  echo "⏹ اتوقف عملية تانية (pid $P)."
  STOPPED=1
done

if command -v termux-wake-unlock >/dev/null 2>&1; then
  termux-wake-unlock 2>/dev/null || true
fi

if [ "$STOPPED" = "0" ]; then
  echo "ℹ️ البوت مش شغال أصلًا."
fi
