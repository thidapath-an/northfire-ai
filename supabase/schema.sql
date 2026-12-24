-- =====================================================================
-- NorthFire-AI · Supabase schema
-- Run once in Supabase Dashboard → SQL Editor → New query → paste → Run
-- Roles:  officer    = field staff: add / edit / delete own plots
--         researcher = + run analyses, interpret imagery, read all plots
--         admin      = + approve users, change roles, edit any plot
-- New accounts start as unapproved officers until an admin approves them.
-- =====================================================================

-- ---------- profiles ---------------------------------------------------
create table if not exists public.profiles (
  id          uuid primary key references auth.users on delete cascade,
  email       text,
  full_name   text not null default '',
  agency      text not null default '',
  role        text not null default 'officer' check (role in ('officer','researcher','admin')),
  approved    boolean not null default false,
  consent_at  timestamptz,
  created_at  timestamptz not null default now()
);

alter table public.profiles add column if not exists requested_role text not null default 'officer';

create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, full_name, agency, consent_at, requested_role)
  values (new.id, new.email,
          coalesce(new.raw_user_meta_data->>'full_name', ''),
          coalesce(new.raw_user_meta_data->>'agency', ''),
          nullif(new.raw_user_meta_data->>'consent_at', '')::timestamptz,
          -- only officer or researcher can be asked for; admin is never self-requested
          case when new.raw_user_meta_data->>'requested_role' = 'researcher' then 'researcher' else 'officer' end);
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

create or replace function public.is_approved() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce((select approved from profiles where id = auth.uid()), false)
$$;

create or replace function public.is_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce((select approved and role = 'admin' from profiles where id = auth.uid()), false)
$$;

alter table public.profiles enable row level security;
drop policy if exists "profiles: read own or admin" on public.profiles;
create policy "profiles: read own or admin" on public.profiles
  for select using (id = auth.uid() or public.is_admin());
drop policy if exists "profiles: update own" on public.profiles;
create policy "profiles: update own" on public.profiles
  for update using (id = auth.uid()) with check (id = auth.uid());

-- users may change only their name and agency; role/approval go through admin_set_user()
revoke update on public.profiles from authenticated, anon;
grant update (full_name, agency) on public.profiles to authenticated;

create or replace function public.admin_set_user(uid uuid, new_role text, new_approved boolean)
returns void language plpgsql security definer set search_path = public as $$
begin
  if not public.is_admin() then raise exception 'admin only'; end if;
  if new_role not in ('officer','researcher','admin') then raise exception 'bad role'; end if;
  -- any decision by an admin closes the sign-up request (approve = researcher, decline = officer)
  update profiles set role = new_role, approved = new_approved,
         requested_role = case when new_role = 'admin' then requested_role else new_role end
   where id = uid;
end $$;
grant execute on function public.admin_set_user(uuid, text, boolean) to authenticated;

-- ---------- field plots -----------------------------------------------
create table if not exists public.field_plots (
  id              text primary key,                    -- generated on the phone (offline-safe)
  user_id         uuid not null default auth.uid() references auth.users,
  observed_at     timestamptz not null default now(),
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  lat             double precision not null check (lat between 5 and 21),
  lon             double precision not null check (lon between 97 and 106),
  gps_accuracy_m  real,
  source          text,
  officer         text,
  agency          text,
  status          text not null check (status in ('burned','unburned','active')),
  severity        text check (severity in ('','low','moderate','high','unknown')),
  fire_type       text,
  land_use        text,
  fuel            text,
  area_rai        real check (area_rai is null or area_rai >= 0),
  note            text,
  photos          text[] not null default '{}',        -- paths in bucket field-photos
  device          text,
  deleted_at      timestamptz                           -- soft delete: rows are never erased
);
create index if not exists field_plots_time on public.field_plots (observed_at);
create index if not exists field_plots_user on public.field_plots (user_id);
create index if not exists field_plots_latlon on public.field_plots (lat, lon);

-- audit trail: every change keeps the previous version
create table if not exists public.field_plot_history (
  hist_id     bigint generated always as identity primary key,
  plot_id     text not null,
  changed_by  uuid,
  changed_at  timestamptz not null default now(),
  old_row     jsonb not null
);

create or replace function public.field_plots_audit() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into field_plot_history (plot_id, changed_by, old_row) values (old.id, auth.uid(), to_jsonb(old));
  new.updated_at := now();
  new.user_id := old.user_id;            -- ownership can never be transferred
  return new;
end $$;
drop trigger if exists field_plots_audit on public.field_plots;
create trigger field_plots_audit before update on public.field_plots
  for each row execute function public.field_plots_audit();

alter table public.field_plots enable row level security;
alter table public.field_plot_history enable row level security;

drop policy if exists "plots: read" on public.field_plots;
create policy "plots: read" on public.field_plots
  for select using (public.is_approved() and (deleted_at is null or user_id = auth.uid() or public.is_admin()));
drop policy if exists "plots: insert own" on public.field_plots;
create policy "plots: insert own" on public.field_plots
  for insert with check (public.is_approved() and user_id = auth.uid());
drop policy if exists "plots: update own or admin" on public.field_plots;
create policy "plots: update own or admin" on public.field_plots
  for update using (public.is_approved() and (user_id = auth.uid() or public.is_admin()))
  with check (public.is_approved() and (user_id = auth.uid() or public.is_admin()));
-- no DELETE policy: deletion = setting deleted_at (keeps the research record)
drop policy if exists "history: admin read" on public.field_plot_history;
create policy "history: admin read" on public.field_plot_history for select using (public.is_admin());

-- ---------- storage ----------------------------------------------------
insert into storage.buckets (id, name, public) values ('field-photos', 'field-photos', false)
  on conflict (id) do nothing;
insert into storage.buckets (id, name, public) values ('jobs', 'jobs', false)
  on conflict (id) do nothing;          -- analysis outputs; only the server (service key) uses it

drop policy if exists "photos: read" on storage.objects;
create policy "photos: read" on storage.objects for select
  using (bucket_id = 'field-photos' and public.is_approved());
drop policy if exists "photos: upload own folder" on storage.objects;
create policy "photos: upload own folder" on storage.objects for insert
  with check (bucket_id = 'field-photos' and public.is_approved()
              and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "photos: change own folder" on storage.objects;
create policy "photos: change own folder" on storage.objects for update
  using (bucket_id = 'field-photos' and (storage.foldername(name))[1] = auth.uid()::text);
drop policy if exists "photos: delete own folder" on storage.objects;
create policy "photos: delete own folder" on storage.objects for delete
  using (bucket_id = 'field-photos' and (storage.foldername(name))[1] = auth.uid()::text);

-- ---------- after your first sign-up, make yourself admin (edit the e-mail) ----------
-- update public.profiles set role = 'admin', approved = true where email = 'you@up.ac.th';

-- ============================================================ reference point library (คลังจุดอ้างอิง)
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
