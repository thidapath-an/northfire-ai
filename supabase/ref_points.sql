-- -- ============================================================ reference point library (คลังจุดอ้างอิง)
-- Every interpreter answer is kept here, so later analyses of the same period reuse it
-- and deep-learning datasets can be exported. Written by the server (secret key) only.
create table if not exists public.ref_points (
  key text primary key,                       -- job|tag|pid|interpreter
  job_id text not null, tag text not null, year int, period text, sensor text,
  pre_start date, pre_end date, post_start date, post_end date,
  lat double precision not null, lon double precision not null,
  label text not null check (label in ('burned','unburned','unsure')),
  map_burned int, map_severity int,
  interpreter uuid, interpreter_name text,
  source text not null default 'interpretation',
  created_at timestamptz not null default now(), updated_at timestamptz not null default now()
);
create index if not exists ref_points_tag on public.ref_points(tag);
create index if not exists ref_points_ll on public.ref_points(lat, lon);
alter table public.ref_points enable row level security;
drop policy if exists "ref_points: approved read" on public.ref_points;
create policy "ref_points: approved read" on public.ref_points for select using (public.is_approved());
