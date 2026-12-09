-- English Quest, tutor chat v5 (the-dots: English Quest — Tutor Chat Design § Night 8).
-- A practice set of up to 10 questions is written by the tutor as one block, so one reply can run past 6,000
-- characters. The limit becomes 12,000, for the API's insert and the laptop's reply alike.
-- meta on a learner's message gains: set (every answer of a finished set), quote (a tagged line of an earlier
-- reply), size (questions asked for). meta on a tutor's message gains: set_feedback (easy, right, hard).
alter table public.english_chat drop constraint if exists english_chat_text_check;
alter table public.english_chat add constraint english_chat_text_check check (length(text) between 1 and 12000);

create or replace function public.english_chat_reply(p_id bigint, p_text text, p_model text,
  p_in int, p_out int, p_ms int) returns boolean
language plpgsql security definer set search_path = '' as $$
declare q public.english_chat;
begin
  if (select public.english_who()) is distinct from 'piyus' then raise exception 'laptop only'; end if;
  select * into q from public.english_chat where english_chat.id = p_id for update;
  if q.id is null or q.status <> 'answering' or q.claimed_by <> 'laptop' then return false; end if;
  insert into public.english_chat (who, thread, role, text, status, reply_to, by, model, tokens_in, tokens_out, ms)
    values (q.who, q.thread, 'assistant', left(p_text, 12000), 'done', q.id, 'laptop', p_model, p_in, p_out, p_ms);
  update public.english_chat set status = 'done' where english_chat.id = p_id;
  return true;
end $$;
