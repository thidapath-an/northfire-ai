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
1. เปิดหน้าเขียน SQL: เมนูซ้าย **SQL Editor** (บางรุ่นของ Supabase ใช้ชื่อ **Explorer** ไอคอน `>_`) → **New query**
   หรือเปิดลิงก์ตรง `https://supabase.com/dashboard/project/<project-ref>/sql/new` (`<project-ref>` คือรหัสในลิงก์ Dashboard เช่น `dotjulvgzdqkmqokgnrp`)
2. คัดลอก `supabase/schema.sql` **ทั้งไฟล์** แนะนำให้คัดลอกจาก GitHub (เปิดไฟล์ → ปุ่ม **Copy raw file**) เพราะ TextEdit อาจเปลี่ยน `'` เป็นเครื่องหมายคำพูดโค้งจน SQL ผิด
3. กด **Run** ต้องขึ้นว่า `Success. No rows returned` ข้อความ NOTICE ที่ขึ้นมาไม่เป็นปัญหา
4. ตรวจผล: **Table Editor** ต้องมีตาราง `profiles`, `field_plots`, `field_plot_history` (ถ้ายังไม่เห็น กด `Cmd + R`) และ **Storage** ต้องมี bucket `field-photos`, `jobs`

ไฟล์นี้สร้างสิ่งต่อไปนี้ให้
- **ตาราง `profiles`:** บัญชีผู้ใช้ มี 3 บทบาท คือ เจ้าหน้าที่ / นักวิจัย / ผู้ดูแล และบัญชีใหม่ทุกบัญชีต้องรอผู้ดูแลอนุมัติ
- **ตาราง `field_plots`:** จุดภาคสนาม ผู้ใช้แก้ไขได้เฉพาะจุดของตัวเอง การลบเป็นการซ่อน ไม่ลบจริง
- **ตาราง `field_plot_history`:** เก็บประวัติทุกครั้งที่มีการแก้ไข
- **Storage bucket `field-photos`:** เก็บรูปภาคสนาม
- **Storage bucket `jobs`:** เก็บผลวิเคราะห์

### C3 · ตั้งค่าการเข้าสู่ระบบ
1. **Authentication → Sign In / Providers → Email**: ตรวจว่าเปิดอยู่ และเปิด *Confirm email* ไว้ ระบบจะส่งอีเมลยืนยันก่อนใช้งาน
2. (ไม่บังคับ) **เข้าสู่ระบบด้วย Google:** ปุ่มนี้ถูกซ่อนไว้เป็นค่าเริ่มต้น ถ้าต้องการใช้:
   1. สร้าง OAuth Client (Web application) ที่ Google Cloud → APIs & Services → Credentials และใส่ Authorized redirect URI เป็น `https://<project-ref>.supabase.co/auth/v1/callback`
   2. นำ Client ID และ Client secret ไปใส่ที่ Supabase → Authentication → Sign In / Providers → **Google** แล้วเปิดใช้งาน
   3. เพิ่ม `AUTH_GOOGLE=1` ใน `.env` (และใน `--set-env-vars` / `--update-env-vars` ของ Cloud Run) ปุ่มจึงจะปรากฏ
   ถ้าเปิดปุ่มโดยไม่ได้ทำข้อ 1–2 จะขึ้น error `Unsupported provider: provider is not enabled`
3. อีเมลยืนยันของแพ็กเกจฟรีส่งได้จำนวนจำกัดต่อชั่วโมง ถ้าจะใช้งานจริงกับผู้ใช้จำนวนมาก ควรตั้ง SMTP ของมหาวิทยาลัยที่ **Authentication → Emails → SMTP Settings**

### C4 · คัดลอกค่าที่ต้องใช้
ไปที่ **Project Settings → API Keys** (ถ้าเห็นปุ่ม *Create new API keys* ให้กดก่อน) แล้วจดไว้ 3 ค่า:

| ค่า | ตัวอย่าง | ความลับ? |
|---|---|---|
| Project URL (Project Settings → Data API หรือปุ่ม **Connect**) | `https://abcdxyz.supabase.co` | ไม่ลับ |
| Publishable key | `sb_publishable_…` | ไม่ลับ (ใช้ในเบราว์เซอร์ได้) |
| Secret key | `sb_secret_…` | **ลับมาก ห้ามใส่ในโค้ดหรือ GitHub** |

ถ้าโปรเจกต์ยังใช้คีย์รุ่นเก่า (`anon` / `service_role`) ก็ใช้แทนกันได้ ระบบรองรับทั้งสองแบบ

> ⚠️ **ระวังสับสน 2 URL**
> | ค่า | หน้าตา | ใช้ที่ |
> |---|---|---|
> | `SUPABASE_URL` | `https://<project-ref>.supabase.co` | `.env` และ env ของ Cloud Run |
> | URL ของ Cloud Run | `https://northfire-….run.app` | Supabase → Authentication → URL Configuration |
>
> ข้อความ `<…>` ในคู่มือนี้เป็นตำแหน่งที่ต้องแทนด้วยค่าจริง **ห้ามคัดลอก `<` `>` หรือ `…` ไปด้วย** ระบบจะตรวจและแจ้งเตือนให้ ถ้าค่ามีข้อความตัวอย่างหรือตัวอักษรภาษาไทยปน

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

บัญชีผู้ใช้ของ NorthFire-AI **แยกจาก**บัญชีที่ใช้ล็อกอินเข้า Supabase Dashboard

1. **สร้างบัญชีผู้ดูแล:** Supabase → **Authentication → Users → Add user → Create new user** ใส่อีเมลกับรหัสผ่าน แล้วติ๊ก **Auto Confirm User** (หรือจะสมัครในหน้าเว็บที่แท็บ **สมัครสมาชิก** แล้วยืนยันอีเมลก็ได้)
2. **ตั้งเป็นผู้ดูแล (ครั้งเดียว)** ที่หน้า SQL (ส่วน C2):
   ```sql
   update public.profiles set role = 'admin', approved = true, full_name = 'ชื่อ-นามสกุล'
   where email = 'อีเมลผู้ดูแล';
   select email, role, approved from public.profiles;
   ```
   แถวของคุณต้องขึ้นเป็น `admin` และ `true` ถ้าไม่มีแถว แปลว่ายังไม่ได้ทำข้อ 1
3. เปิดเว็บ → แท็บ **เข้าสู่ระบบ** → ใช้อีเมลและรหัสผ่านจากข้อ 1 จะเห็นชื่อ บทบาท ปุ่ม **👥 ผู้ใช้** และปุ่ม **ออกจากระบบ** (สีแดง) ที่หัวหน้าเว็บ
4. ผู้ใช้คนอื่นสมัครเองในหน้าเว็บ แล้วคุณกำหนดบทบาทและติ๊กอนุมัติให้ในเมนู **👥 ผู้ใช้**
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
1. Earth Engine บนเครื่อง (ทำครั้งเดียว ถ้าไม่มีไฟล์ `gee-key.json`):
   ```bash
   gcloud auth application-default login --scopes=https://www.googleapis.com/auth/earthengine,https://www.googleapis.com/auth/cloud-platform
   gcloud auth application-default set-quota-project ee-thidapath
   ```
2. สร้าง `.env` ใน Terminal (เลี่ยง TextEdit ซึ่งอาจแทรกตัวอักษรพิเศษ):
   ```bash
   printf '%s\n' 'GEE_PROJECT=ee-thidapath' \
     'SUPABASE_URL=https://<project-ref>.supabase.co' \
     'SUPABASE_PUBLISHABLE_KEY=<คีย์ sb_publishable_ จริง>' \
     'SUPABASE_SECRET_KEY=<คีย์ sb_secret_ จริง>' > .env
   ```
   (แทนข้อความใน `<…>` ทั้งหมด รวมถึงเครื่องหมาย `<` `>`)
3. `./start.sh` แล้วเปิด http://localhost:8000 ถ้าค่าใน `.env` ผิด สคริปต์และหน้าเข้าสู่ระบบจะแจ้งว่าผิดตรงไหน

### อัปเดตจาก zip ที่ได้รับ (ไม่ทับ .env, .venv, gee-key.json)
```bash
cd ~/Downloads && rm -rf nf-new && mkdir nf-new && unzip -q NorthFire-AI.zip -d nf-new
rsync -av --exclude '.env' --exclude '.venv' --exclude 'gee-key.json' --exclude '.git' nf-new/northfire/ ~/Downloads/northfire/
cd ~/Downloads/northfire && git status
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
| หน้าเข้าสู่ระบบขึ้น `Failed to fetch` | `SUPABASE_URL` ผิด (มักใส่ URL ของ Cloud Run) ตรวจที่ `/api/config` |
| `String contains non ISO-8859-1 code point` | คีย์ใน `.env` หรือ env ของ Cloud Run ยังเป็นข้อความตัวอย่าง หรือมีภาษาไทยปน |
| `Unsupported provider: provider is not enabled` | ยังไม่ได้เปิด Google provider ใน Supabase (ดูส่วน C3) |
| `DefaultCredentialsError` ตอนรันบนเครื่อง | ยังไม่ได้ `gcloud auth application-default login` (ดูส่วน F) |
| `Billing account ... is not found` | โปรเจกต์ยังไม่ได้ผูก Billing หรือบัญชี Billing ถูกปิด (Closed) ให้ใช้บัญชีที่สถานะ Active (ส่วน D2) |
| ล็อกอินแล้วขึ้น "รอผู้ดูแลอนุมัติ" ตลอด | ยังไม่ได้อนุมัติ ทำตามส่วน E ข้อ 3 หรือให้ผู้ดูแลอนุมัติ |
| การวิเคราะห์ error `Earth Engine` / `permission` | Service account ขาด role ในขั้น D4 |
| ลิงก์ในอีเมลยืนยันพาไป localhost | ยังไม่ได้ตั้ง Site URL ในขั้น D7 |
| ส่งข้อมูลจากมือถือไม่ได้ (RLS error) | บัญชีนั้นยังไม่ได้รับอนุมัติ |
| แผนที่ผลลัพธ์ว่างหลังเปิดค้างไว้นาน | tile ของ Earth Engine หมดอายุ ให้รันใหม่ (ตารางและไฟล์ยังอยู่ครบ) |

## ข้อควรระวังด้านความปลอดภัย
- ห้ามใส่ `sb_secret_…`, `gee-key.json` หรือ `.env` ใน GitHub ถ้าเผลอ push ขึ้นไป ให้**ออกคีย์ใหม่ทันที** (Supabase: API Keys → สร้างคีย์ใหม่แล้วลบคีย์เดิม / Google: ลบ key ของ service account)
- ลิงก์ดาวน์โหลดไฟล์ผลวิเคราะห์ใช้รหัสงานแบบสุ่มยาว 128 บิต คนที่ได้ลิงก์ไปเปิดได้ จึงไม่ควรแชร์ลิงก์ไฟล์ในที่สาธารณะ
- ไฟล์ `privacy.html` เป็นเพียงร่าง ต้องให้ DPO หรือฝ่ายกฎหมายของมหาวิทยาลัยตรวจก่อนเปิดให้คนภายนอกใช้งาน

## G. แจ้งเตือนผู้สมัครใหม่ทางอีเมล และการอนุมัติอัตโนมัติ (ไม่บังคับ)

| ตัวแปร | ความหมาย |
|---|---|
| `AUTO_APPROVE=officer` | ผู้สมัครใหม่ใช้แอปภาคสนามได้ทันที ส่วนสิทธิ์นักวิจัยยังต้องให้ผู้ดูแลเปิด |
| `SMTP_HOST=smtp.gmail.com` `SMTP_PORT=465` | เซิร์ฟเวอร์ส่งอีเมล |
| `SMTP_USER` / `SMTP_PASS` | บัญชี Gmail ที่ใช้ส่ง และ App Password 16 ตัว (ไม่ใช่รหัสผ่าน Gmail) |
| `ADMIN_EMAILS` | อีเมลผู้รับแจ้งเตือน คั่นด้วยจุลภาค ถ้าเว้นว่างจะส่งถึงผู้ดูแลทุกคนในระบบ |
| `APP_URL` | URL ของระบบ ใส่ไว้ในอีเมลเป็นลิงก์ |

บน Cloud Run ให้เก็บ `SMTP_PASS` ใน Secret Manager แล้วผูกด้วย `--update-secrets SMTP_PASS=smtp-pass:latest`

## H. ขอบเขตจังหวัด อำเภอ ตำบล ชุดทางการ (แนะนำ)

ใช้ขอบเขตของกรมแผนที่ทหาร (เผยแพร่ผ่าน OCHA HDX) ทั้ง 3 ระดับจากแหล่งเดียว เส้นจึงซ้อนกันพอดีและมีชื่อภาษาไทย
```bash
cd ~/Downloads/northfire
.venv/bin/pip install pyshp
.venv/bin/python tools/prepare_boundaries.py
git add backend/boundaries && git commit -m "Official boundaries" && git push
```
ถ้ายังไม่ได้รันคำสั่งนี้ ระบบจะใช้ geoBoundaries จาก Earth Engine แทน ซึ่งเส้นต่างระดับอาจไม่ตรงกัน

## I. GISTDA API (ภัยแล้งซ้ำซาก + พื้นที่เผาไหม้ล่าสุด)

บนเครื่อง: ใส่ `GISTDA_API_KEY=...` ใน `.env` แล้วรัน `./start.sh` ใหม่

บน Cloud Run: เก็บ Key ใน Secret Manager
```bash
printf '%s' 'KEY' | gcloud secrets create gistda-key --data-file=-
gcloud secrets add-iam-policy-binding gistda-key --member=serviceAccount:northfire-run@ee-thidapath.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
gcloud run services update northfire --region asia-southeast3 --update-secrets GISTDA_API_KEY=gistda-key:latest
```

## J. NASA FIRMS (ดึงจุดความร้อนอัตโนมัติ)
- เครื่องตัวเอง: ใส่ `FIRMS_MAP_KEY=...` ใน `.env`
- Cloud Run:
```bash
printf '%s' "$(grep '^FIRMS_MAP_KEY=' .env | cut -d= -f2-)" | gcloud secrets create firms-key --data-file=-
gcloud secrets add-iam-policy-binding firms-key --member=serviceAccount:northfire-run@ee-thidapath.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
gcloud run services update northfire --region asia-southeast3 --update-secrets FIRMS_MAP_KEY=firms-key:latest
```

## K. Planet (ภาพ PlanetScope ในโหมดแปลภาพ)
- เครื่องตัวเอง: `PLANET_API_KEY=...` ใน `.env`
- Cloud Run:
```bash
printf '%s' "$(grep '^PLANET_API_KEY=' .env | cut -d= -f2-)" | gcloud secrets create planet-key --data-file=-
gcloud secrets add-iam-policy-binding planet-key --member=serviceAccount:northfire-run@ee-thidapath.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
gcloud run services update northfire --region asia-southeast3 --update-secrets PLANET_API_KEY=planet-key:latest
```

## สิทธิ์ข้อมูลภาคสนาม (ทำครั้งเดียว · ธ.ค. 2569)
1. Supabase → SQL Editor → วางไฟล์ `supabase/field_governance.sql` → Run (รันซ้ำได้ ไม่เสียหาย)
   - จุดที่มีอยู่แล้วทั้งหมดจะถูกตั้งเป็น "อนุมัติแล้ว" · จุดใหม่จากแอปเริ่มเป็น "รอตรวจ"
2. เว็บหลัก → จัดการผู้ใช้ → กด "🗺️ โหลดขอบเขตจังหวัดเข้าฐานข้อมูล" (ผู้ดูแลระบบ)
3. ในจัดการผู้ใช้ กดชื่อจังหวัดใต้ชื่อนักวิจัยแต่ละคน เพื่อกำหนดจังหวัดที่รับผิดชอบ
4. ทดสอบ: ปุ่ม "ข้อมูลภาคสนาม" ที่หัวเว็บ ต้องเห็นตัวเลขตามสิทธิ์ของบัญชีนั้น

## อีเมลสรุปรายการรอตรวจ (วันละครั้ง 08:00)
1. สร้างรหัสลับ: `openssl rand -hex 24` แล้วเก็บใน Secret Manager ชื่อ `cron-token` และใส่ใน Cloud Run เป็นตัวแปร `CRON_TOKEN`
2. สร้างตารางเวลา (Cloud Scheduler) ครั้งเดียว:
   ```
   gcloud scheduler jobs create http northfire-review-digest --location=asia-southeast1 \
     --schedule="0 8 * * *" --time-zone="Asia/Bangkok" --http-method=POST \
     --uri="https://northfire-234992186996.asia-southeast3.run.app/api/cron/review-digest" \
     --headers="X-Cron-Token=รหัสลับจากข้อ1"
   ```
3. ทดสอบ: เว็บหลัก → ข้อมูลภาคสนาม → (ผู้ดูแลระบบ) "ดูว่าใครจะได้รับ" แล้ว "ส่งตอนนี้"
