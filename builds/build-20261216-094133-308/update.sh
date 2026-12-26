#!/data/data/com.termux/files/usr/bin/bash
# تحديث آمن من زيب: بيحدّث الكود بس، وما بيكتبش فوق بنك إجابات موجود.
#   bash update.sh /sdcard/Download/qureo_tool_fixed.zip
set -u
cd "$(dirname "$0")" || exit 1
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت. اكتب: pkg install python -y"
  exit 1
fi
if [ $# -lt 1 ]; then
  echo "الاستخدام: bash update.sh مسار_الزيب"
  echo "مثال:      bash update.sh /sdcard/Download/qureo_tool_fixed.zip"
  exit 2
fi
"$PY" updater.py "$1"
