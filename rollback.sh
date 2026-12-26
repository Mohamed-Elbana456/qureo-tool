#!/data/data/com.termux/files/usr/bin/bash
# رجوع لبناء سابق بأمر واحد.
#   bash rollback.sh          رجوع للبناء اللي قبله
#   bash rollback.sh 2        رجوع لبناءين لورا
#   bash rollback.sh list     البنايات المحفوظة
set -u
cd "$(dirname "$0")" || exit 1
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت. اكتب: pkg install python -y"
  exit 1
fi
if [ "${1:-}" = "list" ]; then
  "$PY" builds.py list
  exit $?
fi
"$PY" builds.py rollback "${1:-1}"
