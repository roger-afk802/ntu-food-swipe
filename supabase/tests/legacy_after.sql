do $$
begin
  if not exists (
    select 1 from public.restaurants
    where public_id = 'osm:node:91' and id = '10000000-0000-4000-8000-000000000011'
      and cuisines = array['coffee'] and opening_hours ? 'weekly' and not is_published
  ) or not exists (
    select 1 from public.swipe_records
    where event_id = '10000000-0000-4000-8000-000000000021'
      and restaurant_id = '10000000-0000-4000-8000-000000000011'
  ) or not exists (
    select 1 from public.visits v join public.reviews r on v.id = r.visit_id
    where v.id = '10000000-0000-4000-8000-000000000031'
      and v.event_id = '10000000-0000-4000-8000-000000000032' and length(r.comment) = 1001
  ) or not exists (
    select 1 from public.collection_restaurants
    where collection_id = '10000000-0000-4000-8000-000000000041'
      and restaurant_id = '10000000-0000-4000-8000-000000000011' and position is null
  ) or not exists (
    select 1 from public.user_preferences
    where user_id = '10000000-0000-4000-8000-000000000001'
      and preferred_budget = 100 and budget_min = 30 and budget_max = 100
  ) or has_function_privilege('service_role','public.upsert_osm_restaurants(jsonb)','EXECUTE') then
    raise exception 'Legacy upgrade changed rows, links, or left the legacy importer executable';
  end if;
end;
$$;
