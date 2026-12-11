-- User profiles and saved recommendation preferences for Supabase Auth users.
begin;

create table if not exists public.user_profiles (
    user_id uuid primary key references auth.users(id) on delete cascade,
    display_name text not null default ''
        check (char_length(display_name) <= 40 and display_name = btrim(display_name)),
    preferences jsonb not null default
        '{"locations":[],"categories":[],"price_levels":[],"occasions":[],"paces":[]}'::jsonb
        check (jsonb_typeof(preferences) = 'object'),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

alter table public.user_profiles enable row level security;
revoke all on table public.user_profiles from public, anon, authenticated;
grant usage on schema public to authenticated;
grant select, insert, update on public.user_profiles to authenticated;

drop policy if exists user_profiles_select_own on public.user_profiles;
create policy user_profiles_select_own
    on public.user_profiles for select to authenticated
    using ((select auth.uid()) = user_id);

drop policy if exists user_profiles_insert_own on public.user_profiles;
create policy user_profiles_insert_own
    on public.user_profiles for insert to authenticated
    with check ((select auth.uid()) = user_id);

drop policy if exists user_profiles_update_own on public.user_profiles;
create policy user_profiles_update_own
    on public.user_profiles for update to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

create or replace function public.update_user_profiles_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
    new.updated_at = now();
    return new;
end;
$$;

drop trigger if exists user_profiles_updated_at on public.user_profiles;
create trigger user_profiles_updated_at
    before update on public.user_profiles
    for each row execute function public.update_user_profiles_updated_at();

notify pgrst, 'reload schema';

commit;
