#!/data/data/com.termux/files/usr/bin/bash
# استرجاع بنك الإجابات من النسخة الاحتياطية (qureo_answers.json.bak).
#   bash restore_bank.sh          استرجاع لو النسخة الاحتياطية فيها إجابات أكتر
#   bash restore_bank.sh --force  استرجاع على طول
set -u
cd "$(dirname "$0")" || exit 1
PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت. اكتب: pkg install python -y"
  exit 1
fi
"$PY" restore_bank.py "$@"
