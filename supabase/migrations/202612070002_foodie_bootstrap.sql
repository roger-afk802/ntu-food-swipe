-- Fresh installation only. See docs/supabase_schema_design.md for a legacy baseline.
begin;

create table public.restaurants (
  id uuid primary key default gen_random_uuid(),
  osm_type text not null check (osm_type in ('node','way','relation')),
  osm_id bigint not null check (osm_id > 0),
  name text not null check (length(trim(name)) > 0),
  latitude double precision not null check (latitude between -90 and 90),
  longitude double precision not null check (longitude between -180 and 180),
  category text not null,
  cuisines text[] not null default '{}',
  cuisine_raw text[] not null default '{}',
  price_min integer check (price_min is null or price_min >= 0),
  price_max integer check (price_max is null or price_max >= 0),
  meal_periods text[] not null default '{}',
  dietary_status jsonb not null default '{"no_beef":"unknown","no_pork":"unknown","vegetarian":"unknown","vegan":"unknown"}'::jsonb,
  opening_hours jsonb,
  opening_hours_raw text,
  is_open boolean,
  address text,
  phone text,
  website text,
  image_url text,
  google_place_id text,
  source text not null default 'openstreetmap',
  source_tags jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint restaurants_osm_unique unique(osm_type, osm_id),
  constraint restaurants_price_range check (price_min is null or price_max is null or price_max >= price_min),
  constraint restaurants_meal_periods check (meal_periods <@ array['breakfast','lunch','dinner','late_night']::text[])
);
create index restaurants_geo_idx on public.restaurants(latitude, longitude);
create index restaurants_cuisines_idx on public.restaurants using gin(cuisines);

create table public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  display_name text,
  avatar_url text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create table public.user_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  cuisines text[] not null default '{}',
  budget_min integer check (budget_min is null or budget_min >= 0),
  budget_max integer check (budget_max is null or budget_max >= 0),
  dietary_restrictions text[] not null default '{}',
  updated_at timestamptz not null default now(),
  check (budget_min is null or budget_max is null or budget_max >= budget_min)
);
create table public.swipe_records (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  restaurant_id uuid not null references public.restaurants(id) on delete restrict,
  direction text not null check (direction in ('left','right')),
  created_at timestamptz not null default now(),
  event_id uuid not null,
  unique(user_id, event_id)
);
create index swipe_records_user_time_idx on public.swipe_records(user_id, created_at desc);

create table public.visits (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  restaurant_id uuid not null references public.restaurants(id) on delete restrict,
  selected_at timestamptz not null default now(),
  confirmed_at timestamptz,
  status text not null default 'selected' check (status in ('selected','completed','cancelled')),
  event_id uuid not null,
  unique(user_id, event_id),
  unique(id, user_id),
  unique(id, user_id, restaurant_id),
  check ((status = 'completed') = (confirmed_at is not null))
);
create index visits_user_time_idx on public.visits(user_id, selected_at desc);
create table public.reviews (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  restaurant_id uuid not null references public.restaurants(id) on delete restrict,
  visit_id uuid not null,
  rating smallint not null check (rating between 1 and 5),
  comment text check (comment is null or length(comment) <= 4000),
  created_at timestamptz not null default now(),
  unique(visit_id),
  foreign key (visit_id, user_id, restaurant_id) references public.visits(id, user_id, restaurant_id) on delete cascade
);
create index reviews_restaurant_idx on public.reviews(restaurant_id, created_at desc);
create table public.collections (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  name text not null check (length(trim(name)) between 1 and 120),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique(owner_id, name),
  unique(id, owner_id)
);
create table public.collection_restaurants (
  collection_id uuid not null,
  owner_id uuid not null,
  restaurant_id uuid not null references public.restaurants(id) on delete restrict,
  created_at timestamptz not null default now(),
  primary key(collection_id, restaurant_id),
  foreign key(collection_id, owner_id) references public.collections(id, owner_id) on delete cascade
);
create index collection_restaurants_restaurant_idx on public.collection_restaurants(restaurant_id);

-- Default Supabase grants vary. Keep a partially applied bootstrap closed to clients.
do $$
declare relation text;
begin
  foreach relation in array array['restaurants','profiles','user_preferences','swipe_records',
      'visits','reviews','collections','collection_restaurants'] loop
    execute format('alter table public.%I enable row level security', relation);
    execute format('revoke all on table public.%I from public, anon, authenticated, service_role', relation);
  end loop;
end;
$$;

commit;
