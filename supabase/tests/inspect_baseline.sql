-- Read-only inventory. For a disposable clone or a later authorized preflight only.
-- This reports structure, not restaurant or user rows.
select current_setting('server_version') as postgres_version,
  to_regclass('supabase_migrations.schema_migrations') as migration_log,
  to_regprocedure('public.upsert_osm_restaurants(jsonb)') as legacy_import,
  to_regprocedure('public.foodie_sync_osm(jsonb)') as reviewed_import;

select table_name, column_name, column_default, is_nullable, data_type, udt_name
from information_schema.columns
where table_schema = 'public' and table_name in (
  'restaurants','profiles','user_preferences','swipe_records','visits','reviews','collections','collection_restaurants'
)
order by table_name, ordinal_position;

select c.relname, k.conname, k.convalidated, pg_get_constraintdef(k.oid) as definition
from pg_constraint k join pg_class c on c.oid = k.conrelid
where c.relnamespace = 'public'::regnamespace and c.relname in (
  'restaurants','profiles','user_preferences','swipe_records','visits','reviews','collections','collection_restaurants'
)
order by c.relname, k.conname;

select tablename, policyname, roles, cmd, qual, with_check
from pg_policies where schemaname = 'public' and tablename in (
  'restaurants','profiles','user_preferences','swipe_records','visits','reviews','collections','collection_restaurants'
)
order by tablename, policyname;

select grantee, table_name, privilege_type
from information_schema.table_privileges
where table_schema = 'public' and table_name in (
  'restaurants','profiles','user_preferences','swipe_records','visits','reviews','collections','collection_restaurants'
)
order by table_name, grantee, privilege_type;
