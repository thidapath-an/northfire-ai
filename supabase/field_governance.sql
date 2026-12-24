-- =====================================================================
-- NorthFire-AI · field data governance (run ONCE in Supabase SQL Editor, after schema.sql;
-- safe to run again)
--
-- Who can do what with field records (field_plots):
--   officer    : add; see / edit / delete OWN records while they are pending or rejected
--   researcher : as officer, plus see / edit / delete / approve / reject every record in the
--                provinces an admin assigned to them (never approve their own records)
--   admin      : everything, in every province; assigns provinces to researchers
-- A record's province is computed in the database from its coordinates (PostGIS), so it cannot be
-- set by the phone. Records start "pending"; only "approved" records are used by analyses.
-- Records already in the table when this script first runs are marked approved.
-- =====================================================================

create extension if not exists postgis with schema extensions;

-- ---------- province boundaries (loaded by the admin from the web app: Users → "Load boundaries")
create table if not exists public.province_bounds (
  name    text primary key,                       -- English name, e.g. 'Chiang Rai'
  name_th text,
  geom    extensions.geometry(MultiPolygon, 4326) not null
);
create index if not exists province_bounds_gix on public.province_bounds using gist (geom);
alter table public.province_bounds enable row level security;
drop policy if exists "bounds: read" on public.province_bounds;
create policy "bounds: read" on public.province_bounds for select using (true);

-- ---------- which provinces each researcher is responsible for
create table if not exists public.user_provinces (
  user_id  uuid not null references auth.users on delete cascade,
  province text not null,
  primary key (user_id, province)
);
alter table public.user_provinces enable row level security;
drop policy if exists "user_provinces: read own or admin" on public.user_provinces;
create policy "user_provinces: read own or admin" on public.user_provinces
  for select using (user_id = auth.uid() or public.is_admin());

-- ---------- new columns on field_plots
alter table public.field_plots add column if not exists province text;
do $$ begin
  -- first run only: rows already stored are accepted; every later row starts as pending
  if not exists (select 1 from information_schema.columns
                 where table_schema = 'public' and table_name = 'field_plots' and column_name = 'review_status') then
    alter table public.field_plots add column review_status text not null default 'approved';
    alter table public.field_plots alter column review_status set default 'pending';
  end if;
  if not exists (select 1 from pg_constraint where conname = 'field_plots_review_chk') then
    alter table public.field_plots add constraint field_plots_review_chk
      check (review_status in ('pending', 'approved', 'rejected'));
  end if;
end $$;
alter table public.field_plots add column if not exists reviewed_by uuid;
alter table public.field_plots add column if not exists reviewed_at timestamptz;
alter table public.field_plots add column if not exists review_note text;
create index if not exists field_plots_prov on public.field_plots (province, observed_at);

-- ---------- helpers
create or replace function public.is_service() returns boolean
language sql stable as $$
  select coalesce(current_setting('request.jwt.claims', true)::jsonb ->> 'role', '') = 'service_role'
      or coalesce(current_setting('role', true), '') = 'service_role'
$$;

create or replace function public.province_at(p_lat double precision, p_lon double precision) returns text
language sql stable security definer set search_path = public, extensions as $$
  select name from public.province_bounds
   where st_intersects(geom, st_setsrid(st_makepoint(p_lon, p_lat), 4326)) limit 1
$$;

-- true for an admin, or an approved researcher assigned to province p
create or replace function public.manages(p text) returns boolean
language sql stable security definer set search_path = public as $$
  select public.is_admin() or (p is not null and exists (
    select 1 from public.profiles pr join public.user_provinces up on up.user_id = pr.id
     where pr.id = auth.uid() and pr.approved and pr.role = 'researcher' and up.province = p))
$$;

-- ---------- guard: province, review rules, duplicates
create or replace function public.field_plots_guard() returns trigger
language plpgsql security definer set search_path = public, extensions as $$
declare mgr boolean;
begin
  if tg_op = 'INSERT' or new.lat is distinct from old.lat or new.lon is distinct from old.lon then
    new.province := public.province_at(new.lat, new.lon);
  end if;
  if public.is_service() or auth.uid() is null then      -- the server (imports, maintenance)
    return new;
  end if;

  if tg_op = 'INSERT' then
    new.review_status := 'pending'; new.reviewed_by := null; new.reviewed_at := null; new.review_note := null;
    if new.observed_at > now() + interval '1 hour' then
      raise exception 'FUTURE_DATE' using errcode = '22007', hint = 'The survey date/time is in the future';
    end if;
    -- the same person cannot record the same place (within ~30 m) twice on the same day
    if exists (select 1 from public.field_plots f
                where f.id <> new.id and f.user_id = new.user_id and f.deleted_at is null
                  and abs(f.lat - new.lat) < 0.0003 and abs(f.lon - new.lon) < 0.0003
                  and (f.observed_at at time zone 'Asia/Bangkok')::date
                    = (new.observed_at at time zone 'Asia/Bangkok')::date) then
      raise exception 'DUPLICATE_POINT' using errcode = '23505',
        hint = 'This place (within about 30 m) is already recorded by you on this day';
    end if;
    return new;
  end if;

  -- UPDATE
  mgr := public.manages(old.province);
  if not mgr then
    -- owner: may not touch the review fields; editing a rejected record sends it back for review
    if new.review_status is distinct from old.review_status or new.reviewed_by is distinct from old.reviewed_by
       or new.reviewed_at is distinct from old.reviewed_at or new.review_note is distinct from old.review_note then
      raise exception 'REVIEW_NOT_ALLOWED' using errcode = '42501';
    end if;
    if old.review_status = 'rejected' and new.deleted_at is null then new.review_status := 'pending'; end if;
  elsif new.review_status is distinct from old.review_status then
    if old.user_id = auth.uid() and not public.is_admin() then
      raise exception 'OWN_RECORD_REVIEW' using errcode = '42501',
        hint = 'Another researcher or an admin must review your own records';
    end if;
    new.reviewed_by := auth.uid(); new.reviewed_at := now();
  else
    new.reviewed_by := old.reviewed_by; new.reviewed_at := old.reviewed_at;
  end if;
  return new;
end $$;
drop trigger if exists field_plots_guard on public.field_plots;
create trigger field_plots_guard before insert or update on public.field_plots
  for each row execute function public.field_plots_guard();

-- ---------- row level security
drop policy if exists "plots: read" on public.field_plots;
create policy "plots: read" on public.field_plots for select
  using (public.is_approved() and (user_id = auth.uid() or public.manages(province)));

drop policy if exists "plots: insert own" on public.field_plots;
create policy "plots: insert own" on public.field_plots for insert
  with check (public.is_approved() and user_id = auth.uid());

drop policy if exists "plots: update own or admin" on public.field_plots;
drop policy if exists "plots: update" on public.field_plots;
create policy "plots: update" on public.field_plots for update
  using (public.is_approved() and ((user_id = auth.uid() and review_status <> 'approved') or public.manages(province)))
  with check (public.is_approved() and (user_id = auth.uid() or public.manages(province)));

drop policy if exists "history: admin read" on public.field_plot_history;
drop policy if exists "history: read" on public.field_plot_history;
create policy "history: read" on public.field_plot_history for select
  using (public.is_admin() or exists (select 1 from public.field_plots f
                                       where f.id = plot_id and public.manages(f.province)));

-- photos: own folder, admin, or the researcher responsible for the record's province
drop policy if exists "photos: read" on storage.objects;
create policy "photos: read" on storage.objects for select using (
  bucket_id = 'field-photos' and public.is_approved() and (
    (storage.foldername(name))[1] = auth.uid()::text or public.is_admin()
    or exists (select 1 from public.field_plots f where name = any (f.photos) and public.manages(f.province))));

-- ---------- admin functions
create or replace function public.admin_set_provinces(uid uuid, provs text[]) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not public.is_admin() then raise exception 'admin only'; end if;
  delete from public.user_provinces where user_id = uid;
  insert into public.user_provinces (user_id, province)
    select uid, p from unnest(coalesce(provs, '{}')) as p where p <> '' on conflict do nothing;
end $$;
grant execute on function public.admin_set_provinces(uuid, text[]) to authenticated;

create or replace function public.load_province(p_name text, p_name_th text, p_geojson jsonb) returns void
language plpgsql security definer set search_path = public, extensions as $$
begin
  if not (public.is_admin() or public.is_service()) then raise exception 'admin only'; end if;
  insert into public.province_bounds (name, name_th, geom)
  values (p_name, p_name_th, st_multi(st_collectionextract(st_makevalid(st_setsrid(st_geomfromgeojson(p_geojson::text), 4326)), 3)))
  on conflict (name) do update set name_th = excluded.name_th, geom = excluded.geom;
end $$;

-- recompute the province of every record (after boundaries are loaded or changed)
create or replace function public.refresh_plot_provinces() returns integer
language plpgsql security definer set search_path = public, extensions as $$
declare n integer;
begin
  if not (public.is_admin() or public.is_service()) then raise exception 'admin only'; end if;
  update public.field_plots f set province = public.province_at(f.lat, f.lon)
   where f.province is distinct from public.province_at(f.lat, f.lon);
  get diagnostics n = row_count;
  return n;
end $$;
grant execute on function public.refresh_plot_provinces() to authenticated;
