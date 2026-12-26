-- Run in Supabase SQL Editor. Each user owns one row per saved restaurant.
begin;

create table if not exists public.user_favorites (
    user_id uuid not null references auth.users(id) on delete cascade,
    restaurant_id text not null check (restaurant_id ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$'),
    name text not null check (char_length(name) between 1 and 200),
    location text not null check (char_length(location) <= 200),
    created_at timestamptz not null default now(),
    primary key (user_id, restaurant_id)
);

alter table public.user_favorites enable row level security;
revoke all on table public.user_favorites from public, anon, authenticated;
grant usage on schema public to authenticated;
grant select, delete on table public.user_favorites to authenticated;
grant insert (user_id, restaurant_id, name, location) on public.user_favorites to authenticated;

drop policy if exists user_favorites_own on public.user_favorites;
create policy user_favorites_own on public.user_favorites
    for all to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

notify pgrst, 'reload schema';
commit;
