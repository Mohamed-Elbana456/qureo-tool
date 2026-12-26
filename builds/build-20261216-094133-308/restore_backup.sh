#!/data/data/com.termux/files/usr/bin/bash
# استرجاع نسخة احتياطية بأمر واحد (بنك الإجابات + الحالة).
#   bash restore_backup.sh            رجوع لأحدث نسخة
#   bash restore_backup.sh 2          رجوع لنسخة رقم 2 من القائمة
#   bash restore_backup.sh list       النسخ الموجودة
set -u
cd "$(dirname "$0")" || exit 1
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت. اكتب: pkg install python -y"
  exit 1
fi
if [ "${1:-}" = "list" ]; then
  "$PY" backup.py list
  exit $?
fi
"$PY" backup.py restore "${1:-}"
