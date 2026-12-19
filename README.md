# NorthFire-AI

ระบบเว็บสำหรับวิเคราะห์ความรุนแรงของไฟป่าในภาคเหนือตอนบนของประเทศไทย (9 จังหวัด) ใช้ภาพดาวเทียม Sentinel-2 / Landsat 8–9 ประมวลผลบน Google Earth Engine ตรวจสอบความถูกต้องด้วยจุดความร้อน VIIRS ข้อมูลอ้างอิงจากดาวเทียมอื่น การแปลภาพโดยผู้เชี่ยวชาญ และข้อมูลภาคสนามจากเจ้าหน้าที่

*Web system for wildfire burn-severity mapping in Upper Northern Thailand: Sentinel-2/Landsat on Google Earth Engine, validated against VIIRS active fires, independent satellite products, blind expert interpretation and field plots.*

> ต่อยอดจากงาน 2 ชิ้น: Anucharn et al. (2025), *International Journal of Geoinformatics* 21(4) ซึ่งประเมินความรุนแรงด้วย RBR/dNBR/dNDVI และตรวจด้วย VIIRS ที่ ต.แม่กา จ.พะเยา และ WildfireGO (2026), *Applied System Innovation* 9, 136 ซึ่งเป็นแพลตฟอร์มรวมข้อมูลไฟป่าจากหลายแหล่ง

- ขั้นตอนติดตั้งใช้งานจริง (GitHub + Supabase + Google Cloud Run): **[DEPLOY.md](DEPLOY.md)**
- ร่างประกาศความเป็นส่วนตัว: `backend/static/privacy.html` (ต้องให้ DPO หรือฝ่ายกฎหมายตรวจก่อนใช้จริง)

---

## 1. ความสามารถของระบบ

| ส่วน | รายละเอียด |
|---|---|
| **วิเคราะห์ความรุนแรง** | เลือกจังหวัด (9 จังหวัด) และช่วงฤดูไฟได้อิสระ ตั้งแต่ปี 2013 ถึงปีปัจจุบัน แบบ *รายเดือน ก.พ./มี.ค./เม.ย.* (ค่าเริ่มต้นในหน้าเว็บ) หรือ *ทั้งฤดู* (หน้าต่างเวลากำหนดเองได้) |
| **แก้ผลฤดูกาล** | หักค่า dNBR พื้นหลังที่เกิดจากใบไม้ร่วงในหน้าแล้ง (dNBR offset) |
| **เกณฑ์ไหม้อัตโนมัติ** | หาเกณฑ์ RBR ที่ให้ Kappa สูงสุดจากจุดตัวอย่างครึ่งหนึ่ง แล้ววัดผลกับอีกครึ่ง |
| **อ้างอิงอิสระ** | MODIS MCD64A1 และแผนที่รอยไหม้จาก Random Forest บนภาพ Landsat |
| **ตรวจสอบภาคพื้นดิน** | แปลภาพแบบ blind (สุ่มแบ่งชั้น, ผู้แปลหลายคน) พร้อมประมาณพื้นที่ไหม้และช่วงความเชื่อมั่น 95% ตาม Olofsson et al. (2014) / อัปโหลดไฟล์ CSV/GeoJSON ภาคสนาม / ดึงจุดภาคสนามในระบบมาเทียบให้อัตโนมัติ |
| **แอปภาคสนาม** (`/field`) | เว็บแอปบนมือถือ (PWA): GPS, ถ่ายรูป (≤6 รูป ย่อขนาดในเครื่อง), อ่านพิกัดจาก EXIF, บันทึกได้แม้ไม่มีสัญญาณแล้วส่งภายหลัง, แก้ไขหรือลบเฉพาะจุดของตัวเอง |
| **ปักจุดบนแผนที่** | ปุ่ม 📍 บนหน้าระบบหลัก เปิดฟอร์มเดียวกับแอปภาคสนาม |
| **ผู้ใช้และสิทธิ์** | Supabase Auth แบ่ง 3 บทบาท บัญชีใหม่ต้องรอผู้ดูแลอนุมัติ |
| **หน้าเว็บ** | ไทย/อังกฤษ, รองรับคอมพิวเตอร์ แท็บเล็ต และมือถือ (responsive), ใช้งาน 5 ขั้นตอน, หน่วยพื้นที่ ไร่/เฮกตาร์/ตร.กม., แผนที่ปรับขนาดหรือขยายเต็มจอได้, คลิกดูค่าพิกเซล, ภาพก่อน/หลังไฟแบบสีผสมเท็จและสีธรรมชาติ |

### บทบาทผู้ใช้
| บทบาท | สิทธิ์ |
|---|---|
| `officer` เจ้าหน้าที่ | แอปภาคสนาม: เพิ่ม แก้ไข และลบ (แบบซ่อน) จุดของตัวเอง |
| `researcher` นักวิจัย | + รันการวิเคราะห์ แปลภาพ ดูจุดภาคสนามของทุกคน |
| `admin` ผู้ดูแล | + อนุมัติผู้ใช้ เปลี่ยนบทบาท แก้ไขจุดของทุกคน อ่านประวัติการแก้ไข |

สิทธิ์ทั้งหมดถูกบังคับในฐานข้อมูลด้วย Row Level Security (`supabase/schema.sql`)

---

## 2. สถาปัตยกรรม

```
เบราว์เซอร์ / มือถือ ──https──► Cloud Run: FastAPI (backend/app.py) + หน้าเว็บ (backend/static)
        │                         │
        │ supabase-js (RLS)       ├──► Google Earth Engine  — คำนวณภาพ ดัชนี และ tile แผนที่
        ▼                         └──► Supabase (service key) — อ่านจุดภาคสนาม, เก็บไฟล์ผลวิเคราะห์
   Supabase: Auth · Postgres (profiles, field_plots, field_plot_history) · Storage (field-photos, jobs)
```

- งานวิเคราะห์รันเป็น thread เบื้องหลังใน process เดียว (Cloud Run ตั้ง `--max-instances 1` และ `--no-cpu-throttling`)
- ผลลัพธ์ของแต่ละงานเขียนลงดิสก์ แล้วคัดลอกไปไว้ใน Supabase Storage bucket `jobs` เมื่อ Cloud Run เปลี่ยนเครื่อง ระบบดึงไฟล์กลับมาให้เอง
- บน Cloud Run ระบบเรียก Earth Engine ผ่าน service account ของ Cloud Run (Application Default Credentials) ส่วนบนเครื่องตัวเองใช้ไฟล์ key ผ่าน `GEE_KEY_FILE`

---

## 3. ขั้นตอนวิธี (สำหรับเขียนในบทวิธีวิจัย)

**ข้อมูลภาพ**
- ฤดูไฟปี 2019 ขึ้นไปใช้ Sentinel-2 L2A (`COPERNICUS/S2_SR_HARMONIZED`) กรองเมฆด้วย Cloud Score+ `cs_cdf ≥ 0.6`
- ปีก่อนหน้าใช้ Landsat 8/9 Collection 2 L2 กรองเมฆด้วย `QA_PIXEL` (dilated cloud, cloud, shadow)
- ภาพก่อนไฟและหลังไฟเป็น median composite ของแต่ละหน้าต่างเวลา

**หน้าต่างเวลา (ปี y)**
| โหมด | ก่อนไฟ | หลังไฟ |
|---|---|---|
| รายเดือน: ก.พ. | 15 ม.ค. – 5 ก.พ. | 20 ก.พ. – 5 มี.ค. |
| รายเดือน: มี.ค. | 25 ก.พ. – 7 มี.ค. | 20 มี.ค. – 5 เม.ย. |
| รายเดือน: เม.ย. | 28 มี.ค. – 13 เม.ย. | 20 เม.ย. – 5 พ.ค. |
| ทั้งฤดู (ค่าเริ่มต้น แก้ได้) | 15 ธ.ค. (y−1) – 31 ม.ค. | 20 เม.ย. – 15 พ.ค. |

**ดัชนีและการจำแนก**
- NBR = (NIR − SWIR2)/(NIR + SWIR2) · dNBR = NBR<sub>pre</sub> − NBR<sub>post</sub> − *offset*
- RBR = dNBR / (NBR<sub>pre</sub> + 1.001) ตาม Parks et al. (2014) · dNDVI = NDVI<sub>pre</sub> − NDVI<sub>post</sub>
- *offset* = ค่ามัธยฐาน dNBR (ที่ 200 ม.) ของพิกเซลที่ติดไฟได้และไม่มีจุดไฟ VIIRS VNP14A1 ในรัศมี 2 กม. ตลอดช่วงเวลา (ปิดได้)
- ระดับความรุนแรง 7 ชั้นตามเกณฑ์ FIREMON (Key & Benson, 2006) ที่ใช้กับค่า RBR: < −0.25, −0.25 ถึง −0.10, −0.10 ถึง 0.10, 0.10–0.27, 0.27–0.44, 0.44–0.66, ≥ 0.66
- พื้นที่ที่ติดไฟได้ใช้ ESA WorldCover v200 (ต้นไม้, ไม้พุ่ม, ทุ่งหญ้า, เกษตร, พื้นที่พืชพรรณบาง, พื้นที่ชุ่มน้ำ) และจัดกลุ่มการใช้ที่ดินเป็น 3 กลุ่ม คือ ป่า / เกษตร / อื่นๆ
- ขอบเขตจังหวัดใช้ geoBoundaries v6 ADM1 ถ้าใช้ไม่ได้ จะใช้ FAO GAUL 2015 level 1 แทน (แหล่งที่ใช้จริงบันทึกไว้ใน `params.json`)

**ตรวจความถูกต้องกับ VIIRS** (ต้องอัปโหลด CSV จาก NASA FIRMS แนะนำ VIIRS S-NPP)
- ใช้จุดความร้อนที่ confidence = n, h ซึ่งเกิดระหว่างวันสุดท้ายของหน้าต่างก่อนไฟถึงวันแรกของหน้าต่างหลังไฟ
- จุดตัวอย่าง: สุ่มทั่วพื้นที่ n จุด + สุ่มในรัศมี 300 ม. รอบจุด VIIRS อีก n จุด (ค่าเริ่มต้นในหน้าเว็บ n = 300)
- อ้างอิง = อยู่ห่างจุด VIIRS ไม่เกิน 500 ม. · แบ่งจุดสุ่ม 50% เป็นชุดปรับเกณฑ์ และ 50% เป็นชุดทดสอบ
- เกณฑ์อัตโนมัติ = ค่า RBR ในช่วง 0.05–0.60 (ทีละ 0.01) ที่ให้ Kappa สูงสุดบนชุดปรับเกณฑ์ ระบบรายงาน OA, Kappa, F1, producer's และ user's accuracy บนชุดทดสอบ ทั้งเกณฑ์คงที่ 0.27 และเกณฑ์อัตโนมัติ
- ค่าเหล่านี้มาจากจุดสุ่มแบบแบ่งชั้นที่ไม่ได้ถ่วงน้ำหนัก จึงไม่ใช่ค่าความถูกต้องแบบถ่วงพื้นที่ของทั้งแผนที่ (ค่าถ่วงพื้นที่อยู่ในส่วนแปลภาพด้านล่าง)

**อ้างอิงอิสระ** (ไม่ใช้ Sentinel-2 หรือ VIIRS เป็น label)
- MODIS MCD64A1 (500 ม.): พิกเซลที่วันไหม้อยู่ในช่วงวิเคราะห์
- Random Forest (100 ต้น) บนตัวแปร Landsat 8/9 จำนวน 7 ตัว (dNBR, RBR, dNDVI, dNDWI, NBR<sub>post</sub>, SWIR2, NIR)
  - หน้าต่างเวลาขยายออก 15 วัน
  - label ไหม้ = พิกเซล MCD64A1 ด้านในรอย (กัดขอบ 1 พิกเซล)
  - label ไม่ไหม้ = ไม่ไหม้ใน MCD64A1 และไม่มีจุดไฟ VIIRS ในรัศมี 2 กม.
  - ต้องมีอย่างน้อยฝั่งละ 15 จุด ไม่อย่างนั้นระบบข้ามขั้นนี้และแจ้งใน log

**พื้นที่ไหม้รายจังหวัด**
- ดึงภาพระดับความรุนแรงที่ `stats_scale` (ค่าเริ่มต้น 60 ม.) ใน EPSG:32647 ทีละชิ้นไม่เกิน 1024×1024 พิกเซล แล้วนับพิกเซลบนเซิร์ฟเวอร์ตามขอบเขตจังหวัด
- ตัวเลขที่จะตีพิมพ์ควรรันที่ 20 ม.
- "ไหม้" ในตาราง = ปานกลาง-ต่ำ + ปานกลาง-สูง + รุนแรงสูง และมีคอลัมน์ไหม้ตามเกณฑ์อัตโนมัติแยกไว้

**แปลภาพโดยผู้เชี่ยวชาญ** (แท็บ "ตรวจสอบภาคพื้นดิน")
- สุ่มพิกเซลแบบแบ่งชั้นตามผลแผนที่ (ไหม้ตามเกณฑ์อัตโนมัติ / ไม่ไหม้) ชั้นละ n จุด (ค่าเริ่มต้น 50) แล้วสลับลำดับจุด
- ผู้แปลดูเฉพาะภาพสีผสมเท็จก่อน/หลังไฟ ไม่เห็นผลแผนที่
- คำนวณ OA, user's และ producer's accuracy แบบถ่วงพื้นที่ และพื้นที่ไหม้ที่ปรับแก้แล้วพร้อมช่วงความเชื่อมั่น 95% (Olofsson et al., 2014) และ Cohen's Kappa ระหว่างผู้แปล 2 คนแรก

**ข้อมูลภาคสนาม:** ใช้จุดที่สำรวจตั้งแต่วันแรกของหน้าต่างก่อนไฟถึง 60 วันหลังหน้าต่างหลังไฟ และอยู่ในพื้นที่ศึกษา ระบบอ่านค่าแผนที่จาก raster ที่ `stats_scale`

---

## 4. ไฟล์ผลลัพธ์ของแต่ละงาน

| ไฟล์ | เนื้อหา |
|---|---|
| `NorthFire_results.zip` | ทุกไฟล์รวมกัน |
| `burn_area_by_province_ha.csv` | พื้นที่ (ha) 7 ระดับ + ไหม้ตามเกณฑ์อัตโนมัติ แยกตามปี ช่วง และจังหวัด |
| `severity_class_<ปี_ช่วง>_<สเกล>m.tif` | band 1 ระดับความรุนแรง (0–6, nodata 255), band 2 ไหม้ตามเกณฑ์อัตโนมัติ, band 3 การใช้ที่ดิน |
| `RBR_stack_<ปี_ช่วง>.tif` (ถ้าเลือก) | RBR, dNBR, dNDVI, NBRpre, NDWIpost (float32, nodata −9999) |
| `severity_lulc_<ปี_ช่วง>.tif` (ถ้าเลือก) | ระดับความรุนแรง + การใช้ที่ดิน |
| `validation_<ปี_ช่วง>.csv` | จุดตัวอย่าง: ค่าดัชนี, ระยะถึงจุด VIIRS, ชุดปรับเกณฑ์/ชุดทดสอบ, ผลจำแนก (และ MCD64A1 / รอยไหม้ AI ถ้ามี) |
| `accuracy_summary.csv` | OA, Kappa, F1 ฯลฯ ของทุกช่วงและทุกแหล่งอ้างอิง |
| `dl_labels_agree.csv` | จุดที่แผนที่และ VIIRS ให้ผลตรงกัน ใช้เป็น label สำหรับ deep learning |
| `hotspots_by_province_month.csv`, `hotspots_points.csv` | จุดความร้อนในพื้นที่และฤดูที่เลือก |
| `interpretation_<ปี_ช่วง>.csv` | ผลแปลภาพของผู้แปลทุกคน |
| `field_check_<ปี_ช่วง>.csv` | จุดภาคสนามเทียบกับแผนที่ |
| `params.json` | พารามิเตอร์ทั้งหมด, สรุปวิธี และแหล่งขอบเขตจังหวัด (สำหรับ reproducibility) |
| `provinces.geojson` | ขอบเขตจังหวัดที่ใช้ |

---

## 5. โครงสร้าง repository

```
├── Dockerfile               container สำหรับ Cloud Run
├── DEPLOY.md                คู่มือติดตั้งใช้งานจริง
├── requirements.txt
├── start.sh                 รันบนเครื่องตัวเอง (อ่านค่าจาก .env)
├── supabase/schema.sql      ตาราง, Row Level Security, trigger ประวัติ, storage buckets
└── backend/
    ├── app.py               FastAPI: API และไฟล์หน้าเว็บ
    ├── auth.py              ตรวจ access token ของ Supabase และบทบาทผู้ใช้
    ├── config.py            ค่าจาก environment variables
    ├── gee_engine.py        Earth Engine: composite, ดัชนี, offset, MCD64A1, Random Forest, tile, GeoTIFF
    ├── pipeline.py          งานวิเคราะห์เบื้องหลัง
    ├── hotspots.py          อ่าน FIRMS, นับจุดความร้อน, ระยะทาง, OA/Kappa, ปรับเกณฑ์, นับพื้นที่จาก raster
    ├── verify.py            สุ่มจุดแปลภาพ, ตัวประมาณของ Olofsson, Cohen's Kappa, ข้อมูลภาคสนาม
    ├── plots.py             อ่านจุดภาคสนามจาก Supabase
    ├── supa.py              Supabase REST / Storage (ฝั่งเซิร์ฟเวอร์)
    ├── store.py             เก็บและดึงไฟล์งานจาก Storage
    └── static/              index.html (ระบบหลัก), field.html (แอปภาคสนาม), auth.js, sw.js, manifest.json, privacy.html
```

---

## 6. ตั้งค่าและรันบนเครื่องตัวเอง

ต้องมี Python 3.11, โปรเจกต์ Google Earth Engine และ (แนะนำ) โปรเจกต์ Supabase ที่รัน `supabase/schema.sql` แล้ว

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

สร้างไฟล์ `.env` ไว้ในโฟลเดอร์หลัก (ไฟล์นี้ไม่ขึ้น git):
```
GEE_PROJECT=ee-thidapath
GEE_KEY_FILE=/ที่อยู่เต็ม/gee-key.json
SUPABASE_URL=https://xxxx.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
SUPABASE_SECRET_KEY=sb_secret_...
```
แล้วรัน `./start.sh` จากนั้นเปิด http://localhost:8000 (แอปภาคสนามอยู่ที่ `/field`)

| ตัวแปร | จำเป็น | หมายเหตุ |
|---|---|---|
| `GEE_PROJECT` | ✓ | Google Cloud project ที่ลงทะเบียน Earth Engine |
| `GEE_KEY_FILE` | บนเครื่องตัวเอง | ไฟล์ key ของ service account (บน Cloud Run ไม่ต้องใช้) |
| `SUPABASE_URL` | ✓ | |
| `SUPABASE_PUBLISHABLE_KEY` | ✓ | หรือ `SUPABASE_ANON_KEY` (รุ่นเก่า) ใช้ในเบราว์เซอร์ได้ |
| `SUPABASE_SECRET_KEY` | ✓ | หรือ `SUPABASE_SERVICE_KEY` (รุ่นเก่า) **ความลับ: ใช้ฝั่งเซิร์ฟเวอร์เท่านั้น** |
| `AUTH_GOOGLE` | – | `1` เพื่อแสดงปุ่ม "เข้าสู่ระบบด้วย Google" (ต้องเปิด Google provider ใน Supabase ก่อน) |

ระบบตรวจค่าเหล่านี้ตอนเริ่มทำงาน ถ้า URL หรือคีย์ผิดรูปแบบ (เช่น ใส่ URL ของ Cloud Run แทน Supabase หรือคีย์ยังเป็นข้อความตัวอย่าง) จะแจ้งใน Terminal และบนหน้าเข้าสู่ระบบ

ถ้าไม่ได้ตั้งค่า Supabase ระบบจะทำงานแบบผู้ใช้คนเดียวโดยไม่ต้องเข้าสู่ระบบ ใช้ทดสอบการวิเคราะห์ได้ แต่แอปภาคสนามจะบันทึกข้อมูลไม่ได้

---

## 7. ข้อจำกัดที่ควรทราบ

- **VIIRS ไม่ใช่ข้อมูลอ้างอิงภาคพื้นดิน:** จุดความร้อน 375 ม. บอกได้ว่ามีความร้อน ไม่ได้บอกขอบเขตรอยไหม้ เกณฑ์อัตโนมัติจึงเป็นเกณฑ์ที่สอดคล้องกับ VIIRS มากที่สุด ไม่ใช่เกณฑ์ที่ถูกต้องที่สุด ถ้าเกณฑ์ชนขอบล่าง (≤ 0.07) ระบบจะเตือน
- **MCD64A1 (500 ม.) มักตกหล่นไฟขนาดเล็ก:** ความสอดคล้องกับ MCD64A1 จึงเป็นค่าขั้นต่ำ ปี 2013–2018 แผนที่หลักใช้ Landsat เช่นเดียวกับแผนที่ AI จึงไม่อิสระเต็มที่
- **จุดภาคสนามไม่ได้มาจากการสุ่ม:** ควรรายงานแยกจากผลการแปลภาพ
- **tile แผนที่จาก Earth Engine หมดอายุภายในไม่กี่ชั่วโมง:** การคลิกดูค่าพิกเซลใช้ได้เฉพาะงานที่รันหลังเซิร์ฟเวอร์เริ่มทำงานรอบล่าสุด ส่วนตารางและไฟล์ยังอยู่ครบ
- **ลิงก์ดาวน์โหลดไฟล์ผลลัพธ์:** ใช้รหัสงานสุ่มยาว 128 บิตแทนการเข้าสู่ระบบ ผู้ที่ได้ลิงก์ไปจะเปิดได้
- **ขนาดไฟล์บน Supabase Storage:** แพ็กเกจฟรีจำกัดขนาดไฟล์ต่อชิ้น GeoTIFF ละเอียดสูงหลายจังหวัดอาจเก็บไม่ได้

---

## 8. เอกสารอ้างอิงหลัก

- Anucharn, T. et al. (2025). *International Journal of Geoinformatics*, 21(4). [เติมชื่อบทความและหน้า]
- [ผู้แต่ง] (2026). WildfireGO … *Applied System Innovation*, 9, 136. [เติมชื่อบทความเต็ม]
- Key, C.H., & Benson, N.C. (2006). Landscape Assessment (LA). In *FIREMON: Fire Effects Monitoring and Inventory System*. USDA Forest Service, RMRS-GTR-164-CD.
- Olofsson, P., Foody, G.M., Herold, M., Stehman, S.V., Woodcock, C.E., & Wulder, M.A. (2014). Good practices for estimating area and assessing accuracy of land change. *Remote Sensing of Environment*, 148, 42–57.
- Parks, S.A., Dillon, G.K., & Miller, C. (2014). A new metric for quantifying burn severity: the relativized burn ratio. *Remote Sensing*, 6(3), 1827–1844.

**ข้อมูล:** Copernicus Sentinel-2, USGS Landsat 8/9, NASA FIRMS VIIRS, NASA VNP14A1, NASA MCD64A1, Google Cloud Score+, ESA WorldCover, geoBoundaries / FAO GAUL — ใช้ตามเงื่อนไขของแต่ละแหล่ง

© 2026 ผู้พัฒนา NorthFire-AI · สงวนลิขสิทธิ์ (ยังไม่ได้กำหนดสัญญาอนุญาต)
