-- STEP 3: a listing can offer Tamheer and student training at the same
-- time ("both"), and is then shown on the main page and on /tamheer.
-- This only allows one more value. No data changes.

alter table public.opportunities
  drop constraint opportunities_program_check,
  add constraint opportunities_program_check check (program in ('internship_coop', 'tamheer', 'both'));
