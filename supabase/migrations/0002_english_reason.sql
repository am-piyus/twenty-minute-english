-- English Quest, Active Practice C: the instant reason check (the-dots: English Quest — Active Practice).
-- The Edge Function english-reason calls the Claude API for one short verdict on a typed reason. The API key
-- lives in Supabase Vault under the name english_anthropic_key. It is put there by hand, once, with
-- vault.create_secret, and is written in no file. Only the service role can read it.
create or replace function public.english_anthropic() returns text
language sql stable security definer set search_path = '' as $$
  select decrypted_secret from vault.decrypted_secrets where name = 'english_anthropic_key'
$$;
revoke all on function public.english_anthropic() from public, anon, authenticated;
grant execute on function public.english_anthropic() to service_role;
