-- English Quest, tutor chat: which teaching style works for which learner (the-dots: English Quest — The Tutor Chat § v3).
-- Per style: replies, block answers right, and the learner's "Helped" / "Not really" votes, over the last 60 days.
create or replace function public.english_chat_mode_stats(p_who text)
returns table (mode text, n int, ok int, helped int, unhelped int)
language sql stable security definer set search_path = '' as $$
  select u.meta->>'mode', count(*)::int,
         count(*) filter (where (a.meta->'block_result'->>'ok')::boolean)::int,
         count(*) filter (where a.meta->>'feedback' = 'helped')::int,
         count(*) filter (where a.meta->>'feedback' = 'not')::int
    from public.english_chat u join public.english_chat a on a.reply_to = u.id
   where u.who = p_who and u.role = 'user' and u.meta ? 'mode' and u.created_at > now() - interval '60 days'
   group by 1
$$;
revoke all on function public.english_chat_mode_stats(text) from public, anon, authenticated;
grant execute on function public.english_chat_mode_stats(text) to service_role;
