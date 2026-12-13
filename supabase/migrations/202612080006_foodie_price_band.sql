-- Add the existing application price-band representation to the catalog import RPC.
begin;

alter table public.restaurants
  add column price_band text,
  add constraint foodie_price_band_valid check (
    price_band is null or (
      price_band in ('up_to_100','100_to_150','150_to_200','200_to_300','300_to_500','500_plus')
      and price_min is null and price_max is null
    )
  );

grant select (price_band) on public.restaurants to anon, authenticated;

create or replace function public.foodie_apply_enrichment(payload jsonb) returns integer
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
          'price_band','opening_hours','meal_periods','dietary_tags','address','image_url','google_place_id',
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
    if replacement.price_band is not null
        and coalesce(replacement.real_data->>'price_status', '') <> 'estimated'
      or replacement.real_data->>'price_status' = 'estimated'
        and replacement.price_band is null
        and (replacement.price_min is null or replacement.price_max is null)
      or replacement.real_data->>'price_status' = 'unknown'
        and (replacement.price_band is not null or replacement.price_min is not null or replacement.price_max is not null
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
      price_band = replacement.price_band, opening_hours = replacement.opening_hours, is_open = replacement.is_open, meal_periods = replacement.meal_periods,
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

commit;
