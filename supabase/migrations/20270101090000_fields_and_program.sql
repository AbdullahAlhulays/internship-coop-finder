-- STEP 3: the bot can now save a listing's program, fields and roles.
--
-- No table changes: the columns have been there since STEP 2. This only
-- teaches the two functions that translate between a companies.js card and
-- a row about them. A card carries these keys only when they say something,
-- so listings that aren't sorted yet look exactly as before.

create or replace function public.bot_card(o public.opportunities) returns jsonb
language sql stable set search_path = '' as $$
  select jsonb_strip_nulls(jsonb_build_object(
    'name', o.name,
    'logo', o.logo,
    'location', o.location,
    'applicationLink', o.application_link,
    -- A hidden listing must not look open in the backup file.
    'isClosed', case when o.is_closed or o.status <> 'published' then true end,
    'program', case when o.program <> 'internship_coop' then o.program end,
    'fields', case when o.fields <> '{}' then to_jsonb(o.fields) end,
    'roles', case when o.roles <> '{}' then to_jsonb(o.roles) end,
    'allMajors', case when o.all_majors then true end,
    'openingDate', o.opening_date,
    'deadline', o.deadline,
    'deadlineTime', to_char(o.deadline_time, 'HH24:MI'),
    'bio', o.bio,
    'description', o.description,
    'requiresLetter', o.requires_letter,
    'pageSlug', o.page_slug,
    'addedAt', to_char(o.added_at at time zone 'Asia/Riyadh', 'YYYY-MM-DD"T"HH24:MI:SS"+03:00"'),
    'contentUpdatedAt', to_char(o.content_updated_at at time zone 'Asia/Riyadh', 'YYYY-MM-DD"T"HH24:MI:SS"+03:00"'),
    'lastVerifiedAt', to_char(o.last_verified_at at time zone 'Asia/Riyadh', 'YYYY-MM-DD"T"HH24:MI:SS"+03:00"')
  ))
$$;

create or replace function public.bot_put_listing(card jsonb, new_position integer) returns void
language plpgsql set search_path = '' as $$
declare
  company bigint;
  key text := lower(regexp_replace(btrim(card ->> 'name'), '\s+', ' ', 'g'));
  card_fields text[] := array(select jsonb_array_elements_text(card -> 'fields'));
  every_major boolean := coalesce((card ->> 'allMajors')::boolean, false);
begin
  insert into public.companies as c (name_key, name, logo)
  values (key, card ->> 'name', card -> 'logo')
  on conflict (name_key) do update set logo = coalesce(excluded.logo, c.logo)
  returning c.id into company;

  insert into public.opportunities as o (
    position, application_link, company_id, name, logo, location, description, bio,
    opening_date, deadline, deadline_time, requires_letter, is_closed, page_slug,
    added_at, content_updated_at, last_verified_at,
    program, fields, roles, all_majors, majors_specified
  ) values (
    new_position, card ->> 'applicationLink', company, card ->> 'name', card -> 'logo',
    card ->> 'location', card -> 'description', card ->> 'bio',
    (card ->> 'openingDate')::date, (card ->> 'deadline')::date, (card ->> 'deadlineTime')::time,
    (card ->> 'requiresLetter')::boolean, coalesce((card ->> 'isClosed')::boolean, false),
    card ->> 'pageSlug', (card ->> 'addedAt')::timestamptz,
    (card ->> 'contentUpdatedAt')::timestamptz, (card ->> 'lastVerifiedAt')::timestamptz,
    coalesce(card ->> 'program', 'internship_coop'), card_fields,
    array(select jsonb_array_elements_text(card -> 'roles')), every_major,
    every_major or card_fields <> '{}'
  )
  on conflict (application_link) do update set
    position = excluded.position, company_id = excluded.company_id, name = excluded.name,
    logo = excluded.logo, location = excluded.location, description = excluded.description,
    bio = excluded.bio, opening_date = excluded.opening_date, deadline = excluded.deadline,
    deadline_time = excluded.deadline_time, requires_letter = excluded.requires_letter,
    is_closed = excluded.is_closed, page_slug = excluded.page_slug, added_at = excluded.added_at,
    content_updated_at = excluded.content_updated_at, last_verified_at = excluded.last_verified_at,
    program = excluded.program, fields = excluded.fields, roles = excluded.roles,
    all_majors = excluded.all_majors, majors_specified = excluded.majors_specified;
end $$;
