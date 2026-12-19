# คู่มือติดตั้ง NorthFire-AI ใช้งานจริง (GitHub + Supabase + Google Cloud Run)

```
ผู้ใช้ (เบราว์เซอร์ / มือถือ)
      │ https
      ▼
Google Cloud Run  (โค้ดจาก GitHub · region กรุงเทพฯ)
      ├──► Google Earth Engine   (โปรเจกต์ ee-thidapath เดิม)
      └──► Supabase               (บัญชีผู้ใช้ · จุดภาคสนาม · รูป · ผลวิเคราะห์)
```

ใช้เวลาครั้งแรกประมาณ 1–2 ชั่วโมง ทำตามลำดับ ส่วน A → F

---

## ส่วน A · เตรียมเครื่อง Mac (ครั้งเดียว)

เปิด Terminal แล้วติดตั้งเครื่องมือ 3 ตัว (ถ้ายังไม่มี Homebrew ให้ติดตั้งจาก https://brew.sh ก่อน)

```bash
brew install git gh
brew install --cask google-cloud-sdk
```

ตรวจว่าติดตั้งสำเร็จ:
```bash
git --version && gh --version && gcloud --version
```

---

## ส่วน B · เก็บโค้ดไว้ใน GitHub

1. แตกไฟล์ `NorthFire-AI.zip` รุ่นล่าสุดทับโฟลเดอร์เดิม `~/Downloads/northfire`
   - ไม่ต้องลบโฟลเดอร์ `.venv` และไฟล์ `gee-key.json`
   - ไฟล์ `.gitignore` จะกันไม่ให้สองอย่างนี้ขึ้น GitHub
2. ล็อกอิน GitHub ผ่าน Terminal:
   ```bash
   gh auth login
   ```
   เลือก `GitHub.com` → `HTTPS` → `Login with a web browser` แล้วทำตามที่หน้าเว็บบอก
3. สร้าง repo แบบ **private** แล้วอัปโหลดโค้ด:
   ```bash
   cd ~/Downloads/northfire
   git init
   git add .
   git status
   ```
   ⚠️ **ตรวจรายการที่ขึ้นให้ดี ต้องไม่มี `gee-key.json` และ `.env`** ถ้ามี ให้หยุดแล้วแจ้งผู้พัฒนา
   ```bash
   git commit -m "NorthFire-AI v3: Supabase + Cloud Run"
   git branch -M main
   gh repo create northfire-ai --private --source . --push
   ```
4. เปิด https://github.com/ ดู repo `northfire-ai` ควรเห็นโฟลเดอร์ `backend`, `supabase` และไฟล์ `Dockerfile`

---

## ส่วน C · ตั้งค่า Supabase (ฐานข้อมูล + ระบบสมาชิก + ที่เก็บรูป)

### C1 · สร้างโปรเจกต์
1. เข้า https://supabase.com → **Start your project** → ล็อกอินด้วยบัญชี GitHub
2. **New project**
   - Name: `northfire-ai`
   - Database Password: กด Generate แล้ว**จดเก็บไว้ในที่ปลอดภัย**
   - Region: **Southeast Asia (Singapore)**
   - Plan: Free (สำหรับทดลอง) หรือ Pro (สำหรับใช้งานจริง เพราะแพ็กเกจฟรีจะหยุดโปรเจกต์ชั่วคราวถ้าไม่มีการใช้งาน 1 สัปดาห์ และไม่มีการสำรองข้อมูลอัตโนมัติ)
3. รอ 1–2 นาทีจนโปรเจกต์พร้อม

### C2 · สร้างตารางและกฎสิทธิ์
1. เมนูซ้าย **SQL Editor** → **New query**
2. เปิดไฟล์ `supabase/schema.sql` ด้วยโปรแกรมแก้ข้อความ แล้วคัดลอก**ทั้งไฟล์**ไปวาง
3. กด **Run** ต้องขึ้นว่า `Success. No rows returned` ข้อความ NOTICE ที่ขึ้นมาไม่เป็นปัญหา

ไฟล์นี้สร้างสิ่งต่อไปนี้ให้
- **ตาราง `profiles`:** บัญชีผู้ใช้ มี 3 บทบาท คือ เจ้าหน้าที่ / นักวิจัย / ผู้ดูแล และบัญชีใหม่ทุกบัญชีต้องรอผู้ดูแลอนุมัติ
- **ตาราง `field_plots`:** จุดภาคสนาม ผู้ใช้แก้ไขได้เฉพาะจุดของตัวเอง การลบเป็นการซ่อน ไม่ลบจริง
- **ตาราง `field_plot_history`:** เก็บประวัติทุกครั้งที่มีการแก้ไข
- **Storage bucket `field-photos`:** เก็บรูปภาคสนาม
- **Storage bucket `jobs`:** เก็บผลวิเคราะห์

### C3 · ตั้งค่าการเข้าสู่ระบบ
1. **Authentication → Sign In / Providers → Email**: ตรวจว่าเปิดอยู่ และเปิด *Confirm email* ไว้ ระบบจะส่งอีเมลยืนยันก่อนใช้งาน
2. (ไม่บังคับ) ถ้าต้องการให้เข้าสู่ระบบด้วย Google ได้ ให้เปิด **Google provider** ตามคำแนะนำในหน้านั้น ต้องสร้าง OAuth Client ใน Google Cloud ก่อน ถ้ายังไม่ตั้ง ปุ่ม "เข้าสู่ระบบด้วย Google" จะใช้ไม่ได้ ส่วนการเข้าด้วยอีเมลใช้ได้ปกติ
3. อีเมลยืนยันของแพ็กเกจฟรีส่งได้จำนวนจำกัดต่อชั่วโมง ถ้าจะใช้งานจริงกับผู้ใช้จำนวนมาก ควรตั้ง SMTP ของมหาวิทยาลัยที่ **Authentication → Emails → SMTP Settings**

### C4 · คัดลอกค่าที่ต้องใช้
ไปที่ **Project Settings → API Keys** (ถ้าเห็นปุ่ม *Create new API keys* ให้กดก่อน) แล้วจดไว้ 3 ค่า:

| ค่า | ตัวอย่าง | ความลับ? |
|---|---|---|
| Project URL (Project Settings → Data API หรือปุ่ม **Connect**) | `https://abcdxyz.supabase.co` | ไม่ลับ |
| Publishable key | `sb_publishable_…` | ไม่ลับ (ใช้ในเบราว์เซอร์ได้) |
| Secret key | `sb_secret_…` | **ลับมาก ห้ามใส่ในโค้ดหรือ GitHub** |

ถ้าโปรเจกต์ยังใช้คีย์รุ่นเก่า (`anon` / `service_role`) ก็ใช้แทนกันได้ ระบบรองรับทั้งสองแบบ

---

## ส่วน D · ติดตั้งบน Google Cloud Run

ทำใน Terminal ทีละบล็อก แก้ค่าที่อยู่ใน `<…>` ให้เป็นของคุณ

### D1 · ล็อกอินและเลือกโปรเจกต์
```bash
gcloud auth login
gcloud config set project ee-thidapath
```

### D2 · เปิดการเรียกเก็บเงิน (Billing)
Cloud Run ต้องผูกบัญชีเรียกเก็บเงิน แม้การใช้งานจะอยู่ในโควตาฟรีก็ตาม
1. เข้า https://console.cloud.google.com/billing แล้วผูก Billing account กับโปรเจกต์ `ee-thidapath`
2. **ตั้งงบเตือน:** ที่ Billing → Budgets & alerts → Create budget เช่น 500 บาทต่อเดือน แจ้งเตือนเมื่อใช้ไป 50%, 90% และ 100%

### D3 · เปิดบริการที่ต้องใช้
```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com earthengine.googleapis.com
```

### D4 · สร้างบัญชีให้ Cloud Run เรียก Earth Engine ได้ (ไม่ต้องใช้ไฟล์ key)
```bash
gcloud iam service-accounts create northfire-run --display-name "NorthFire Cloud Run"
SA=northfire-run@ee-thidapath.iam.gserviceaccount.com
for R in roles/earthengine.writer roles/serviceusage.serviceUsageConsumer roles/secretmanager.secretAccessor; do
  gcloud projects add-iam-policy-binding ee-thidapath --member "serviceAccount:$SA" --role "$R" --condition=None
done
```

### D5 · เก็บ Secret key ของ Supabase ไว้ใน Secret Manager
```bash
printf '%s' '<วาง sb_secret_… ตรงนี้>' | gcloud secrets create supabase-secret-key --data-file=-
```

### D6 · Deploy (รันจากโฟลเดอร์โปรเจกต์)
```bash
cd ~/Downloads/northfire
SA=northfire-run@ee-thidapath.iam.gserviceaccount.com
gcloud run deploy northfire --source . --region asia-southeast3 \
  --service-account "$SA" --allow-unauthenticated \
  --set-env-vars "GEE_PROJECT=ee-thidapath,SUPABASE_URL=<https://abcdxyz.supabase.co>,SUPABASE_PUBLISHABLE_KEY=<sb_publishable_…>" \
  --set-secrets "SUPABASE_SECRET_KEY=supabase-secret-key:latest" \
  --memory 2Gi --cpu 2 --no-cpu-throttling --max-instances 1 --timeout 3600
```
- ถ้าถามว่าจะสร้าง Artifact Registry repository หรือไม่ ให้ตอบ `Y`
- การ build ครั้งแรกใช้เวลา 5–10 นาที
- เสร็จแล้วจะขึ้นบรรทัด `Service URL: https://northfire-xxxxx.asia-southeast3.run.app` **จด URL นี้ไว้**

ความหมายของตัวเลือกสำคัญ:
- **`--max-instances 1`:** งานวิเคราะห์อยู่ในหน่วยความจำของเครื่องเดียว จึงต้องมีเครื่องเดียว
- **`--no-cpu-throttling`:** ให้งานวิเคราะห์ทำงานต่อได้หลังส่งคำตอบให้เบราว์เซอร์แล้ว
- **`--timeout 3600`:** รองรับการอัปโหลดไฟล์ใหญ่ได้นานถึง 1 ชั่วโมง

### D7 · บอก Supabase ว่าเว็บอยู่ที่ไหน
Supabase → **Authentication → URL Configuration**
- Site URL: `https://northfire-xxxxx.asia-southeast3.run.app`
- Redirect URLs: เพิ่ม `https://northfire-xxxxx.asia-southeast3.run.app/**` และ `http://localhost:8000/**` (สำหรับทดสอบบนเครื่อง)

---

## ส่วน E · เปิดใช้งานครั้งแรก

1. เปิด Service URL → แท็บ **สมัครสมาชิก** → กรอกชื่อ อีเมล รหัสผ่าน และติ๊กยินยอม
2. เปิดอีเมลยืนยันแล้วคลิกลิงก์ จากนั้นหน้าเว็บจะขึ้นว่า "รอผู้ดูแลอนุมัติ"
3. **ตั้งตัวเองเป็นผู้ดูแล (ครั้งเดียว)** ที่ Supabase → SQL Editor:
   ```sql
   update public.profiles set role = 'admin', approved = true where email = '<อีเมลของคุณ>';
   ```
4. กลับไปหน้าเว็บ กด "ตรวจสอบอีกครั้ง" ก็จะเข้าระบบได้ และจะเห็นปุ่ม **👥 ผู้ใช้** สำหรับอนุมัติคนอื่น
5. **ทดสอบการวิเคราะห์:** พะเยา ปี 2024 แบบรายเดือน ไฟล์ผลลัพธ์จะถูกเก็บใน Supabase Storage → bucket `jobs`
6. **ทดสอบแอปภาคสนาม:** สแกน QR จากปุ่ม 📱 ด้วยมือถือ (ได้ https อยู่แล้ว ใช้ GPS ได้ทันที) สมัครด้วยอีกอีเมลหนึ่ง แล้วอนุมัติบัญชีนั้นจากเมนู 👥 ผู้ใช้

### บทบาทผู้ใช้
| บทบาท | ใช้ได้ |
|---|---|
| เจ้าหน้าที่ | แอปภาคสนาม: เพิ่ม แก้ไข และลบจุดของตัวเอง |
| นักวิจัย | ทุกอย่างของเจ้าหน้าที่ + รันการวิเคราะห์ แปลภาพ และดูจุดของทุกคน |
| ผู้ดูแล | ทุกอย่าง + อนุมัติผู้ใช้ เปลี่ยนบทบาท แก้ไขจุดของทุกคน และดูประวัติการแก้ไข |

---

## ส่วน F · การทำงานประจำ

### อัปเดตโค้ด
```bash
cd ~/Downloads/northfire
git add . && git commit -m "อธิบายสิ่งที่แก้" && git push
gcloud run deploy northfire --source . --region asia-southeast3
```
การ deploy รอบถัดไปจะใช้ค่า env และ secret เดิมให้เอง

**(ทางเลือก) Deploy อัตโนมัติเมื่อ push:** Cloud Run console → service `northfire` → **Set up continuous deployment** → เลือก GitHub repo `northfire-ai` สาขา `main` และ Build type เลือก Dockerfile

### รันบนเครื่องตัวเอง (ทดสอบก่อน deploy)
```bash
cp .env.example .env      # แล้วแก้ค่าใน .env ให้ถูก
./start.sh
```

### สำรองข้อมูล
- **Supabase Pro:** สำรองให้อัตโนมัติทุกวัน
- **Supabase Free:** ส่งออกเองเป็นประจำ ที่ Database → Backups หรือใช้คำสั่ง `pg_dump`
- **ข้อมูลจุดภาคสนาม:** ส่งออกเป็น CSV/GeoJSON ได้จากปุ่ม 📱 แอปภาคสนาม

---

## แก้ปัญหาที่พบบ่อย

| อาการ | สาเหตุ / วิธีแก้ |
|---|---|
| deploy ขึ้น `PERMISSION_DENIED` ตอน build | ให้สิทธิ์ build: `gcloud projects add-iam-policy-binding ee-thidapath --member serviceAccount:$(gcloud projects describe ee-thidapath --format='value(projectNumber)')-compute@developer.gserviceaccount.com --role roles/run.builder` แล้ว deploy ใหม่ |
| เว็บขึ้น "sign in required" ทั้งที่ล็อกอินแล้ว | Publishable key หรือ URL ใน `--set-env-vars` ผิด ตรวจแล้ว deploy ใหม่ |
| ล็อกอินแล้วขึ้น "รอผู้ดูแลอนุมัติ" ตลอด | ยังไม่ได้อนุมัติ ทำตามส่วน E ข้อ 3 หรือให้ผู้ดูแลอนุมัติ |
| การวิเคราะห์ error `Earth Engine` / `permission` | Service account ขาด role ในขั้น D4 |
| ลิงก์ในอีเมลยืนยันพาไป localhost | ยังไม่ได้ตั้ง Site URL ในขั้น D7 |
| ส่งข้อมูลจากมือถือไม่ได้ (RLS error) | บัญชีนั้นยังไม่ได้รับอนุมัติ |
| แผนที่ผลลัพธ์ว่างหลังเปิดค้างไว้นาน | tile ของ Earth Engine หมดอายุ ให้รันใหม่ (ตารางและไฟล์ยังอยู่ครบ) |

## ข้อควรระวังด้านความปลอดภัย
- ห้ามใส่ `sb_secret_…`, `gee-key.json` หรือ `.env` ใน GitHub ถ้าเผลอ push ขึ้นไป ให้**ออกคีย์ใหม่ทันที** (Supabase: API Keys → สร้างคีย์ใหม่แล้วลบคีย์เดิม / Google: ลบ key ของ service account)
- ลิงก์ดาวน์โหลดไฟล์ผลวิเคราะห์ใช้รหัสงานแบบสุ่มยาว 128 บิต คนที่ได้ลิงก์ไปเปิดได้ จึงไม่ควรแชร์ลิงก์ไฟล์ในที่สาธารณะ
- ไฟล์ `privacy.html` เป็นเพียงร่าง ต้องให้ DPO หรือฝ่ายกฎหมายของมหาวิทยาลัยตรวจก่อนเปิดให้คนภายนอกใช้งาน
