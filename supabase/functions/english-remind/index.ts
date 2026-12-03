// English Quest reminders (the-dots: English Quest — Feedback And Reminders).
// GET            → the VAPID public key, for the page to subscribe with.
// POST {test}    → a learner just turned reminders on: one confirmation to that phone only.
// POST {}        → the 15-minute run (pg_cron): one reminder to each phone whose time has come,
//                  only if that learner has not practised today (N3), at most once a day.
// Every run is idempotent (last_sent), so a stray call can never send twice.
import webpush from "npm:web-push@3.6.7";
import { createClient } from "npm:@supabase/supabase-js@2";

const sb = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!);
const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, apikey, content-type, x-client-info",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};
const json = (o: unknown, status = 200) =>
  new Response(JSON.stringify(o), { status, headers: { ...CORS, "Content-Type": "application/json" } });

type Row = { endpoint: string; who: string; p256dh: string; auth: string; at_time: string; tz: string; last_sent: string | null };

// The key pair is made once, here, and kept in Supabase Vault: it is never written in a file.
async function keys(): Promise<{ pub: string; priv: string }> {
  const { data } = await sb.rpc("english_vapid");
  if (data?.pub && data?.priv) return data;
  const k = webpush.generateVAPIDKeys();
  await sb.rpc("english_vapid_set", { p_pub: k.publicKey, p_priv: k.privateKey });
  const again = await sb.rpc("english_vapid");
  return again.data;
}

function localNow(tz: string) {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(new Date()).map((x) => [x.type, x.value]),
  );
  return { date: `${p.year}-${p.month}-${p.day}`, mins: Number(p.hour) * 60 + Number(p.minute) };
}
const at12 = (t: string) => { const [h, m] = t.split(":").map(Number); return `${((h + 11) % 12) + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`; };

// Wording (rules § Reminders): the object, then what is waiting, from the learner's own last session.
// Never effort, time, guilt, a streak or the other person.
async function message(who: string) {
  const { data } = await sb.from("english_sessions").select("day,result").eq("who", who)
    .order("date", { ascending: false }).order("created_at", { ascending: false }).limit(1);
  const last = data?.[0], x = last?.result ?? {};
  const n = ["wrong", "reviewWrong", "relearnWrong", "checkWrong"].reduce((a, k) => a + ((x[k] ?? []).length), 0);
  return {
    title: "Today's English is ready",
    body: n ? `${n} ${n === 1 ? "mistake" : "mistakes"} from Day ${last.day} ${n === 1 ? "is" : "are"} waiting to be retried.` : "Today's rule is waiting for you.",
    tag: "eq-daily", url: "./",
  };
}
const push = (r: Row, payload: unknown) =>
  webpush.sendNotification({ endpoint: r.endpoint, keys: { p256dh: r.p256dh, auth: r.auth } }, JSON.stringify(payload), { TTL: 3 * 3600 });

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });
  const k = await keys();
  webpush.setVapidDetails("mailto:english-quest@users.noreply.github.com", k.pub, k.priv);
  if (req.method === "GET") return json({ publicKey: k.pub });

  const body = await req.json().catch(() => ({}));
  if (body.test) {
    const { data: r } = await sb.from("english_reminders").select("*").eq("endpoint", body.test).maybeSingle();
    if (!r) return json({ ok: false, error: "unknown phone" }, 404);
    try {
      await push(r, { title: "Reminders are on", body: `Next one at ${at12(r.at_time)}, only on days you have not practised.`, tag: "eq-test", url: "./" });
      return json({ ok: true });
    } catch (e) {
      return json({ ok: false, status: e.statusCode, error: String(e.body ?? e.message).slice(0, 300) }, 502);
    }
  }

  const { data: rows } = await sb.from("english_reminders").select("*").eq("enabled", true);
  const out: unknown[] = [];
  for (const r of (rows ?? []) as Row[]) {
    const now = localNow(r.tz), [h, m] = r.at_time.split(":").map(Number), due = h * 60 + m;
    if (now.mins < due || now.mins >= due + 30 || r.last_sent === now.date) continue;
    const { count } = await sb.from("english_sessions").select("who", { count: "exact", head: true }).eq("who", r.who).eq("date", now.date);
    if (count) { out.push([r.who, "practised"]); continue; }
    try {
      await push(r, await message(r.who));
      await sb.from("english_reminders").update({ last_sent: now.date }).eq("endpoint", r.endpoint);
      out.push([r.who, "sent"]);
    } catch (e) {
      if (e.statusCode === 404 || e.statusCode === 410) await sb.from("english_reminders").delete().eq("endpoint", r.endpoint);
      out.push([r.who, "error", e.statusCode ?? String(e.message)]);
    }
  }
  return json({ ok: true, out });
});
