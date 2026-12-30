-- Run after notes-access.sql on the dedicated Cadence Supabase project.
-- Use the same two Auth identities. Keep substituted values private.
begin;
do $$
declare
  publisher uuid := 'PUBLISHER_UUID';
  reader uuid := 'READER_UUID';
begin
  if publisher = reader or
     (select count(*) from auth.users where id in (publisher, reader)) <> 2 then
    raise exception 'Two distinct Auth identities are required';
  end if;
  if not exists (select 1 from storage.buckets
                 where id = 'cadence-briefs' and public is false) then
    raise exception 'Create a private cadence-briefs bucket first';
  end if;

  execute format($policy$
    create policy cadence_weekly_read on storage.objects for select to authenticated
    using (bucket_id = 'cadence-briefs'
           and name ~ '^weekly/[0-9]{4}-[0-9]{2}-[0-9]{2}[.]md$'
           and (
             ((select auth.uid()) = %L::uuid
              and storage.allow_any_operation(array['object.get_authenticated',
                                                    'object.get_authenticated_info']))
             or
             ((select auth.uid()) = %L::uuid
              and storage.allow_any_operation(array['object.list', 'object.get_authenticated',
                                                    'object.get_authenticated_info']))
           ))
  $policy$, publisher, reader);

  execute format($policy$
    create policy cadence_weekly_insert on storage.objects for insert to authenticated
    with check (bucket_id = 'cadence-briefs'
                and name ~ '^weekly/[0-9]{4}-[0-9]{2}-[0-9]{2}[.]md$'
                and storage.allow_only_operation('object.upload')
                and (select auth.uid()) = %L::uuid)
  $policy$, publisher);
end $$;
commit;
