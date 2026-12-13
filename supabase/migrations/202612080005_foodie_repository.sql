-- Adapt the public OSM identifier to the existing relational schema.
begin;

create function public.foodie_restaurant_public_ids(restaurant_keys uuid[])
returns table(restaurant_key uuid, public_id text)
language sql stable security definer set search_path = '' as $$
  select r.id, r.public_id
  from public.restaurants r
  where auth.uid() is not null and cardinality(restaurant_keys) <= 200
    and r.id = any(restaurant_keys)
    and (r.is_published
      or exists (select 1 from public.swipe_records s where s.restaurant_id = r.id and s.user_id = auth.uid())
      or exists (select 1 from public.visits v where v.restaurant_id = r.id and v.user_id = auth.uid())
      or exists (select 1 from public.collection_restaurants c where c.restaurant_id = r.id and c.owner_id = auth.uid()));
$$;

create function public.foodie_save_collection(target_collection uuid, new_name text, public_ids text[])
returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  collection_key uuid;
  restaurant_keys uuid[];
begin
  if actor is null then raise exception using errcode = '42501', message = 'Authentication required'; end if;
  if (target_collection is null and new_name is null)
    or (new_name is not null and length(btrim(new_name)) not between 1 and 100)
    or (new_name is null and public_ids is null)
    or (public_ids is not null and (cardinality(public_ids) > 100 or cardinality(public_ids) <>
        (select count(distinct item) from unnest(public_ids) as item))) then
    raise exception using errcode = 'PT422', message = 'Invalid collection';
  end if;

  if target_collection is null then
    insert into public.collections(owner_id, name) values (actor, btrim(new_name)) returning id into collection_key;
  else
    select id into collection_key from public.collections
      where id = target_collection and owner_id = actor for update;
    if not found then raise exception using errcode = 'PT404', message = 'Collection not found'; end if;
    if new_name is not null then
      update public.collections set name = btrim(new_name) where id = collection_key and owner_id = actor;
    end if;
  end if;

  if public_ids is not null then
    select coalesce(array_agg(r.id order by item.position), '{}'::uuid[]) into restaurant_keys
      from unnest(public_ids) with ordinality as item(public_id, position)
      join public.restaurants r on r.public_id = item.public_id and r.is_published;
    if cardinality(restaurant_keys) <> cardinality(public_ids) then
      raise exception using errcode = 'PT404', message = 'Restaurant not found';
    end if;
    delete from public.collection_restaurants where collection_id = collection_key and owner_id = actor;
    insert into public.collection_restaurants(collection_id, owner_id, restaurant_id, position)
      select collection_key, actor, item.id, (item.position - 1)::smallint
      from unnest(restaurant_keys) with ordinality as item(id, position);
  end if;
  return (select jsonb_build_object('id', c.id, 'name', c.name, 'user_id', c.owner_id,
    'restaurant_ids', coalesce((select jsonb_agg(r.public_id order by m.position nulls last, m.restaurant_id)
      from public.collection_restaurants m join public.restaurants r on r.id = m.restaurant_id
      where m.collection_id = c.id and m.owner_id = actor), '[]'::jsonb))
    from public.collections c where c.id = collection_key and c.owner_id = actor);
end;
$$;

revoke all on function public.foodie_restaurant_public_ids(uuid[]), public.foodie_save_collection(uuid,text,text[])
from public, anon, authenticated, service_role;
grant execute on function public.foodie_restaurant_public_ids(uuid[]), public.foodie_save_collection(uuid,text,text[])
to authenticated;

commit;
