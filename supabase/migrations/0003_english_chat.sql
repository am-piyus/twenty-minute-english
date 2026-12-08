-- English Quest, the tutor chat (the-dots: English Quest — The Tutor Chat).
-- A learner's question is one row; its answer is another row that points back to it (reply_to).
-- Two answerers: the laptop (Claude Code CLI on Piyus's subscription, while the laptop is on and the weekly
-- limit has room) and the Edge Function english-chat (Claude API credits) otherwise, or when the laptop is slow.
-- Moves to the English project with schema v1.

create table if not exists public.english_chat (
  id          bigint generated always as identity primary key,
  who         text not null check (who in ('piyus','archita')),
  thread      uuid not null,
  role        text not null check (role in ('user','assistant')),
  text        text not null check (length(text) between 1 and 6000),
  context     jsonb,                       -- the question, when asked from "I don't understand"
  prompt      jsonb,                       -- {system, input}: built once by english-chat, used by either answerer
  status      text not null default 'done' check (status in ('queued','answering','done','failed')),
  claimed_by  text check (claimed_by in ('laptop','api')),
  claimed_at  timestamptz,
  reply_to    bigint references public.english_chat(id),
  by          text check (by in ('laptop','api')),
  model       text,
  tokens_in   int,
  tokens_out  int,
  ms          int,
  created_at  timestamptz not null default now()
);
create index if not exists english_chat_thread on public.english_chat (who, thread, id);
create index if not exists english_chat_queued on public.english_chat (id) where status = 'queued';
create unique index if not exists english_chat_one_reply on public.english_chat (reply_to) where reply_to is not null;
alter table public.english_chat enable row level security;

-- A learner reads only their own messages. Every write goes through english-chat or the laptop's functions.
create policy "english_chat: own read" on public.english_chat
  for select to authenticated using (who = (select public.english_who()));

-- One row: the laptop's heartbeat. accepting = false when the weekly limit is high or the worker is told to rest.
create table if not exists public.english_chat_worker (
  id         int primary key default 1 check (id = 1),
  last_beat  timestamptz,
  accepting  boolean not null default false,
  note       text
);
insert into public.english_chat_worker (id) values (1) on conflict do nothing;
alter table public.english_chat_worker enable row level security;   -- no policies: functions only

-- The laptop runs signed in as Piyus. Each function below checks that, so no other member can answer or beat.
create or replace function public.english_chat_beat(p_accepting boolean, p_note text default null) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  update public.english_chat_worker set last_beat = now(), accepting = p_accepting, note = p_note where id = 1;
end $$;

-- Take the oldest question still waiting. Skips one the API has already taken.
create or replace function public.english_chat_claim() returns table (id bigint, who text, prompt jsonb)
language plpgsql security definer set search_path = '' as $$
#variable_conflict use_column
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  return query
  update public.english_chat c set status = 'answering', claimed_by = 'laptop', claimed_at = now()
   where c.id = (select q.id from public.english_chat q
                  where q.status = 'queued' and q.role = 'user' and q.prompt is not null
                    and q.created_at > now() - interval '2 minutes'
                  order by q.id limit 1 for update skip locked)
  returning c.id, c.who, c.prompt;
end $$;

-- The laptop's answer. Kept only if the laptop still holds the question (the API may have taken it over).
create or replace function public.english_chat_reply(p_id bigint, p_text text, p_model text,
  p_in int, p_out int, p_ms int) returns boolean
language plpgsql security definer set search_path = '' as $$
declare q public.english_chat;
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  select * into q from public.english_chat where english_chat.id = p_id for update;
  if q.id is null or q.status <> 'answering' or q.claimed_by <> 'laptop' then return false; end if;
  insert into public.english_chat (who, thread, role, text, status, reply_to, by, model, tokens_in, tokens_out, ms)
    values (q.who, q.thread, 'assistant', left(p_text, 6000), 'done', q.id, 'laptop', p_model, p_in, p_out, p_ms);
  update public.english_chat set status = 'done' where english_chat.id = p_id;
  return true;
end $$;

-- The laptop gives a question back (the CLI failed); the page's fallback then sends it to the API.
create or replace function public.english_chat_release(p_id bigint) returns void
language plpgsql security definer set search_path = '' as $$
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  update public.english_chat set status = 'queued', claimed_by = null, claimed_at = null
   where english_chat.id = p_id and status = 'answering' and claimed_by = 'laptop';
end $$;

revoke all on function public.english_chat_beat(boolean, text) from public, anon;
revoke all on function public.english_chat_claim() from public, anon;
revoke all on function public.english_chat_reply(bigint, text, text, int, int, int) from public, anon;
revoke all on function public.english_chat_release(bigint) from public, anon;
grant execute on function public.english_chat_beat(boolean, text) to authenticated;
grant execute on function public.english_chat_claim() to authenticated;
grant execute on function public.english_chat_reply(bigint, text, text, int, int, int) to authenticated;
grant execute on function public.english_chat_release(bigint) to authenticated;
