-- Three more functions for the bot's secret key. Nothing is changed or
-- removed by running this file.

-- What bot_sync() would leave behind, so every field can be compared with
-- the GitHub files before switching. It does the real sync, reads the
-- result, and undoes all of it.
create function public.bot_preview_sync(payload jsonb, commit_sha text) returns jsonb
language plpgsql set search_path = '' as $$
declare
  report jsonb;
  result jsonb;
begin
  begin
    report := public.bot_sync(payload, commit_sha, false);
    result := public.bot_snapshot();
    raise exception 'preview' using errcode = 'DRYRN';
  exception when sqlstate 'DRYRN' then
    null;  -- everything inside this block has been undone
  end;
  return report || jsonb_build_object('dry_run', true, 'result', result);
end $$;

-- Every column of every row of every table, read at one moment. New tables
-- are included by themselves.
create function public.bot_backup() returns jsonb
language plpgsql stable set search_path = '' as $$
declare
  tables jsonb := '{}';
  rows jsonb;
  tbl text;
begin
  for tbl in select tablename from pg_catalog.pg_tables where schemaname = 'public' order by tablename loop
    execute format('select coalesce(jsonb_agg(to_jsonb(t)), ''[]'') from public.%I t', tbl) into rows;
    tables := tables || jsonb_build_object(tbl, rows);
  end loop;
  return jsonb_build_object('format', 1, 'taken_at', now(), 'tables', tables);
end $$;

-- Replaces the data in the tables with a backup, all or nothing, and
-- returns the tables as they are afterwards. The write gate is set to
-- `new_writer`, the side state/storage.json names now, not the one it
-- named on the day of the backup.
create function public.bot_restore(backup jsonb, new_writer text) returns jsonb
language plpgsql set search_path = '' as $$
declare
  -- A table comes after the ones it points to.
  known constant text[] := array['companies', 'opportunities', 'pending_cards', 'link_checks',
                                 'published_posts', 'seen_posts'];
  tbl text;
  cols text;
  unknown text;
begin
  perform 1 from public.bot_settings for update;  -- no save happens meanwhile
  if backup ->> 'format' is distinct from '1' then
    raise exception 'this is not a backup made by bot_backup()';
  end if;
  if jsonb_array_length(backup -> 'tables' -> 'opportunities') is null
     or jsonb_array_length(backup -> 'tables' -> 'opportunities') = 0 then
    raise exception 'the backup has no listings, refusing to restore';
  end if;
  select string_agg(t.key, ', ') into unknown
    from jsonb_object_keys(backup -> 'tables') as t(key)
    where t.key <> 'bot_settings' and t.key <> all (known);
  if unknown is not null then
    raise exception 'bot_restore() does not know these tables: %', unknown;
  end if;
  foreach tbl in array known loop
    if backup -> 'tables' -> tbl is null then
      raise exception 'the backup has no table %', tbl;
    end if;
  end loop;

  foreach tbl in array array(select k from unnest(known) with ordinality as u(k, n) order by n desc) loop
    execute format('delete from public.%I where true', tbl);
  end loop;

  foreach tbl in array known loop
    -- Columns the database calculates itself are left out, and columns
    -- added after the backup was made get their default.
    select string_agg(format('%I', a.attname), ', ' order by a.attnum) into cols
      from pg_catalog.pg_attribute a
      where a.attrelid = format('public.%I', tbl)::regclass and a.attnum > 0
        and not a.attisdropped and a.attgenerated = ''
        and backup -> 'tables' -> tbl -> 0 ? a.attname;
    if cols is not null then  -- null: the table was empty
      execute format('insert into public.%1$I (%2$s) overriding system value
                      select %2$s from jsonb_populate_recordset(null::public.%1$I, $1)', tbl, cols)
        using backup -> 'tables' -> tbl;
    end if;
  end loop;

  perform setval('public.companies_id_seq', (select coalesce(max(id), 0) + 1 from public.companies), false);
  perform setval('public.opportunities_id_seq', (select coalesce(max(id), 0) + 1 from public.opportunities), false);
  update public.bot_settings set writer = new_writer where id;
  return public.bot_backup();
end $$;

revoke all on function public.bot_preview_sync(jsonb, text), public.bot_backup(), public.bot_restore(jsonb, text)
  from public, anon, authenticated;
grant execute on function public.bot_preview_sync(jsonb, text), public.bot_backup(), public.bot_restore(jsonb, text)
  to service_role;
-- bot_restore() continues the numbering after the restored rows.
grant update on sequence public.companies_id_seq, public.opportunities_id_seq to service_role;
