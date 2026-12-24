# Local check of the Supabase rules: needs PostgreSQL 16 + PostGIS. Run: sudo bash tests/db/setup.sh && sudo python3 tests/db/permissions.py
set -e
D="$(cd "$(dirname "$0")" && pwd)"
su postgres -c "psql -q -c 'drop database if exists nf' -c 'create database nf'"
su postgres -c "psql -q -v ON_ERROR_STOP=1 -d nf -f $D/supabase_stub.sql -f $D/../../supabase/schema.sql" 2>&1 | grep -v NOTICE || true
su postgres -c "psql -q -v ON_ERROR_STOP=1 -d nf" <<'S'
insert into auth.users(id,email) values ('00000000-0000-0000-0000-00000000000a','admin@x'),('00000000-0000-0000-0000-00000000000b','res@x'),('00000000-0000-0000-0000-00000000000c','off@x'),('00000000-0000-0000-0000-00000000000d','res2@x'),('00000000-0000-0000-0000-00000000000e','off2@x');
update profiles set approved=true, role='admin' where email='admin@x';
update profiles set approved=true, role='researcher' where email in ('res@x','res2@x');
update profiles set approved=true where email in ('off@x','off2@x');
insert into field_plots(id,user_id,lat,lon,status) values ('old1','00000000-0000-0000-0000-00000000000c',19.9,99.8,'burned');
S
su postgres -c "psql -q -v ON_ERROR_STOP=1 -d nf -f $D/../../supabase/field_governance.sql" 2>&1 | grep -v NOTICE || true
su postgres -c "psql -q -v ON_ERROR_STOP=1 -d nf -f $D/../../supabase/field_governance.sql" 2>&1 | grep -v NOTICE || true
su postgres -c "psql -q -d nf -c 'grant all on all tables in schema public to authenticated, service_role' -c 'grant all on all tables in schema storage to authenticated' -c 'grant usage on schema extensions to authenticated' -c 'grant all on all tables in schema storage to service_role' -c 'grant usage on all sequences in schema storage to service_role, authenticated'"
