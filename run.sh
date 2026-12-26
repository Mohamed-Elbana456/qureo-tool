#!/data/data/com.termux/files/usr/bin/bash
# تشغيل أداة الحل على Termux
#   bash run.sh
# الملف بيتأكد إن إحنا في مجلد الأداة، وإن بايثون موجود، وبيفحص ملفات
# البيانات ويصلّحها لو اتلفت، وبعدها بيشغّل الخادم.

cd "$(dirname "$0")" || exit 1

PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ بايثون مش مثبّت."
  echo "   اكتب: pkg install python -y"
  exit 1
fi

if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 6) else 1)'; then
  echo "❌ نسخة بايثون قديمة ($("$PY" -V 2>&1)) — لازم 3.6 أو أحدث."
  echo "   اكتب: pkg upgrade python -y"
  exit 1
fi

echo "============================================================"
echo "       🚀 خادم أداة الحل الموحّدة يعمل الآن على Termux"
echo "============================================================"
echo ""

# فحص سريع لملفات البيانات: لو واحد اتلف بيرجع من النسخة الاحتياطية
"$PY" check_data.py --repair || true

echo ""
echo "📱 افتح متصفحك (Chrome) على الرابط التالي للحل:"
echo "👉 http://localhost:8700"
echo ""
echo "💡 لو حابب تتأكد إن كل حاجة سليمة: python selfcheck.py"
echo "💡 لإيقاف السيرفر: اضغط Ctrl + C"
echo "============================================================"
echo ""

exec "$PY" server.py
