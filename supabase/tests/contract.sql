-- Synthetic fixtures only. Run in a disposable database after migrations.
begin;
create schema foodie_test;
grant usage on schema foodie_test to anon, authenticated, service_role;
create function foodie_test.check(ok boolean, label text) returns void language plpgsql as $$
begin
  if ok is distinct from true then raise exception 'Assertion failed: %', label; end if;
end;
$$;
create function foodie_test.expect_error(statement text, expected text) returns void language plpgsql as $$
begin
  begin
    execute statement;
  exception when others then
    if sqlstate = expected then return; end if;
    raise;
  end;
  raise exception 'Expected SQLSTATE %', expected;
end;
$$;

insert into auth.users(id, raw_user_meta_data) values
  ('00000000-0000-4000-8000-000000000001', '{"full_name":"Synthetic A"}'),
  ('00000000-0000-4000-8000-000000000002', '{"full_name":"Synthetic B"}');

set local role service_role;
select foodie_test.check(public.foodie_sync_osm('[
  {"osm_type":"node","osm_id":11,"name":"Synthetic café","latitude":25,"longitude":121,
   "category":"cafe","observed_at":"2026-12-07T01:00:00Z","opening_hours_raw":"Mo 09:00-20:00"},
  {"osm_type":"way","osm_id":11,"name":"Synthetic shared numeric ID","latitude":25,"longitude":121,
   "category":"restaurant","observed_at":"2026-12-07T01:00:00Z"},
  {"osm_type":"node","osm_id":12,"name":"Synthetic private staging row","latitude":25,"longitude":121,
   "category":"restaurant","observed_at":"2026-12-07T01:00:00Z"}
]') = 3, 'batch stages separate natural keys');
select set_config('foodie_test.original_id',
  (select id::text from public.restaurants where public_id = 'osm:node:11'), true);

select set_config('foodie_test.enrichment', '[
  {"osm_type":"node","osm_id":11,"fields":{"name":"Synthetic curated café","cuisines":["coffee"],
    "price_min":50,"price_max":120,"opening_hours":{"monday":[{"start":"09:00","end":"24:00"}],"tuesday":[]},
    "meal_periods":["lunch"],"dietary_tags":[],"is_published":true,
    "real_data":{"price_status":"estimated","price_source":"other","meal_periods_status":"inferred"},
    "navigation":{"branch_name":"Synthetic branch","address":"Synthetic fixture address"}},
   "opening_hours_basis":"osm","expected_opening_hours_raw":"Mo 09:00-20:00","allow_empty":["dietary_tags"],
   "provenance":{"name":{"status":"synthetic"},"cuisines":{"status":"synthetic"},
     "price_min":{"status":"synthetic"},"price_max":{"status":"synthetic"},
     "opening_hours":{"status":"synthetic"},"meal_periods":{"status":"synthetic"},
     "dietary_tags":{"status":"synthetic"},"is_published":{"status":"synthetic"},
     "real_data":{"status":"synthetic"},"navigation":{"status":"synthetic"}}},
  {"osm_type":"way","osm_id":11,"fields":{"is_published":true},
   "provenance":{"is_published":{"status":"synthetic"}}}
]', true);
select foodie_test.check(public.foodie_apply_enrichment(current_setting('foodie_test.enrichment')::jsonb) = 2,
  'apply reviewed values');
select foodie_test.check(public.foodie_apply_enrichment(current_setting('foodie_test.enrichment')::jsonb) = 0,
  'identical enrichment replay is a no-op');

select foodie_test.expect_error($q$
  select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,
    "fields":{"price_min":null},"provenance":{"price_min":{"status":"synthetic"}}}]')
$q$, '22023');
select foodie_test.expect_error($q$
  select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,
    "fields":{"price_max":1},"provenance":{"price_max":{"status":"synthetic"}}}]')
$q$, '23514');
select foodie_test.expect_error($q$
  select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,
    "fields":{"opening_hours":{"monday":[{"start":"24:00","end":"10:00"}]}},
    "opening_hours_basis":"independent","provenance":{"opening_hours":{"status":"synthetic"}}}]')
$q$, '22023');

savepoint preview;
select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,"fields":{"price_max":130},
  "provenance":{"price_max":{"status":"synthetic preview"}}}]');
rollback to preview;
select foodie_test.check((select price_max = 120 from public.restaurants where public_id = 'osm:node:11'),
  'valid preview rolled back');
select foodie_test.expect_error($q$
  select public.foodie_apply_enrichment('[
    {"osm_type":"node","osm_id":11,"fields":{"price_max":130},
     "provenance":{"price_max":{"status":"synthetic"}}},
    {"osm_type":"node","osm_id":12,"fields":{"price_min":100,"price_max":1},
     "provenance":{"price_min":{"status":"synthetic"},"price_max":{"status":"synthetic"}}}
  ]')
$q$, '23514');
select foodie_test.check((select price_max = 120 from public.restaurants where public_id = 'osm:node:11'),
  'failed batch rolled back its earlier row');

select foodie_test.check(public.foodie_sync_osm('[
  {"osm_type":"node","osm_id":11,"name":"Synthetic raw revision","latitude":25.1,"longitude":121,
   "category":"cafe","observed_at":"2026-12-07T02:00:00Z","opening_hours_raw":"Mo 10:00-20:00","cuisines":[]}
]') = 1, 'new snapshot accepted');
select foodie_test.check(public.foodie_sync_osm('[
  {"osm_type":"node","osm_id":11,"name":"Synthetic raw revision","latitude":25.1,"longitude":121,
   "category":"cafe","observed_at":"2026-12-07T02:00:00Z","opening_hours_raw":"Mo 10:00-20:00","cuisines":[]}
]') = 0, 'same source observation is a no-op');
select foodie_test.check((select id::text = current_setting('foodie_test.original_id') and name = 'Synthetic curated café'
  and cuisines = array['coffee'] and latitude = 25 and price_max = 120 and opening_hours_stale
  and opening_hours is null and stale_opening_hours is not null
  and provenance->'opening_hours' is not null and navigation is not null
  from public.restaurants where public_id = 'osm:node:11'),
  'UUID and enrichment survive, stale schedule stops being effective');

select foodie_test.expect_error($q$
  select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,
    "fields":{"opening_hours":{"monday":[{"start":"09:00","end":"20:00"}]}},
    "opening_hours_basis":"osm","expected_opening_hours_raw":"Mo 09:00-20:00",
    "provenance":{"opening_hours":{"status":"synthetic"}}}]')
$q$, '22023');
select public.foodie_apply_enrichment('[{"osm_type":"node","osm_id":11,
  "fields":{"opening_hours":{"monday":[{"start":"10:00","end":"20:00"}]}},
  "opening_hours_basis":"independent","provenance":{"opening_hours":{"status":"synthetic independent"}}}]');
select public.foodie_sync_osm('[{"osm_type":"node","osm_id":11,"name":"Synthetic raw revision",
  "latitude":25.1,"longitude":121,"category":"cafe","observed_at":"2026-12-07T03:00:00Z",
  "opening_hours_removed":true}]');
select foodie_test.check((select not opening_hours_stale and opening_hours is not null
  and opening_hours_raw is null from public.restaurants where public_id = 'osm:node:11'),
  'independent hours survive explicitly removed raw hours');

set local role anon;
select foodie_test.check((select count(public_id) = 2 from public.restaurants), 'anonymous catalog only published rows');
select foodie_test.expect_error('select provenance from public.restaurants', '42501');
select foodie_test.expect_error('select * from public.profiles', '42501');
select foodie_test.expect_error($q$ select public.foodie_sync_osm('[]') $q$, '42501');
select foodie_test.expect_error($q$ select public.foodie_record_swipe('osm:node:11','a','right') $q$, '42501');

set local role authenticated;
select foodie_test.expect_error($q$ select public.foodie_record_swipe('osm:node:11','a','right') $q$, '42501');
select set_config('request.jwt.claim.sub','00000000-0000-4000-8000-000000000001',true);
select foodie_test.check((select count(*) = 1 from public.profiles), 'A reads own profile');
select foodie_test.expect_error($q$ select public.foodie_apply_enrichment('[]') $q$, '42501');
select foodie_test.expect_error($q$
  insert into public.user_preferences(user_id,preferred_budget)
  values ('00000000-0000-4000-8000-000000000002',100)
$q$, '42501');
insert into public.user_preferences(user_id,preferred_budget) values (auth.uid(),150);

select set_config('foodie_test.swipe', public.foodie_record_swipe('osm:node:11','swipe:1','right')::text, true);
select foodie_test.check(public.foodie_record_swipe('osm:node:11','swipe:1','right')::text
  = current_setting('foodie_test.swipe'),'swipe replay returns original identifier and timestamp');
select foodie_test.expect_error($q$
  select public.foodie_record_swipe('osm:node:11','swipe:1','left')
$q$,'PT409');
select foodie_test.expect_error($q$
  select public.foodie_record_swipe('osm:node:12','swipe:2','right')
$q$,'PT404');

select set_config('foodie_test.visit', (public.foodie_select_visit('osm:node:11','visit:1')).id::text, true);
select foodie_test.check((public.foodie_select_visit('osm:node:11','visit:1')).id::text
  = current_setting('foodie_test.visit'),'selection replay is stable');
select foodie_test.expect_error($q$ select public.foodie_select_visit('osm:way:11','visit:1') $q$,'PT409');
select foodie_test.expect_error($q$ update public.visits set status = 'completed', confirmed_at = now() $q$,'42501');

select set_config('foodie_test.review',
  public.foodie_record_review(current_setting('foodie_test.visit')::uuid,5,null)::text,true);
select foodie_test.check(public.foodie_record_review(current_setting('foodie_test.visit')::uuid,5,null)::text
  = current_setting('foodie_test.review'),'selected visit can be reviewed, null comment retry is stable');
select foodie_test.expect_error($q$
  select public.foodie_record_review(current_setting('foodie_test.visit')::uuid,5,'changed')
$q$,'PT409');
select foodie_test.check((select count(*) = 0 from public.visits where status = 'completed'),
  'select and review do not create a meal');

with inserted as (insert into public.collections(owner_id,name) values (auth.uid(),'same label') returning id)
select set_config('foodie_test.collection', id::text, true) from inserted;
insert into public.collections(owner_id,name) values (auth.uid(),'same label');
insert into public.collection_restaurants(collection_id,owner_id,restaurant_id,position)
  values (current_setting('foodie_test.collection')::uuid, auth.uid(),
    current_setting('foodie_test.original_id')::uuid, 0);
select foodie_test.expect_error($q$
  insert into public.collection_restaurants(collection_id,owner_id,restaurant_id,position)
    values (current_setting('foodie_test.collection')::uuid, auth.uid(),
      current_setting('foodie_test.original_id')::uuid, 1)
$q$,'23505');

select set_config('request.jwt.claim.sub','00000000-0000-4000-8000-000000000002',true);
select foodie_test.check((select count(*) = 1 from public.profiles), 'B reads own profile');
select foodie_test.check((select count(*) = 0 from public.user_preferences), 'B cannot read A preferences');
select foodie_test.check((select count(*) = 0 from public.swipe_records), 'B cannot read A swipes');
select foodie_test.check((select count(*) = 0 from public.visits), 'B cannot read A visits');
select foodie_test.check((select count(*) = 0 from public.reviews), 'B cannot read A reviews');
select foodie_test.check((select count(*) = 0 from public.collections), 'B cannot read A collections');
select foodie_test.check((select count(*) = 0 from public.collection_restaurants), 'B cannot read A members');
with altered as (update public.collections set name = 'unauthorized' returning id)
select foodie_test.check(count(*) = 0, 'B cannot modify A collection') from altered;
with removed as (delete from public.collections returning id)
select foodie_test.check(count(*) = 0, 'B cannot delete A collection') from removed;
select foodie_test.expect_error($q$
  select public.foodie_record_review(current_setting('foodie_test.visit')::uuid,5,null)
$q$,'PT404');
select foodie_test.expect_error($q$
  insert into public.collection_restaurants(collection_id,owner_id,restaurant_id,position)
  values (current_setting('foodie_test.collection')::uuid, auth.uid(),
    current_setting('foodie_test.original_id')::uuid, 1)
$q$,'42501');
select foodie_test.expect_error($q$
  insert into public.collection_restaurants(collection_id,owner_id,restaurant_id,position)
  values (current_setting('foodie_test.collection')::uuid,
    '00000000-0000-4000-8000-000000000001',current_setting('foodie_test.original_id')::uuid,1)
$q$,'42501');
select foodie_test.check((public.foodie_record_swipe('osm:node:11','swipe:1','left')).user_id = auth.uid(),
  'another user can reuse an event ID independently');

set local role service_role;
update public.visits set status = 'completed', confirmed_at = now()
  where id = current_setting('foodie_test.visit')::uuid
    and user_id = '00000000-0000-4000-8000-000000000001';
select foodie_test.check((select count(*) = 1 from public.visits
  where status = 'completed' and confirmed_at is not null), 'explicit trusted completion creates meal history');

reset role;
select foodie_test.expect_error($q$
  insert into public.collection_restaurants(collection_id,owner_id,restaurant_id,position)
  values (current_setting('foodie_test.collection')::uuid,
    '00000000-0000-4000-8000-000000000002',
    (select id from public.restaurants where public_id = 'osm:way:11'), 1)
$q$,'23503');
rollback;
