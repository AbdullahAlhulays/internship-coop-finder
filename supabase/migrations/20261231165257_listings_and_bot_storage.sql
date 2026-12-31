-- STEP 2: listings and bot storage.
--
-- Two kinds of tables:
--   * opportunities: visitors may read published rows, public columns only.
--   * everything else: only the bot's secret key (service_role) can touch it.
-- Row Level Security is on everywhere, and access also needs an explicit
-- grant, so forgetting one of the two still exposes nothing.

-- ------------------------------------------------------------ tables

create table public.companies (
  id          bigint generated always as identity primary key,
  name_key    text not null unique,
  name        text not null,
  logo        jsonb,
  created_at  timestamptz not null default now()
);

create table public.opportunities (
  id                 bigint generated always as identity primary key,
  -- Page addresses (/companies/<slug>) are numbered by this order.
  position           integer not null,
  -- A listing's identity. Students' "applied" marks depend on it.
  application_link   text not null unique check (application_link <> ''),
  company_id         bigint references public.companies (id),
  name               text not null check (name <> ''),
  logo               jsonb,
  location           text,
  description        jsonb,
  bio                text,
  opening_date       date,
  deadline           date,
  deadline_time      time,
  requires_letter    boolean,
  is_closed          boolean not null default false,
  page_slug          text,
  added_at           timestamptz,
  content_updated_at timestamptz,
  last_verified_at   timestamptz,

  -- For STEP 3 (filters and Tamheer).
  program            text not null default 'internship_coop'
                     check (program in ('internship_coop', 'tamheer')),
  title              text,
  fields             text[] not null default '{}' check (fields <@ array[
                       'tech', 'engineering', 'finance', 'business', 'hr', 'marketing',
                       'sales', 'supply_chain', 'law', 'health', 'design', 'science_other']),
  roles              text[] not null default '{}',
  all_majors         boolean not null default false,
  majors_specified   boolean not null default false,

  -- Closed listings stay published: the site shows them as closed.
  status             text not null default 'published'
                     check (status in ('published', 'draft', 'hidden')),
  -- The end of the deadline day (or its hour) in Riyadh.
  expires_at         timestamptz generated always as (
                       (deadline + coalesce(deadline_time, time '23:59:59')) at time zone 'Asia/Riyadh'
                     ) stored,
  source             jsonb,

  version            bigint not null default 1,
  updated_at         timestamptz not null default now(),
  -- The card as last written to companies.js, the backup copy.
  mirror_card        jsonb
);
create index opportunities_company_id_idx on public.opportunities (company_id);

create table public.pending_cards (
  id          text primary key,
  record      jsonb not null,
  version     bigint not null default 1,
  updated_at  timestamptz not null default now()
);

create table public.link_checks (
  id          text primary key,             -- the application link
  record      jsonb not null,
  listing_id  text generated always as (record ->> 'id') stored,
  version     bigint not null default 1,
  updated_at  timestamptz not null default now()
);

create table public.published_posts (
  id          text primary key,             -- the application link
  record      jsonb not null,
  version     bigint not null default 1,
  updated_at  timestamptz not null default now()
);

create table public.seen_posts (
  channel     text not null,
  message_id  bigint not null,
  primary key (channel, message_id)
);

-- Which side the bot may write to. It follows state/storage.json and stops
-- both sides from being written at once while the switch happens.
create table public.bot_settings (
  id             boolean primary key default true check (id),
  writer         text not null default 'github'
                 check (writer in ('github', 'supabase', 'switching_back')),
  synced_commit  text,
  synced_at      timestamptz
);
insert into public.bot_settings default values;

-- ---------------------------------------------------------- triggers

create function public.guard_opportunity() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.application_link <> old.application_link then
    raise exception 'application_link of a listing can never change';
  end if;
  -- expires_at is generated from the deadline after this trigger runs.
  if (to_jsonb(new) - '{mirror_card,version,updated_at,expires_at}'::text[])
     is distinct from (to_jsonb(old) - '{mirror_card,version,updated_at,expires_at}'::text[]) then
    new.version := old.version + 1;
    new.updated_at := now();
  end if;
  return new;
end $$;

create trigger guard_opportunity before update on public.opportunities
  for each row execute function public.guard_opportunity();

create function public.bump_record_version() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.record is distinct from old.record then
    new.version := old.version + 1;
    new.updated_at := now();
  end if;
  return new;
end $$;

create trigger bump_version before update on public.pending_cards
  for each row execute function public.bump_record_version();
create trigger bump_version before update on public.link_checks
  for each row execute function public.bump_record_version();
create trigger bump_version before update on public.published_posts
  for each row execute function public.bump_record_version();

-- ----------------------------------------------- listing <-> card JSON
-- The one place that maps a companies.js card to a row and back.

create function public.bot_card(o public.opportunities) returns jsonb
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

create function public.bot_put_listing(card jsonb, new_position integer) returns void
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

-- Copies where each listing came from out of the publishing history.
create function public.bot_fill_sources() returns void
language sql set search_path = '' as $$
  update public.opportunities o set source = p.record
  from public.published_posts p
  where p.id = o.application_link and o.source is distinct from p.record
$$;

-- --------------------------------------------------- what the bot calls

-- Everything the bot needs, read at one moment.
create function public.bot_snapshot() returns jsonb
language sql stable set search_path = '' as $$
  select jsonb_build_object(
    'writer', (select writer from public.bot_settings),
    'synced_commit', (select synced_commit from public.bot_settings),
    'listings', coalesce((select jsonb_agg(jsonb_build_object(
        'card', public.bot_card(o), 'version', o.version, 'mirror', o.mirror_card) order by o.position, o.id)
      from public.opportunities o), '[]'),
    'pending', coalesce((select jsonb_object_agg(id, jsonb_build_object('record', record, 'version', version))
      from public.pending_cards), '{}'),
    'link_checks', coalesce((select jsonb_object_agg(id, jsonb_build_object('record', record, 'version', version))
      from public.link_checks), '{}'),
    'published', coalesce((select jsonb_object_agg(id, jsonb_build_object('record', record, 'version', version))
      from public.published_posts), '{}'),
    'seen', coalesce((select jsonb_object_agg(channel, ids) from (
        select channel, jsonb_agg(message_id order by message_id) as ids
        from public.seen_posts group by channel) s), '{}')
  )
$$;

-- Saves one job's changes, all or nothing. Every change names the version
-- it was based on; if someone else saved first the caller gets HTTP 409
-- and starts again from fresh data.
--   {"listings": [{"card": {...}, "version": 3 | null}],
--    "pending" | "link_checks" | "published": {id: {"record": {...} | null, "version": 2 | null}},
--    "seen": {channel: [message ids]}}
create function public.bot_apply(changes jsonb) returns jsonb
language plpgsql set search_path = '' as $$
declare
  current_writer text;
  item record;
  target text;
  found_version bigint;
  touched integer;
begin
  select writer into current_writer from public.bot_settings for share;
  if current_writer is distinct from 'supabase' then
    raise exception 'Supabase is not the main storage right now (%)', current_writer
      using errcode = 'PT409';
  end if;

  for item in select value from jsonb_array_elements(coalesce(changes -> 'listings', '[]')) loop
    found_version := null;
    select version into found_version from public.opportunities
      where application_link = item.value -> 'card' ->> 'applicationLink' for update;
    if found_version is distinct from (item.value ->> 'version')::bigint then
      raise exception 'listing % was changed by someone else', item.value -> 'card' ->> 'applicationLink'
        using errcode = 'PT409';
    end if;
    perform public.bot_put_listing(item.value -> 'card', coalesce(
      (select position from public.opportunities where application_link = item.value -> 'card' ->> 'applicationLink'),
      (select coalesce(max(position), 0) + 1 from public.opportunities)));
  end loop;

  foreach target in array array['pending', 'link_checks', 'published'] loop
    for item in select key, value from jsonb_each(coalesce(changes -> target, '{}')) loop
      if item.value ->> 'version' is null then
        execute format('insert into public.%I (id, record) values ($1, $2) on conflict do nothing',
          case target when 'pending' then 'pending_cards' when 'published' then 'published_posts' else target end)
          using item.key, item.value -> 'record';
      elsif jsonb_typeof(item.value -> 'record') = 'null' then
        execute format('delete from public.%I where id = $1 and version = $2',
          case target when 'pending' then 'pending_cards' when 'published' then 'published_posts' else target end)
          using item.key, (item.value ->> 'version')::bigint;
      else
        execute format('update public.%I set record = $2 where id = $1 and version = $3',
          case target when 'pending' then 'pending_cards' when 'published' then 'published_posts' else target end)
          using item.key, item.value -> 'record', (item.value ->> 'version')::bigint;
      end if;
      get diagnostics touched = row_count;
      if touched <> 1 then
        raise exception '% % was changed by someone else', target, item.key using errcode = 'PT409';
      end if;
    end loop;
  end loop;

  insert into public.seen_posts (channel, message_id)
  select s.key, m.value::bigint
  from jsonb_each(coalesce(changes -> 'seen', '{}')) s, jsonb_array_elements_text(s.value) m
  on conflict do nothing;

  perform public.bot_fill_sources();
  return jsonb_build_object('saved', true);
end $$;

-- Makes the database equal to the GitHub files. Only possible while GitHub
-- is the main storage, so it can never overwrite newer Supabase data.
-- Safe to run any number of times. A dry run does the same work, reports
-- the same numbers, and is then rolled back.
create function public.bot_sync(payload jsonb, commit_sha text, dry_run boolean default true) returns jsonb
language plpgsql set search_path = '' as $$
declare
  current_writer text;
  report jsonb := '{}';
  target text;
  tbl text;
  before_count bigint;
  added bigint;
  changed bigint;
  removed bigint;
  after_count bigint;
  item record;
begin
  select writer into current_writer from public.bot_settings for update;
  if current_writer is distinct from 'github' then
    raise exception 'GitHub is not the main storage right now (%), refusing to overwrite Supabase', current_writer
      using errcode = 'PT409';
  end if;
  if jsonb_array_length(payload -> 'listings') = 0 then
    raise exception 'the listings are empty, refusing to sync';
  end if;

  begin
    -- listings
    create temp table sync_before on commit drop as
      select application_link as link, version from public.opportunities;
    select count(*) into before_count from pg_temp.sync_before;
    for item in select value as card, ordinality::integer as pos
                from jsonb_array_elements(payload -> 'listings') with ordinality loop
      perform public.bot_put_listing(item.card, item.pos);
      update public.opportunities set mirror_card = item.card
        where application_link = item.card ->> 'applicationLink' and mirror_card is distinct from item.card;
    end loop;
    delete from public.opportunities o where not exists (
      select 1 from jsonb_array_elements(payload -> 'listings') l where l ->> 'applicationLink' = o.application_link);
    get diagnostics removed = row_count;
    select count(*) filter (where b.link is null), count(*) filter (where b.version <> o.version), count(*)
      into added, changed, after_count
      from public.opportunities o left join pg_temp.sync_before b on b.link = o.application_link;
    report := report || jsonb_build_object('listings', jsonb_build_object(
      'before', before_count, 'added', added, 'changed', changed, 'removed', removed, 'after', after_count));

    -- pending cards, link checks, publishing history
    foreach target in array array['pending', 'link_checks', 'published'] loop
      tbl := case target when 'pending' then 'pending_cards' when 'published' then 'published_posts' else target end;
      execute format('select count(*) from public.%I', tbl) into before_count;
      execute format('delete from public.%I where not ($1 ? id)', tbl) using payload -> target;
      get diagnostics removed = row_count;
      execute format('update public.%I t set record = j.value from jsonb_each($1) j
                      where j.key = t.id and t.record is distinct from j.value', tbl) using payload -> target;
      get diagnostics changed = row_count;
      execute format('insert into public.%I (id, record) select key, value from jsonb_each($1)
                      on conflict do nothing', tbl) using payload -> target;
      get diagnostics added = row_count;
      execute format('select count(*) from public.%I', tbl) into after_count;
      report := report || jsonb_build_object(target, jsonb_build_object(
        'before', before_count, 'added', added, 'changed', changed, 'removed', removed, 'after', after_count));
    end loop;

    -- seen posts
    create temp table sync_seen on commit drop as
      select distinct s.key as channel, m.value::bigint as message_id
      from jsonb_each(payload -> 'seen') s, jsonb_array_elements_text(s.value) m;
    select count(*) into before_count from public.seen_posts;
    delete from public.seen_posts p where not exists (
      select 1 from pg_temp.sync_seen s where s.channel = p.channel and s.message_id = p.message_id);
    get diagnostics removed = row_count;
    insert into public.seen_posts (channel, message_id)
      select channel, message_id from pg_temp.sync_seen on conflict do nothing;
    get diagnostics added = row_count;
    select count(*) into after_count from public.seen_posts;
    report := report || jsonb_build_object('seen', jsonb_build_object(
      'before', before_count, 'added', added, 'changed', 0, 'removed', removed, 'after', after_count));

    perform public.bot_fill_sources();
    delete from public.companies c where not exists (
      select 1 from public.opportunities o where o.company_id = c.id);
    report := report || jsonb_build_object('companies', (select count(*) from public.companies));
    update public.bot_settings set synced_commit = commit_sha, synced_at = now() where id;

    if dry_run then
      raise exception 'dry run' using errcode = 'DRYRN';
    end if;
  exception when sqlstate 'DRYRN' then
    null;  -- everything inside this block has been undone
  end;
  return report || jsonb_build_object('dry_run', dry_run);
end $$;

-- Moves the write gate, and returns the data as it was at that moment.
create function public.bot_set_writer(expected text, wanted text) returns jsonb
language plpgsql set search_path = '' as $$
declare
  current_writer text;
begin
  select writer into current_writer from public.bot_settings for update;
  if current_writer <> expected and current_writer <> wanted then
    raise exception 'the write gate is %, expected %', current_writer, expected using errcode = 'PT409';
  end if;
  update public.bot_settings set writer = wanted where id;
  return public.bot_snapshot();
end $$;

-- Remembers which cards are now in companies.js.
create function public.bot_mirrored(cards jsonb) returns void
language sql set search_path = '' as $$
  update public.opportunities o set mirror_card = c.value
  from jsonb_array_elements(cards) c
  where o.application_link = c.value ->> 'applicationLink'
$$;

-- ------------------------------------------------------------ security

alter table public.opportunities   enable row level security;
alter table public.companies       enable row level security;
alter table public.link_checks     enable row level security;
alter table public.pending_cards   enable row level security;
alter table public.published_posts enable row level security;
alter table public.seen_posts      enable row level security;
alter table public.bot_settings    enable row level security;

revoke all on all tables    in schema public from public, anon, authenticated, service_role;
revoke all on all sequences in schema public from public, anon, authenticated, service_role;
revoke all on all functions in schema public from public, anon, authenticated, service_role;
alter default privileges for role postgres in schema public revoke all on tables    from anon, authenticated;
alter default privileges for role postgres in schema public revoke all on sequences from anon, authenticated;
alter default privileges for role postgres in schema public revoke all on functions from anon, authenticated;
alter default privileges for role postgres revoke execute on functions from public;

-- The bot (secret key).
grant select, insert, update, delete on all tables in schema public to service_role;
grant usage on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;

-- Visitors: published listings, public columns, read only.
grant select (
  id, position, application_link, name, logo, location, description, bio, opening_date,
  deadline, deadline_time, requires_letter, is_closed, page_slug, added_at,
  content_updated_at, last_verified_at, program, title, fields, roles, all_majors,
  majors_specified, status, expires_at, updated_at
) on public.opportunities to anon;

create policy "Visitors read published listings" on public.opportunities
  for select to anon using (status = 'published');
