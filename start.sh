#!/bin/bash
# NorthFire-AI : เปิดระบบด้วยคำสั่งเดียว  ->  ./start.sh
cd "$(dirname "$0")"
DIR="$(pwd)"

if [ ! -d ".venv" ]; then
  echo "ไม่พบ .venv : สร้างและติดตั้งไลบรารีครั้งแรก (ใช้เวลาสักครู่)..."
  python3 -m venv .venv && source .venv/bin/activate && pip install -q --upgrade pip && pip install -q -r requirements.txt
else
  source .venv/bin/activate
fi

export GEE_PROJECT="${GEE_PROJECT:-ee-thidapath}"
# ค่า Supabase และอื่นๆ อ่านจากไฟล์ .env (คัดลอกจาก .env.example)
if [ -f "$DIR/.env" ]; then set -a; . "$DIR/.env"; set +a; fi
if [ -f "$DIR/gee-key.json" ]; then
  export GEE_KEY_FILE="$DIR/gee-key.json"
else
  echo "⚠️  ไม่พบ gee-key.json ในโฟลเดอร์ $DIR : จะใช้บัญชีจาก 'earthengine authenticate' แทน"
fi

echo "✅ NorthFire-AI กำลังเปิดที่ http://localhost:8000   (ปิดระบบ: Ctrl + C)"
( sleep 3; open "http://localhost:8000" 2>/dev/null ) &
cd backend && exec uvicorn app:app --host 0.0.0.0 --port 8000
