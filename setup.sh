#!/data/data/com.termux/files/usr/bin/bash
# تجهيز الأداة على Termux: بايثون + unzip + صلاحية التخزين
echo "============================================================"
echo "       📦 تثبيت متطلبات أداة الحل على Termux"
echo "============================================================"
echo ""

if ! command -v pkg >/dev/null 2>&1; then
  echo "⚠️  الأمر pkg مش موجود — تأكد إنك بتشغّل ده جوه Termux (مش Termux:Boot ولا محاكي تاني)."
  exit 1
fi

pkg update -y
pkg install python unzip -y || exit 1

# صلاحية الوصول لملفات الهاتف (مطلوبة لو هتفك الضغط من /sdcard)
if [ ! -d /sdcard/Download ]; then
  echo ""
  echo "📂 محتاج صلاحية التخزين — وافق على الطلب اللي هيظهر."
  termux-setup-storage || true
  sleep 2
fi

PY="$(command -v python3 || command -v python)"
if [ -z "$PY" ]; then
  echo "❌ فشل تثبيت بايثون. جرّب: pkg install python -y"
  exit 1
fi

echo ""
echo "✅ بايثون: $("$PY" -V 2>&1)"
echo "✅ تم التثبيت بنجاح!"
echo ""
echo "الخطوة اللي بعدها:"
echo "   bash run.sh"
echo "============================================================"
