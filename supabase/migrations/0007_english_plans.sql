-- English Quest, the next session written by the laptop each night (the-dots: English Quest — The Daily Engine).
-- One row per learner and date: the whole session as JSON in the page's own item shapes (rule, checks,
-- relearn, misses, practice, why, write, speak). The page reads the newest plan dated today or earlier;
-- with none (signed out, Archita, the laptop never ran) it keeps its built-in days.
-- Interim: schema v1 splits this into plans + plan_items over a question bank, in its own project.

create table if not exists public.english_plans (
  id          bigint generated always as identity primary key,
  who         text not null check (who in ('piyus','archita')),
  for_date    date not null,
  day         int not null check (day between 1 and 10000),
  focus       text,                          -- the weak area the plan teaches, in words
  plan        jsonb not null check (pg_column_size(plan) < 200000),
  model       text,
  tokens_in   int,
  tokens_out  int,
  created_at  timestamptz not null default now(),
  unique (who, for_date)
);
alter table public.english_plans enable row level security;

-- A learner reads only their own plans.
create policy "english_plans: own read" on public.english_plans
  for select to authenticated using (who = (select public.english_who()));

-- Written only by the laptop, signed in as Piyus (the chat worker's rule). A second run on the same date replaces it.
create or replace function public.english_plan_put(p_who text, p_for_date date, p_day int, p_focus text, p_plan jsonb,
                                                   p_model text, p_in int, p_out int) returns bigint
language plpgsql security definer set search_path = '' as $$
declare v bigint;
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  insert into public.english_plans (who, for_date, day, focus, plan, model, tokens_in, tokens_out)
  values (p_who, p_for_date, p_day, p_focus, p_plan, p_model, p_in, p_out)
  on conflict (who, for_date) do update
    set day = excluded.day, focus = excluded.focus, plan = excluded.plan, model = excluded.model,
        tokens_in = excluded.tokens_in, tokens_out = excluded.tokens_out, created_at = now()
  returning id into v;
  return v;
end $$;
revoke all on function public.english_plan_put(text, date, int, text, jsonb, text, int, int) from public, anon;
grant execute on function public.english_plan_put(text, date, int, text, jsonb, text, int, int) to authenticated;
