-- NorthFire-AI · role request at sign-up (run once in Supabase SQL Editor)
alter table public.profiles add column if not exists requested_role text not null default 'officer';

create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, full_name, agency, consent_at, requested_role)
  values (new.id, new.email,
          coalesce(new.raw_user_meta_data->>'full_name', ''),
          coalesce(new.raw_user_meta_data->>'agency', ''),
          nullif(new.raw_user_meta_data->>'consent_at', '')::timestamptz,
          case when new.raw_user_meta_data->>'requested_role' = 'researcher' then 'researcher' else 'officer' end);
  return new;
end $$;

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
