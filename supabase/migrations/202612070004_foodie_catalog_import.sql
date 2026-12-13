-- Two transactional ingestion paths. Only service_role may execute these entry points.
begin;

create function foodie_private.check_catalog_batch(payload jsonb) returns void
language plpgsql set search_path = '' as $$
begin
  if jsonb_typeof(payload) is distinct from 'array' then
    raise exception 'Expected a JSON array' using errcode = '22023';
  end if;
  if exists (
    select 1 from jsonb_array_elements(payload) p
    where jsonb_typeof(p) <> 'object'
       or coalesce(p->>'osm_type', '') not in ('node','way','relation')
       or coalesce(p->>'osm_id', '') !~ '^[1-9][0-9]*$'
  ) then
    raise exception 'Invalid OSM identity' using errcode = '22023';
  end if;
  if exists (
    select 1 from jsonb_array_elements(payload) p
    group by p->>'osm_type', (p->>'osm_id')::bigint having count(*) > 1
  ) then
    raise exception 'Duplicate OSM identity in batch' using errcode = '22023';
  end if;
end;
$$;

create function public.foodie_sync_osm(payload jsonb) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  item jsonb;
  incoming record;
  existing public.restaurants;
  raw_patch jsonb;
  raw_hours text;
  invalidate_hours boolean;
  affected integer := 0;
begin
  perform foodie_private.check_catalog_batch(payload);
  for item in select p from jsonb_array_elements(payload) p
      order by p->>'osm_type', (p->>'osm_id')::bigint loop
    select * into incoming from jsonb_to_record(item) as x(
      osm_type text, osm_id bigint, name text, latitude double precision,
      longitude double precision, category text, observed_at timestamptz,
      opening_hours_raw text, opening_hours_removed boolean
    );
    if incoming.observed_at is null or not isfinite(incoming.observed_at)
      or coalesce(btrim(incoming.name), '') = '' or coalesce(btrim(incoming.category), '') = ''
      or not coalesce(incoming.latitude between -90 and 90, false)
      or not coalesce(incoming.longitude between -180 and 180, false)
      or (incoming.opening_hours_removed is true and nullif(btrim(incoming.opening_hours_raw), '') is not null)
    then raise exception 'Invalid OSM observation' using errcode = '22023'; end if;

    select coalesce(jsonb_object_agg(key, value), '{}'::jsonb) into raw_patch
      from jsonb_each(item - array['osm_type','osm_id','observed_at','opening_hours_removed','opening_hours_raw'])
      where key = any(array['name','latitude','longitude','category','cuisines','cuisine_raw',
        'address','phone','website','source_tags'])
        and value not in ('null'::jsonb, '[]'::jsonb, '{}'::jsonb, '""'::jsonb);

    insert into public.restaurants(osm_type, osm_id, name, latitude, longitude, category)
      values (incoming.osm_type, incoming.osm_id, incoming.name,
              incoming.latitude, incoming.longitude, incoming.category)
      on conflict (osm_type, osm_id) do nothing;
    select * into strict existing from public.restaurants
      where osm_type = incoming.osm_type and osm_id = incoming.osm_id for update;

    if existing.osm_observed_at is not null and incoming.observed_at < existing.osm_observed_at then
      continue;
    end if;
    raw_hours := case when incoming.opening_hours_removed is true then null
      else coalesce(nullif(btrim(incoming.opening_hours_raw), ''), existing.opening_hours_raw) end;
    if incoming.observed_at = existing.osm_observed_at then
      if existing.osm_snapshot is distinct from existing.osm_snapshot || raw_patch
        or raw_hours is distinct from existing.opening_hours_raw then
        raise exception using errcode = 'PT409', message = 'Conflicting OSM observations';
      end if;
      continue;
    end if;

    invalidate_hours := existing.opening_hours_basis is distinct from 'independent'
      and existing.opening_hours_raw is distinct from raw_hours;
    update public.restaurants set
      osm_snapshot = existing.osm_snapshot || raw_patch,
      osm_observed_at = incoming.observed_at,
      opening_hours_raw = raw_hours,
      stale_opening_hours = case when invalidate_hours and existing.opening_hours is not null
        then existing.opening_hours else existing.stale_opening_hours end,
      opening_hours = case when invalidate_hours then null else existing.opening_hours end,
      is_open = case when invalidate_hours then null else existing.is_open end,
      opening_hours_stale = existing.opening_hours_stale
        or (invalidate_hours and existing.opening_hours is not null),
      updated_at = now()
    where id = existing.id;
    affected := affected + 1;
  end loop;
  return affected;
end;
$$;

-- Patches are reviewed field assignments. An empty/null replacement requires explicit intent.
create function public.foodie_apply_enrichment(payload jsonb) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  item jsonb;
  patch jsonb;
  evidence jsonb;
  explicit_empty jsonb;
  field text;
  value jsonb;
  day text;
  spans jsonb;
  span jsonb;
  existing public.restaurants;
  replacement public.restaurants;
  expected_raw text;
  basis text;
  affected integer := 0;
begin
  perform foodie_private.check_catalog_batch(payload);
  for item in select p from jsonb_array_elements(payload) p
      order by p->>'osm_type', (p->>'osm_id')::bigint loop
    patch := item->'fields';
    evidence := item->'provenance';
    explicit_empty := coalesce(item->'allow_empty', '[]'::jsonb);
    if jsonb_typeof(patch) is distinct from 'object' or patch = '{}'::jsonb
      or jsonb_typeof(evidence) is distinct from 'object'
      or jsonb_typeof(explicit_empty) is distinct from 'array'
      or not (patch ?& array(select jsonb_array_elements_text(explicit_empty)))
      or not (evidence ?& array(select jsonb_object_keys(patch)))
    then raise exception 'Expected a reviewed field patch with per-field provenance' using errcode = '22023'; end if;

    select * into existing from public.restaurants
      where osm_type = item->>'osm_type' and osm_id = (item->>'osm_id')::bigint for update;
    if not found then raise exception using errcode = 'PT404', message = 'OSM identity has not been staged'; end if;

    for field, value in select * from jsonb_each(patch) loop
      if not field = any(array['name','latitude','longitude','cuisines','price_min','price_max',
          'opening_hours','meal_periods','dietary_tags','address','image_url','google_place_id',
          'real_data','navigation','is_published'])
        or jsonb_typeof(evidence->field) is distinct from 'object' or evidence->field = '{}'::jsonb
        or value = '""'::jsonb
        or (value in ('null'::jsonb, '[]'::jsonb, '{}'::jsonb) and not explicit_empty ? field)
      then raise exception 'Invalid or unreviewed enrichment field %', field using errcode = '22023'; end if;
    end loop;

    replacement := jsonb_populate_record(existing, patch);
    if coalesce(btrim(replacement.name), '') = '' or replacement.cuisines is null
      or replacement.latitude is null or replacement.longitude is null or replacement.is_published is null
      or array_position(replacement.cuisines, null) is not null
      or array_position(replacement.meal_periods, null) is not null
    then raise exception 'Invalid required restaurant fields' using errcode = '22023'; end if;

    if patch ? 'opening_hours' and replacement.opening_hours is not null then
      basis := item->>'opening_hours_basis';
      expected_raw := item->>'expected_opening_hours_raw';
      if coalesce(basis, '') not in ('osm','independent')
        or (basis = 'osm' and (expected_raw is null or expected_raw is distinct from existing.opening_hours_raw))
        or jsonb_typeof(replacement.opening_hours) <> 'object'
      then raise exception 'Missing hours basis or OSM expression changed' using errcode = '22023'; end if;

      for day, spans in select * from jsonb_each(replacement.opening_hours) loop
        if day not in ('monday','tuesday','wednesday','thursday','friday','saturday','sunday')
          or jsonb_typeof(spans) <> 'array'
        then raise exception 'Invalid opening weekday or intervals' using errcode = '22023'; end if;
        for span in select * from jsonb_array_elements(spans) loop
          if jsonb_typeof(span) <> 'object'
            or coalesce(span->>'start','') !~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
            or coalesce(span->>'end','') !~ '^(([01][0-9]|2[0-3]):[0-5][0-9]|24:00)$'
            or span->>'start' = span->>'end'
          then raise exception 'Invalid opening interval' using errcode = '22023'; end if;
        end loop;
      end loop;
    end if;
    if patch ? 'real_data' and replacement.real_data is not null and (
      jsonb_typeof(replacement.real_data) <> 'object'
      or replacement.real_data - array['price_status','price_source','meal_periods_status','attribution','attribution_url'] <> '{}'::jsonb
      or coalesce(replacement.real_data->>'price_status', '') not in ('estimated','unknown')
      or coalesce(replacement.real_data->>'meal_periods_status', '') <> 'inferred'
      or coalesce(replacement.real_data->>'price_source','other') not in
        ('official_menu','delivery_menu','brand_reference','other')
      or coalesce(replacement.real_data->>'attribution','© OpenStreetMap contributors') <> '© OpenStreetMap contributors'
      or coalesce(replacement.real_data->>'attribution_url','https://www.openstreetmap.org/copyright')
        <> 'https://www.openstreetmap.org/copyright'
    ) then raise exception 'Invalid public real_data' using errcode = '22023'; end if;
    if replacement.real_data->>'price_status' = 'estimated'
        and (replacement.price_min is null or replacement.price_max is null)
      or replacement.real_data->>'price_status' = 'unknown'
        and (replacement.price_min is not null or replacement.price_max is not null
          or replacement.real_data->>'price_source' is not null)
    then raise exception 'Price values disagree with estimation status' using errcode = '22023'; end if;
    if patch ? 'navigation' and replacement.navigation is not null and (
      jsonb_typeof(replacement.navigation) <> 'object'
      or replacement.navigation - array['branch_name','address','verified_google_place_id'] <> '{}'::jsonb
      or (nullif(btrim(replacement.navigation->>'branch_name'), '') is null)
        <> (nullif(btrim(replacement.navigation->>'address'), '') is null)
      or (nullif(btrim(replacement.navigation->>'branch_name'), '') is null
          and nullif(btrim(replacement.navigation->>'verified_google_place_id'), '') is null)
      or exists (select 1 from jsonb_each(replacement.navigation) n
        where n.value <> 'null'::jsonb and
          (jsonb_typeof(n.value) <> 'string' or btrim(n.value #>> '{}') = ''))
    ) then raise exception 'Invalid verified navigation fields' using errcode = '22023'; end if;
    if patch ? 'navigation' and replacement.navigation->>'verified_google_place_id' is not null
      and coalesce(evidence->'navigation'->>'place_id_source_url','') !~ '^https://[^ /]+'
    then raise exception 'Verified Place ID requires source URL' using errcode = '22023'; end if;

    if patch ? 'opening_hours' then
      replacement.opening_hours_basis := case when replacement.opening_hours is not null then basis end;
      replacement.opening_hours_stale := false;
      replacement.is_open := null;
    end if;
    if replacement.is_published and (replacement.is_open is not null or
        (replacement.opening_hours is not null and replacement.opening_hours_basis is null))
    then raise exception 'Legacy hours require review before publication' using errcode = '22023'; end if;
    -- Keep evidence only for fields actually present. Existing evidence remains for other fields.
    replacement.provenance := existing.provenance || (
      select jsonb_object_agg(key, evidence->key) from jsonb_object_keys(patch) as k(key)
    );
    if replacement is not distinct from existing then continue; end if;

    update public.restaurants set
      name = replacement.name, latitude = replacement.latitude, longitude = replacement.longitude,
      cuisines = replacement.cuisines, price_min = replacement.price_min, price_max = replacement.price_max,
      opening_hours = replacement.opening_hours, is_open = replacement.is_open, meal_periods = replacement.meal_periods,
      dietary_tags = replacement.dietary_tags, address = replacement.address,
      image_url = replacement.image_url, google_place_id = replacement.google_place_id,
      real_data = replacement.real_data, navigation = replacement.navigation,
      provenance = replacement.provenance, opening_hours_basis = replacement.opening_hours_basis,
      opening_hours_stale = replacement.opening_hours_stale,
      is_published = replacement.is_published, enriched_at = now(), updated_at = now()
    where id = existing.id;
    affected := affected + 1;
  end loop;
  return affected;
end;
$$;

revoke all on function foodie_private.check_catalog_batch(jsonb) from public, anon, authenticated, service_role;
revoke all on function public.foodie_sync_osm(jsonb), public.foodie_apply_enrichment(jsonb)
  from public, anon, authenticated, service_role;
grant execute on function public.foodie_sync_osm(jsonb), public.foodie_apply_enrichment(jsonb)
  to service_role;

commit;
