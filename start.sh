#!/bin/bash
# NorthFire-AI : เปิดระบบด้วยคำสั่งเดียว  ->  ./start.sh
cd "$(dirname "$0")"
DIR="$(pwd)"

if [ ! -d ".venv" ]; then
  echo "ไม่พบ .venv : สร้างและติดตั้งไลบรารีครั้งแรก (ใช้เวลาสักครู่)..."
  python3 -m venv .venv && source .venv/bin/activate && pip install -q --upgrade pip && pip install -q -r requirements.txt
else
  source .venv/bin/activate
  # install anything new in requirements.txt (quick when nothing changed)
  pip install -q -r requirements.txt || echo "⚠️  ติดตั้งไลบรารีไม่ครบ ลองรัน: source .venv/bin/activate && pip install -r requirements.txt"
fi

export GEE_PROJECT="${GEE_PROJECT:-ee-thidapath}"
# ค่า Supabase และอื่นๆ อ่านจากไฟล์ .env (คัดลอกจาก .env.example)
if [ -f "$DIR/.env" ]; then set -a; . "$DIR/.env"; set +a; fi
if [ -n "$GEE_KEY_FILE" ] && [ ! -f "$GEE_KEY_FILE" ]; then
  echo "⚠️  GEE_KEY_FILE ใน .env ชี้ไปยังไฟล์ที่ไม่มีอยู่: $GEE_KEY_FILE (ไม่ใช้ค่านี้)"; unset GEE_KEY_FILE
fi
if [ -z "$GEE_KEY_FILE" ]; then
  if [ -f "$DIR/gee-key.json" ]; then export GEE_KEY_FILE="$DIR/gee-key.json"
  else echo "ℹ️  ไม่พบ gee-key.json: Earth Engine จะใช้บัญชี Google ของเครื่องนี้ (gcloud auth application-default login)"; fi
fi
# ตรวจค่าใน .env ที่ผิดบ่อย
if [ -f "$DIR/.env" ] && LC_ALL=C grep -q '[^[:print:][:space:]]' "$DIR/.env"; then
  echo "⚠️  .env มีตัวอักษรที่ไม่ใช่ภาษาอังกฤษ (ภาษาไทย, … หรือเครื่องหมายคำพูดโค้ง) ให้แก้ก่อน ไม่อย่างนั้นจะเข้าสู่ระบบไม่ได้"
fi
case "$SUPABASE_URL" in ""|https://*.supabase.co) ;; *) echo "⚠️  SUPABASE_URL ต้องเป็น https://<ref>.supabase.co (ไม่ใช่ URL ของ Cloud Run)";; esac
case "$SUPABASE_PUBLISHABLE_KEY$SUPABASE_ANON_KEY$SUPABASE_SECRET_KEY" in *"<"*|*">"*|*"..."*) echo "⚠️  คีย์ใน .env ยังเป็นข้อความตัวอย่าง ให้วางคีย์จริงจาก Supabase";; esac

echo "✅ NorthFire-AI กำลังเปิดที่ http://localhost:8000   (ปิดระบบ: Ctrl + C)"
( sleep 3; open "http://localhost:8000" 2>/dev/null ) &
cd backend && exec uvicorn app:app --host 0.0.0.0 --port 8000
