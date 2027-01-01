-- Undo 20270102090000_program_both.sql: allow only "internship_coop" and
-- "tamheer" again, as before STEP 3. Run it in the Supabase SQL editor, after
-- bringing back the code from before STEP 3.
--
-- It deletes nothing. The database refuses it, and changes nothing, while a
-- listing is still saved as "both". Find those with:
--   select id, name from public.opportunities where program = 'both';

alter table public.opportunities
  drop constraint opportunities_program_check,
  add constraint opportunities_program_check check (program in ('internship_coop', 'tamheer'));
