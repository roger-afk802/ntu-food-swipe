-- Disposable database only.
begin;

insert into auth.users(id, raw_user_meta_data) values
 ('00000000-0000-4000-8000-000000000001', '{}'),
 ('00000000-0000-4000-8000-000000000002', '{}');

insert into public.restaurants(id, osm_type, osm_id, name, category, latitude, longitude, is_published) values
 ('00000000-0000-4000-8000-000000000011', 'node', 123, 'Synthetic A', 'restaurant', 25, 121, true),
 ('00000000-0000-4000-8000-000000000012', 'node', 124, 'Synthetic B', 'restaurant', 25, 121, true),
 ('00000000-0000-4000-8000-000000000013', 'node', 125, 'Synthetic hidden', 'restaurant', 25, 121, false);

do $$
begin
  if has_function_privilege('anon','public.foodie_save_collection(uuid,text,text[])','EXECUTE')
     or has_function_privilege('service_role','public.foodie_save_collection(uuid,text,text[])','EXECUTE')
     or has_function_privilege('anon','public.foodie_restaurant_public_ids(uuid[])','EXECUTE') then
    raise exception 'Unexpected RPC grants';
  end if;
end;
$$;

set local role authenticated;
select set_config('request.jwt.claim.sub','00000000-0000-4000-8000-000000000001',true);
do $$
declare
  saved jsonb;
  key uuid;
begin
  saved := public.foodie_save_collection(null, 'Synthetic Collection', array['osm:node:124','osm:node:123']);
  key := (saved->>'id')::uuid;
  if saved->'restaurant_ids' <> '["osm:node:124","osm:node:123"]'::jsonb then
    raise exception 'Input order not preserved';
  end if;
  saved := public.foodie_save_collection(key, 'Renamed collection', null);
  if saved->>'name' <> 'Renamed collection' or jsonb_array_length(saved->'restaurant_ids') <> 2 then
    raise exception 'Rename lost members';
  end if;
  begin
    perform public.foodie_save_collection(key, 'Invalid title', array['osm:node:125']);
    raise exception 'Unpublished restaurant saved';
  exception when sqlstate 'PT404' then null;
  end;
  if (select name from public.collections where id=key) <> 'Renamed collection' then
    raise exception 'Failed patch did not roll back';
  end if;
  if (select array_agg(public_id) from public.foodie_restaurant_public_ids(
          array['00000000-0000-4000-8000-000000000013'::uuid])) is not null then
    raise exception 'Hidden restaurant ID exposed';
  end if;
  perform set_config('request.jwt.claim.sub','00000000-0000-4000-8000-000000000002',true);
  begin
    perform public.foodie_save_collection(key, 'Cross-account update', '{}'::text[]);
    raise exception 'Cross-account update allowed';
  exception when sqlstate 'PT404' then null;
  end;
  if exists(select 1 from public.collections where id=key) then raise exception 'Collection exposed'; end if;
end;
$$;
rollback;
