-- English Quest reminders (the-dots: English Quest — Feedback And Reminders, rules N1–N8).
-- One row per phone that asked for a daily reminder. Members only: a row belongs to english_who().
-- Applied to the Day Note project, where the other english_* tables live, until schema v1 moves them.

create table if not exists public.english_reminders (
  endpoint   text primary key check (length(endpoint) < 1000),
  who        text not null check (who in ('piyus','archita')),
  p256dh     text not null,
  auth       text not null,
  at_time    text not null default '21:00' check (at_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
  tz         text not null default 'Asia/Kolkata',
  enabled    boolean not null default true,
  last_sent  date,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
alter table public.english_reminders enable row level security;

create policy "english_reminders: own read" on public.english_reminders
  for select to authenticated using (who = (select public.english_who()));
create policy "english_reminders: own add" on public.english_reminders
  for insert to authenticated with check (who = (select public.english_who()));
create policy "english_reminders: own change" on public.english_reminders
  for update to authenticated using (who = (select public.english_who())) with check (who = (select public.english_who()));
create policy "english_reminders: own remove" on public.english_reminders
  for delete to authenticated using (who = (select public.english_who()));

-- The VAPID key pair lives in Supabase Vault. The sender (Edge Function english-remind, service role)
-- makes it on its first run and is the only reader. No key is written in any file.
create or replace function public.english_vapid() returns jsonb
language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'pub',  (select decrypted_secret from vault.decrypted_secrets where name = 'english_vapid_public'),
    'priv', (select decrypted_secret from vault.decrypted_secrets where name = 'english_vapid_private'));
$$;
create or replace function public.english_vapid_set(p_pub text, p_priv text) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from vault.secrets where name = 'english_vapid_private') then return; end if;
  perform vault.create_secret(p_pub,  'english_vapid_public',  'English Quest web push: VAPID public key');
  perform vault.create_secret(p_priv, 'english_vapid_private', 'English Quest web push: VAPID private key');
end $$;
revoke all on function public.english_vapid() from public, anon, authenticated;
revoke all on function public.english_vapid_set(text, text) from public, anon, authenticated;
grant execute on function public.english_vapid() to service_role;
grant execute on function public.english_vapid_set(text, text) to service_role;

-- Every 15 minutes, the sender looks for reminders that are due (rule N3: only if not practised today).
create extension if not exists pg_net;
create extension if not exists pg_cron;
select cron.schedule('english-remind', '*/15 * * * *', $cron$
  select net.http_post(
    url     := 'https://tyusfrpcqeholwwfkvzb.supabase.co/functions/v1/english-remind',
    headers := '{"Content-Type":"application/json"}'::jsonb,
    body    := '{}'::jsonb);
$cron$);
