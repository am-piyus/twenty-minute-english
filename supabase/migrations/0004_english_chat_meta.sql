-- English Quest, tutor chat v2 (the-dots: English Quest — Tutor Chat Design § What is saved).
-- meta on a learner's message: client_sent_at, input (typed, choose, rate, intake, quick), think_ms, compose_ms, from.
-- meta on a tutor's message: block_result, the learner's taps inside its learning block, with times.
alter table public.english_chat add column if not exists meta jsonb;
