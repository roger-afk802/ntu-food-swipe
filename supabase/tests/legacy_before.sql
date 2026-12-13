-- Synthetic rows to prove the reviewed legacy upgrade retains identifiers and data.
insert into auth.users(id, raw_user_meta_data)
  values ('10000000-0000-4000-8000-000000000001', '{}');
insert into public.restaurants(id,osm_type,osm_id,name,latitude,longitude,category,cuisines,opening_hours,opening_hours_raw)
  values ('10000000-0000-4000-8000-000000000011','node',91,'Synthetic legacy',25,121,'cafe',
    array['coffee'],'{"timezone":"Asia/Taipei","weekly":{"Mo":[]}}','Mo off');
insert into public.user_preferences (user_id, budget_min, budget_max)
  values ('10000000-0000-4000-8000-000000000001',30,100);
insert into public.swipe_records(user_id,restaurant_id,direction,event_id)
  values ('10000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000011',
    'right','10000000-0000-4000-8000-000000000021');
insert into public.visits (id,user_id,restaurant_id,event_id)
  values ('10000000-0000-4000-8000-000000000031','10000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000011','10000000-0000-4000-8000-000000000032');
insert into public.reviews (visit_id,user_id,restaurant_id,rating,comment)
  values ('10000000-0000-4000-8000-000000000031','10000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000011',5,repeat('x',1001));
insert into public.collections (id,owner_id,name)
  values ('10000000-0000-4000-8000-000000000041','10000000-0000-4000-8000-000000000001','Synthetic legacy');
insert into public.collection_restaurants(collection_id,owner_id,restaurant_id)
  values ('10000000-0000-4000-8000-000000000041','10000000-0000-4000-8000-000000000001',
    '10000000-0000-4000-8000-000000000011');
