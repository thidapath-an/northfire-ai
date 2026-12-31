# NorthFire-AI · Requirements that must never regress

Every rule below was asked for by the project owner. Each one has an automatic check in
`tests/test_requirements.py` (the R-number is in the test name). Run `./check.sh` before every
release; a change is not finished until all checks pass.

## Study area and time
- R1  Field points are shown only for the selected provinces and fire seasons; none before an area is chosen (step 1).
- R2  In "this month" view only records of the selected month are drawn; "whole year" is an explicit toggle.
- R3  Stored field records are clipped to the job's provinces (server and browser), also when the job keeps its boundary as a file.
- R4  Monthly periods are contiguous: pre-fire images end on the 1st of the month, post-fire images start on the 1st of the next month, so every fire of the month lies between the two images.
- R5  A field record counts for a period only if dated between the end of the pre-fire images and the day before the post-fire images.
- R6  Months Jan–May are selectable; default Feb–Apr.

## Data
- R7  Field data are imported once (step 3), stored in Supabase and reused automatically by every later run.
- R8  Re-importing the same file never duplicates records; two reports at the same place and day stay separate (report number in the id).
- R9  Field records actually reach training (a loader failure must raise a visible log line, never a silent skip).
- R10 Hotspots: VIIRS NOAA-20 + NOAA-21 (+ S-NPP until 1 Nov 2026); NOAA-21 falls back to NRT when no standard archive exists.

## Method
- R11 Training labels: burned = VIIRS ≤ 375 m and RBR ≥ 0.10; unburned = no VIIRS within 1 km and RBR < 0.05; unburned matched on land cover, elevation band and 5-season fire history.
- R12 Labels that score/choose models never use RBR (no circular 100 % accuracy).
- R13 A model whose map is implausible (burned share > max(40 %, 3 × visible scar)) is never chosen.
- R14 SVM is trained and applied on standardised features.
- R15 RBR auto threshold never below 0.10.
- R16 Reported accuracy comes from independent interpretation (Olofsson ± 95 % CI, Krippendorff's α, any number of interpreters) and field data; consensus needs ≥ 2 interpreters.
- R17 On the map, a pixel not marked burned but with a severity value is UNBURNED, never "no data".
- R18 Field accuracy is reported strict and with a one-pixel (~90 m) tolerance.

## Interface
- R19 Thai interface shows Thai district names; hovering shows "province · district".
- R20 The layer panel can always be reopened (toggle always visible, unfolds on wide screens).
- R21 Errors appear inline in the page (no browser pop-ups) with the file name of the chosen file shown.
- R22 User management is admin-only.

## Validation design (added 23 Dec 2026)
- R23 Block size = autocorrelation range from an empirical semivariogram of RBR on the random sample (spherical fit), kept within 2–20 km; 5 km only when the range cannot be estimated.
- R24 Models are compared by spatial block k-fold cross-validation (10 folds; 5 or 3 when a fold would hold fewer than 5 points of a class), scored on pooled out-of-fold predictions; no point is ever scored by a model trained on its own block.
- R24a Cross-validation and the leave-one-year-out test train local mirrors of the four models (same settings) on the extracted point features, so they use no Earth Engine quota; only the final model that classifies the image is trained in Earth Engine.
- R24b Field/library training records near a fold's test points are left out of that fold; the map threshold is calibrated on all clean points.
- R25 When two or more seasons are analysed, a leave-one-year-out test reports each model's Kappa on a season it never saw.
- R26 Field records are split train/test on a fixed grid whose cell = the autocorrelation range of that period (not a fixed 5 km).
- R27 Training points within the autocorrelation range of any independent field or library test point are left out of the final model, so those test sets stay spatially independent.

## Field data governance (added 23 Dec 2026)
- R28 Visibility: officer sees only own records; researcher sees own + records in provinces an admin assigned; admin sees all. Enforced by Supabase RLS (field_plots, photos, history) and by every server endpoint (fieldgov.scope_filter).
- R29 A record's province is computed in the database from its coordinates (PostGIS, province_bounds); the phone cannot set it.
- R30 Records start "pending"; only a researcher responsible for the province or an admin can approve/reject; nobody but an admin approves own records. Owners may edit/delete only while pending or returned; editing a returned record sends it back to pending.
- R31 Analyses use only approved records, as coordinates + date + status (no names, notes, photos). Imported official reports (ฟป.1) are stored as approved; a researcher may import only into assigned provinces.
- R32 The same person cannot record the same place (≤ ~30 m) twice on the same day (checked in the app and enforced by a database trigger).
- R33 The field app shows connection state (green online / orange offline or unsent), a clear confirmation after every save, and each record's review state.
Database rules are tested against PostgreSQL + PostGIS with tests/db/permissions.py (needs a local PostgreSQL).
- R34 "My records" in the field app lists only records that still need the officer (not sent, pending, returned). Approved records leave the list and are read on demand from "Approved history" (20 per page, filter by month); the duplicate check still asks the server, so approved records keep blocking duplicates.
- R35 Reviewers are told about waiting records by (a) a red count on the "Field data" button (refreshed every 2 min) and (b) one e-mail a day at 08:00, only when something waits: each researcher gets their own provinces (never their own records); admins get the whole system, records nobody can review, and records waiting more than 3 days. Sent by Cloud Scheduler → POST /api/cron/review-digest with the secret CRON_TOKEN.
- R36 Late entry: "Quick pin" keeps GPS + time on the phone as a draft (works offline, never sent until completed); a record can also be placed by tapping the satellite map or read from a photo's GPS/time. The observation date may not be in the future (app + database); entries more than 30 days late must name their source in Notes.
- R36a Quick pins of one day are numbered in order and drawn as numbered dots on the map (tap a dot to continue it); pinning within 30 m of an earlier pin of the same day asks first.
- R36b Optional auto-pin: while the app is open on screen (Wake Lock), staying within 50 m for 10 min adds one draft pin at the centre of the stay; no track is stored or sent, it stops after 4 h, and every auto pin still needs the officer to complete it.
- R37 The review queue shows where each position came from (GPS on site / quick pin / photo / map / typed / file) and how many days late it was entered, so reviewers can check late or map-picked records more closely.
- R38 The field check of a finished job (field_db) reports accuracy on the field TEST blocks only (same grid and block size as the run); records that trained the models are listed but not scored, because they inflate accuracy (Chiang Rai–Phayao Mar 2025: 67% on training blocks vs 42% on test blocks).

## R39 Prior-shift correction of the burned map
Classifiers are trained on a balanced sample, so a 0.5 cut over-maps burned area (interpretation 2023–2025: UA burned 0.27–0.41, mapped area 1.4–2× the estimate). Models are trained in PROBABILITY mode; the burned prevalence is estimated by EM (Saerens et al. 2002) from the posteriors on the province random sample, and the map threshold is the raw posterior where the adjusted posterior equals 0.5. CV/field/library scores and the plausibility share use the same threshold. Metrics report `prior` {pi_train, pi_est, threshold, share_at_05} per model. `prior_correction: false` in params turns it off. Tests: test_prior_*.

## R40 Interpretation guide
The guide gives a 4-step decision (post image → compare → four checks → answer), explicit rules for leaf fall, surface fire under canopy, old scars, fields, shadows, cloud/smoke, water/roads, and independence; in both languages; the rules panel opens the first time. Test: test_guide_rules.

## R41 Prior correction never empties a map
Run of 29 Dec 2026: EM on Earth Engine vote fractions ran to prevalence 0 (RF, SVM, CART) and set the threshold to 1.0, so March 2024 and 2025 maps had no burned pixel. The prevalence is now bounded by the image to 1–2.5 × the visible-scar share (bounds from the 2023–2025 interpretation, where the area-adjusted burned share was 1.4–2.1 × the scar share), the threshold is the random-sample quantile for that share (0.02–0.98), and any model map below ¼ of the visible-scar share is rejected like an over-mapped one. Metrics report pi_em, bounded and scar_share. Tests: test_prior_bounded_*, test_low_share_rejected.

## R42 Prefer models whose prevalence estimate stands on its own
Run of 29 Dec 2026 (2): in March 2023 SVM's EM estimate was clamped to the upper bound and SVM was still chosen, mapping 389,000 ha against ~229,000 ha estimated by interpretation. A model whose estimate was clamped (`bounded`) is now chosen only when no other model's estimate stood unclamped. Test: test_bounded_models_last.

## R43 Cross-province transfer test
`test_provinces` (step 4, "ทดสอบข้ามจังหวัด") holds provinces out of training entirely: their points get no training or model-selection label, every ฟป.1 report inside them is field test (none trains), and training points within one block size of those reports are removed as usual. The map still covers all selected provinces; metrics carry `transfer_test`. The API refuses test provinces outside the selection or leaving no training province. Tests: test_transfer_*.

## R44 Blind interpretation shows only what the reference rule uses
Audit of 31 Dec 2026: the guide asked about the "centre pixel", one tip said burn scars usually have hotspots nearby, and the hotspot, high-resolution and Planet buttons stayed available while interpreting. Now the question and step 1 name the 60 m reference circle and the ≥ 50 % rule (Thai and English); outside joint review the hotspot, high-resolution and Planet controls are hidden and switched off (map layers were already off); the pre/post comparison inset draws the same 60 m circle and 240 m ring as the main map instead of a fixed-size dot. Test: test_R44_blind_interpretation_controls.

## R45 Paired per-record results for field test reports
Requested 31 Dec 2026 for the paired comparison of the classifiers with RBR (Paper 1, Section 4.5). Every period that has field test records writes `field_paired_<period>.csv` (in the results ZIP): one row per test report with its record id and date, coordinates, reference status, spatial block id and block size, RBR, the 0/1 result of RBR at the fixed and calibrated thresholds, and for every classifier its score, its 0/1 result at 0.5 and at its adjusted threshold, plus the selected method. A failure to write the file is logged, never silent. Test: test_R45_field_paired_file.

## R46 Importing the same reports again never duplicates them
Incident of 31 Dec 2026: a revised version of the Lampang ฟป.1 file was imported again; its rows got new ids (the id includes the report number and rounded position), so 111 reports were stored twice and a run counted them twice. Now every import first compares each row with the active records already stored for those days, from any source: a row is skipped when a stored record lies within 30 m on the same day with the same status, unless both carry different report numbers (two fires at one place and day stay separate, R8). A row whose id is already stored is updated as before. The answer and the page report how many rows were skipped as duplicates. If the check cannot run, nothing is imported. Test: test_R46_reimport_skips_duplicates.
