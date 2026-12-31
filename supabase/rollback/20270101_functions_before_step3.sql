-- Undo STEP 3's database functions: bot_card and bot_put_listing exactly as
-- they were in the live project on January 1, 2027, before
-- 20270101090000_fields_and_program.sql. Checked against the live version.
--
-- First bring back the code from before STEP 3, then run this in the Supabase
-- SQL editor. It deletes nothing: saved programs, fields and roles stay in
-- the table, and the old code ignores them. The third allowed program value
-- ("both", 20270102090000) can stay.

create or replace function public.bot_card(o public.opportunities) returns jsonb
language sql stable set search_path = '' as $$
  select jsonb_strip_nulls(jsonb_build_object(
    'name', o.name,
    'logo', o.logo,
    'location', o.location,
    'applicationLink', o.application_link,
    -- A hidden listing must not look open in the backup file.
    'isClosed', case when o.is_closed or o.status <> 'published' then true end,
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
begin
  insert into public.companies as c (name_key, name, logo)
  values (key, card ->> 'name', card -> 'logo')
  on conflict (name_key) do update set logo = coalesce(excluded.logo, c.logo)
  returning c.id into company;

  insert into public.opportunities as o (
    position, application_link, company_id, name, logo, location, description, bio,
    opening_date, deadline, deadline_time, requires_letter, is_closed, page_slug,
    added_at, content_updated_at, last_verified_at
  ) values (
    new_position, card ->> 'applicationLink', company, card ->> 'name', card -> 'logo',
    card ->> 'location', card -> 'description', card ->> 'bio',
    (card ->> 'openingDate')::date, (card ->> 'deadline')::date, (card ->> 'deadlineTime')::time,
    (card ->> 'requiresLetter')::boolean, coalesce((card ->> 'isClosed')::boolean, false),
    card ->> 'pageSlug', (card ->> 'addedAt')::timestamptz,
    (card ->> 'contentUpdatedAt')::timestamptz, (card ->> 'lastVerifiedAt')::timestamptz
  )
  on conflict (application_link) do update set
    position = excluded.position, company_id = excluded.company_id, name = excluded.name,
    logo = excluded.logo, location = excluded.location, description = excluded.description,
    bio = excluded.bio, opening_date = excluded.opening_date, deadline = excluded.deadline,
    deadline_time = excluded.deadline_time, requires_letter = excluded.requires_letter,
    is_closed = excluded.is_closed, page_slug = excluded.page_slug, added_at = excluded.added_at,
    content_updated_at = excluded.content_updated_at, last_verified_at = excluded.last_verified_at;
end $$;
