-- Shared contract migration for bootstrap 002 or the reviewed legacy 001 baseline.
begin;

-- Stop on policies requiring a site-specific access review. No changes survive this exception.
do $$
begin
  if exists (
    select 1 from pg_policies p
    join (values ('restaurants','restaurants_read'), ('profiles','profiles_owner_all'),
      ('user_preferences','preferences_owner_all'), ('swipe_records','swipes_owner_all'),
      ('visits','visits_owner_all'), ('reviews','reviews_owner_all'),
      ('collections','collections_owner_all'),
      ('collection_restaurants','collection_restaurants_owner_all')) as legacy(relation, policy)
      on p.tablename = legacy.relation
    where p.schemaname = 'public' and p.policyname <> legacy.policy
  ) then raise exception 'Unexpected access policies; review the existing baseline before upgrade'; end if;
end;
$$;

create schema foodie_private;
revoke all on schema foodie_private from public, anon, authenticated, service_role;

-- Keep every existing identity and foreign-key link. Only add derived/public identity.
alter table public.restaurants
  add column public_id text generated always as ('osm:' || osm_type || ':' || osm_id::text) stored unique,
  add column dietary_tags text[],
  add column real_data jsonb,
  add column navigation jsonb,
  add column provenance jsonb not null default '{}' check (jsonb_typeof(provenance) = 'object'),
  add column osm_snapshot jsonb not null default '{}' check (jsonb_typeof(osm_snapshot) = 'object'),
  add column osm_observed_at timestamptz,
  add column opening_hours_basis text check (opening_hours_basis in ('osm','independent')),
  add column opening_hours_stale boolean not null default false,
  add column stale_opening_hours jsonb,
  add column enriched_at timestamptz,
  add column is_published boolean not null default false,
  alter column meal_periods drop not null,
  alter column meal_periods drop default,
  add constraint foodie_dietary_tags check (
    dietary_tags <@ array['vegetarian','vegan','no_beef','no_pork']::text[]
    and array_position(dietary_tags, null) is null
  );

alter table public.user_preferences
  add column preferred_budget integer check (preferred_budget > 0);
update public.user_preferences set preferred_budget = budget_max where budget_max > 0;
alter table public.user_preferences add constraint foodie_preference_api_cuisines
  check (cardinality(cuisines) <= 30 and array_position(cuisines, null) is null) not valid;

alter table public.swipe_records alter column event_id type text using event_id::text,
  add constraint foodie_swipe_event_id check (event_id ~ '^[a-zA-Z0-9_.:-]{1,128}$');
alter table public.visits alter column event_id type text using event_id::text,
  add constraint foodie_visit_event_id check (event_id ~ '^[a-zA-Z0-9_.:-]{1,128}$'),
  add constraint foodie_confirmed_after_selection check (confirmed_at >= selected_at) not valid;
alter table public.reviews add constraint foodie_review_api_comment check (length(comment) <= 1000) not valid;
alter table public.collections
  drop constraint collections_owner_id_name_key,
  add constraint foodie_collection_api_name check (length(btrim(name)) between 1 and 100) not valid;
alter table public.collection_restaurants
  add column position smallint check (position between 0 and 99),
  add constraint foodie_collection_position_unique unique (collection_id, position),
  add constraint foodie_collection_new_position check (position is not null) not valid;

create index foodie_completed_meals_idx on public.visits(user_id, confirmed_at desc)
  where status = 'completed';
create index foodie_reviews_user_time_idx on public.reviews(user_id, created_at desc);
create index foodie_collections_owner_idx on public.collections(owner_id, created_at, id);
create index foodie_swipes_restaurant_idx on public.swipe_records(restaurant_id);
create index foodie_visits_restaurant_idx on public.visits(restaurant_id);

-- Remove broad legacy grants/policies. Private events are changed through guarded RPCs.
do $$
declare
  relation text;
  owner_column text;
begin
  foreach relation in array array['restaurants','profiles','user_preferences','swipe_records',
      'visits','reviews','collections','collection_restaurants'] loop
    execute format('alter table public.%I enable row level security', relation);
    execute format('revoke all on table public.%I from public, anon, authenticated, service_role', relation);
    if relation = 'restaurants' then
      execute 'drop policy if exists restaurants_read on public.restaurants';
    else
      execute format('drop policy if exists %I on public.%I',
        (case relation when 'user_preferences' then 'preferences'
          when 'swipe_records' then 'swipes' else relation end) || '_owner_all', relation);
      owner_column := case relation when 'profiles' then 'id'
        when 'collections' then 'owner_id' when 'collection_restaurants' then 'owner_id'
        else 'user_id' end;
      execute format('create policy foodie_owner_select on public.%I for select to authenticated
        using (%I = (select auth.uid()))', relation, owner_column);
      execute format('grant select on public.%I to authenticated', relation);
    end if;
  end loop;
end;
$$;

create policy foodie_public_catalog on public.restaurants for select to anon, authenticated using (is_published);
grant select (public_id, name, cuisines, latitude, longitude, price_min, price_max,
  is_open, opening_hours, opening_hours_stale, meal_periods, dietary_tags, address, image_url,
  google_place_id, real_data, navigation, updated_at) on public.restaurants to anon, authenticated;

create policy foodie_preferences_insert on public.user_preferences for insert to authenticated
  with check (user_id = (select auth.uid()));
create policy foodie_preferences_update on public.user_preferences for update to authenticated
  using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
grant insert (user_id, cuisines, preferred_budget), update (cuisines, preferred_budget)
  on public.user_preferences to authenticated;

create policy foodie_collections_insert on public.collections for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy foodie_collections_update on public.collections for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));
create policy foodie_collections_delete on public.collections for delete to authenticated
  using (owner_id = (select auth.uid()));
grant insert (owner_id, name), update (name), delete on public.collections to authenticated;

create policy foodie_members_insert on public.collection_restaurants for insert to authenticated
  with check (owner_id = (select auth.uid()) and exists (
    select 1 from public.collections c
    where c.id = collection_id and c.owner_id = (select auth.uid())
  ));
create policy foodie_members_update on public.collection_restaurants for update to authenticated
  using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()));
create policy foodie_members_delete on public.collection_restaurants for delete to authenticated
  using (owner_id = (select auth.uid()));
grant insert (collection_id, owner_id, restaurant_id, position), update (position), delete
  on public.collection_restaurants to authenticated;

-- Internal reads for a future trusted repository. Confirmation remains an explicit server write.
grant select on public.restaurants, public.profiles, public.user_preferences, public.swipe_records,
  public.visits, public.reviews, public.collections, public.collection_restaurants to service_role;
grant update (status, confirmed_at) on public.visits to service_role;

create function foodie_private.touch_updated_at() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end;
$$;
create trigger foodie_touch_preferences before update on public.user_preferences
  for each row execute function foodie_private.touch_updated_at();
create trigger foodie_touch_collections before update on public.collections
  for each row execute function foodie_private.touch_updated_at();

create function foodie_private.check_collection_restaurant() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if not exists (select 1 from public.restaurants where id = new.restaurant_id and is_published) then
    raise exception using errcode = 'PT404', message = 'Restaurant not found';
  end if;
  return new;
end;
$$;
create trigger foodie_check_collection_restaurant before insert on public.collection_restaurants
  for each row execute function foodie_private.check_collection_restaurant();
revoke all on function foodie_private.check_collection_restaurant()
  from public, anon, authenticated, service_role;

-- A dedicated trigger name avoids replacing an unrelated auth trigger.
create function foodie_private.create_profile() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  insert into public.profiles(id, display_name, avatar_url)
  values (new.id, nullif(new.raw_user_meta_data->>'full_name',''), nullif(new.raw_user_meta_data->>'avatar_url',''))
  on conflict (id) do nothing;
  return new;
end;
$$;
create trigger foodie_create_profile after insert on auth.users
  for each row execute function foodie_private.create_profile();
revoke all on function foodie_private.create_profile(), foodie_private.touch_updated_at()
  from public, anon, authenticated, service_role;

-- Neutralize execute rights on known legacy functions without rewriting the deployed source file.
do $$
begin
  if to_regprocedure('public.upsert_osm_restaurants(jsonb)') is not null then
    revoke all on function public.upsert_osm_restaurants(jsonb) from public, anon, authenticated, service_role;
  end if;
  if to_regprocedure('public.handle_new_user()') is not null then
    revoke all on function public.handle_new_user() from public, anon, authenticated, service_role;
  end if;
end;
$$;

-- SQLSTATE PT409/PT404 are translated by PostgREST, and can also be mapped by a repository.
create function public.foodie_record_swipe(restaurant text, event text, swipe_direction text)
returns public.swipe_records
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  restaurant_key uuid;
  result public.swipe_records;
begin
  if actor is null then raise exception using errcode = '42501', message = 'Authentication required'; end if;
  select id into restaurant_key from public.restaurants where public_id = restaurant and is_published;
  if not found then raise exception using errcode = 'PT404', message = 'Restaurant not found'; end if;
  insert into public.swipe_records(user_id, restaurant_id, event_id, direction)
    values (actor, restaurant_key, event, swipe_direction)
    on conflict (user_id, event_id) do nothing returning * into result;
  if not found then
    select * into strict result from public.swipe_records where user_id = actor and event_id = event;
    if result.restaurant_id is distinct from restaurant_key or result.direction is distinct from swipe_direction then
      raise exception using errcode = 'PT409', message = 'Swipe event already has different content';
    end if;
  end if;
  return result;
end;
$$;

create function public.foodie_select_visit(restaurant text, event text)
returns public.visits
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  restaurant_key uuid;
  result public.visits;
begin
  if actor is null then raise exception using errcode = '42501', message = 'Authentication required'; end if;
  select id into restaurant_key from public.restaurants where public_id = restaurant and is_published;
  if not found then raise exception using errcode = 'PT404', message = 'Restaurant not found'; end if;
  insert into public.visits(user_id, restaurant_id, event_id)
    values (actor, restaurant_key, event)
    on conflict (user_id, event_id) do nothing returning * into result;
  if not found then
    select * into strict result from public.visits where user_id = actor and event_id = event;
    if result.restaurant_id is distinct from restaurant_key then
      raise exception using errcode = 'PT409', message = 'Selection event already has different content';
    end if;
  end if;
  return result;
end;
$$;

create function public.foodie_record_review(visit uuid, stars integer, review_text text default null)
returns public.reviews
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  restaurant_key uuid;
  result public.reviews;
begin
  if actor is null then raise exception using errcode = '42501', message = 'Authentication required'; end if;
  select restaurant_id into restaurant_key from public.visits where id = visit and user_id = actor;
  if not found then raise exception using errcode = 'PT404', message = 'Visit not found'; end if;
  insert into public.reviews(visit_id, user_id, restaurant_id, rating, comment)
    values (visit, actor, restaurant_key, stars, review_text)
    on conflict (visit_id) do nothing returning * into result;
  if not found then
    select * into strict result from public.reviews where visit_id = visit and user_id = actor;
    if result.rating is distinct from stars or result.comment is distinct from review_text then
      raise exception using errcode = 'PT409', message = 'Visit already has a different review';
    end if;
  end if;
  return result;
end;
$$;
revoke all on function public.foodie_record_swipe(text,text,text), public.foodie_select_visit(text,text),
  public.foodie_record_review(uuid,integer,text) from public, anon, authenticated, service_role;
grant execute on function public.foodie_record_swipe(text,text,text), public.foodie_select_visit(text,text),
  public.foodie_record_review(uuid,integer,text) to authenticated;

commit;
