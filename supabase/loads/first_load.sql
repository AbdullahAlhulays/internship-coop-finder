-- First copy of the data into the real project, run once by hand on
-- 2026-12-31. Not a migration: it leaves nothing behind but the data, and
-- later copies are made by agent/storage.py (the Storage workflow).
--
-- The database reads the public files of one commit straight from GitHub, so
-- no secret key was needed. bot_sync() refuses to run once Supabase is the
-- main storage. The http extension exists only inside this transaction.
-- Kept as a record of what was run. Do not run it again.
begin;
create extension http with schema extensions;
select set_config('statement_timeout', '110s', true), extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS', '30000');
create temp table files on commit drop as
  select path, r.status, r.content
  from unnest(array['src/data/companies.js', 'state/pending.json', 'state/published.json',
                    'state/seen.json', 'state/link_checks.json']) path,
       lateral extensions.http_get(
         'https://raw.githubusercontent.com/AbdullahAlhulays/internship-coop-finder/6b968f726c15f508cb692d8fb4657b731d9e9d80/' || path) r;
create temp table loaded on commit drop as
select public.bot_sync(jsonb_build_object(
    -- companies.js is JavaScript: quote the field names, drop trailing commas.
    'listings', (select regexp_replace(regexp_replace(regexp_replace(
         substring(replace(content, E'\r', '') from 'const companyRecords = (\[.*?\n?\]);\s*\n\s*export const companies'),
         '^(\s*)([A-Za-z]+):', '\1"\2":', 'gn'),
         '([{,]\s*)(domain|file|en|ar):', '\1"\2":', 'g'), ',(\s*[}\]])', '\1', 'g')::jsonb
       from files where path = 'src/data/companies.js'),
    'pending', (select content::jsonb from files where path = 'state/pending.json'),
    'published', (select content::jsonb from files where path = 'state/published.json'),
    'seen', (select content::jsonb from files where path = 'state/seen.json'),
    'link_checks', (select content::jsonb from files where path = 'state/link_checks.json')),
  '6b968f726c15f508cb692d8fb4657b731d9e9d80', false) as report;
drop extension http;
select report from loaded;
commit;
