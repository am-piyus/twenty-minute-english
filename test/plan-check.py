#!/usr/bin/env python3
"""
Headless check of the nightly plan in index.html, with the network stubbed.

    python test/plan-check.py                      run every case (needs Playwright and Chrome)
    python test/plan-check.py --transcript out.txt write what a signed-out learner sees all day, and stop
    python test/plan-check.py --root DIR           serve another copy of the page (to compare transcripts)

The page is served from this repo by a local http.server. The Supabase script and the fonts are
answered with empty files and a fake client takes their place; english_plans answers with
test/plan-sample.json (the contract), everything else with nothing. Nothing leaves the machine.
Screenshots go to the temp folder, not the repo.

Cases:  a  signed in as piyus with the sample plan: Today, then the whole session, then the saved row
        b  signed out: the built-in day            c  Archita, who has no plan: the built-in day
        d  a session already started on built-in content is not switched when a plan arrives
        e  screens at 360x780, light and dark      f..k  cache, waiting, sign-out, offline, newer plans, bad plans
        n  the tutor's notes card and the set-review chips   r  Today's rule as the first way in to Ask (with a plan only)
        v  a voice turn in Ask: mic, recording, upload, post, bubble, reload; never Not answered or Resend (v2..v5: the phone's
           copy, too short, mic refused, no recorder, a failed upload or post and Try again, 60 s, leaving mid-recording)
        sp the Speak step still records and uploads
    --only takes case letters (a,d3,v5); the Ask screenshots are chat-*.png beside the others.
"""
import argparse, copy, datetime, functools, http.server, json, re, sys, tempfile, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
TODAY = datetime.date.today().isoformat()
YESTERDAY = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
SB_REF = "tyusfrpcqeholwwfkvzb"
SAMPLE = json.loads((HERE / "plan-sample.json").read_text(encoding="utf-8"))
SHOTS = Path(tempfile.gettempdir()) / "eq-plan-shots"
BAD = re.compile(r"\bundefined\b|\bnull\b|\bNaN\b|\[object Object\]")
DAY11_TITLE = "Swap it for he, she, it or they"
PLAN_TITLE = SAMPLE["lesson"]["title"]

PARTS_ON = {k: True for k in ("relearn", "fix", "wheel", "read", "speak", "rule", "practice")}
TYPES_ON = {k: True for k in ("mcq", "fill", "error", "order", "why", "write")}
FULL_MIX = {"parts": PARTS_ON, "types": TYPES_ON, "at": "2026-12-11T00:00:00.000Z"}
BASE_SEED = {"eq-ob": "1", "tme-install-later": TODAY, "eq-mix": {"piyus": FULL_MIX, "archita": FULL_MIX}}
DRILL = [{"t": "mcq", "kind": "From your speech", "q": "I ___ to learn.", "o": ["want", "wants", "is want", "wanting"], "a": 0, "why": "I want."},
         {"t": "mcq", "kind": "From your speech", "q": "She ___ every day.", "o": ["practise", "practises", "practising", "is practise"], "a": 1, "why": "She practises."}]

# ---------------------------------------------------------------- the fake Supabase
FAKE_JS = r"""
(() => {
  const cfg = window.__cfg, sleep = ms => new Promise(r => setTimeout(r, ms));
  try { delete window.PushManager; } catch (e) {}
  try { if (!sessionStorage.getItem("__seeded")) { sessionStorage.setItem("__seeded", "1");
      for (const [k, v] of Object.entries(cfg.seed || {})) localStorage.setItem(k, typeof v === "string" ? v : JSON.stringify(v)); } } catch (e) {}
  if (cfg.watchCards) { window.__seen = []; new MutationObserver(() => { const c = document.querySelector("#app .card"), s = c ? c.innerText : null;
      if (s && window.__seen[window.__seen.length - 1] !== s) window.__seen.push(s); }).observe(document, { childList: true, subtree: true, characterData: true }); }
  if (cfg.hideClocks) document.addEventListener("DOMContentLoaded", () => { const s = document.createElement("style"); s.textContent = ".qclock{display:none!important}"; document.head.append(s); });
  const fake = window.__fake = { who: cfg.who, inserts: [], planCalls: [], chatPosts: [], chatSelects: 0, mic: [], tracksStopped: 0, recorders: 0 };
  const chatRows = () => { try { return JSON.parse(localStorage.getItem("__chatrows") || "[]"); } catch (e) { return []; } };
  function from(table) {
    const st = { op: "select", single: false, filters: [] };
    const b = {
      select() { return b; }, order(c, o) { st.order = [c, !(o && o.ascending === false)]; return b; }, limit() { return b; },
      eq(c, v) { st.filters.push(["eq", c, v]); return b; }, lte(c, v) { st.filters.push(["lte", c, v]); return b; }, gt(c, v) { st.filters.push(["gt", c, v]); return b; },
      maybeSingle() { st.single = true; return b; }, single() { st.single = true; return b; },
      insert(row) { st.op = "insert"; st.row = row; return b; }, upsert(row) { st.op = "upsert"; st.row = row; return b; }, update(row) { st.op = "update"; st.row = row; return b; },
      then(ok, bad) { return run().then(ok, bad); } };
    async function run() {
      if (st.op !== "select") { fake.inserts.push({ table, op: st.op, row: st.row }); return { data: null, error: null }; }
      let rows = [];
      if (table === "english_plans") {
        const who = (st.filters.find(f => f[0] === "eq" && f[1] === "who") || [])[2];
        fake.planCalls.push({ who, filters: st.filters, at: Date.now() });
        if (cfg.planDelay) await sleep(cfg.planDelay);
        if (cfg.planError) return { data: null, error: { message: "Failed to fetch" } };
        let plans = cfg.plans; try { plans = JSON.parse(localStorage.getItem("__plans") || "null") || plans; } catch (e) {}
        const r = plans && plans[who]; rows = r ? [r] : [];
      } else if (table === "english_chat") {
        fake.chatSelects++; if (cfg.chatDelay) await sleep(cfg.chatDelay);
        rows = chatRows().filter(x => st.filters.every(f => f[0] !== "eq" || String(x[f[1]]) === String(f[2])));
        if (st.order) rows = rows.sort((x, y) => (x[st.order[0]] - y[st.order[0]]) * (st.order[1] ? 1 : -1));
      } else if (table === "english_speech" && cfg.drills) rows = [{ who: "piyus", date: "2026-12-10", drill: cfg.drills }];
      return { data: st.single ? (rows[0] || null) : rows, error: null };
    }
    return b;
  }
  const client = {
    from,
    rpc: async name => name === "english_who" ? (cfg.whoError ? { data: null, error: { message: "Failed to fetch" } } : { data: fake.who, error: null }) : { data: null, error: null },
    auth: {
      getSession: async () => ({ data: { session: fake.who ? { user: { id: "u-" + fake.who, email: fake.who + "@example.test" }, access_token: "fake" } : null }, error: null }),
      onAuthStateChange: cb => { fake.authCb = cb; return { data: { subscription: { unsubscribe() {} } } }; },
      signInWithOAuth: async () => ({}),
      signOut: async () => { fake.who = null; try { localStorage.removeItem(cfg.tokenKey); } catch (e) {} if (fake.authCb) fake.authCb("SIGNED_OUT", null); return { error: null }; } } };
  window.supabase = { createClient: () => client };
  /* The tutor's Edge Function, answered here: warm; ask (a canned reply by pattern); voice (it checks the path the way the real one does) */
  const realFetch = window.fetch.bind(window), saveRows = r => localStorage.setItem("__chatrows", JSON.stringify(r));
  window.fetch = async (url, opts) => {
    const u = String((url && url.url) || url);
    if (!u.includes("/functions/v1/english-chat")) return realFetch(url, opts);
    const b = JSON.parse(opts.body), out = (status, o) => new Response(JSON.stringify(o), { status, headers: { "Content-Type": "application/json" } });
    fake.chatPosts.push(b); try { const l = JSON.parse(localStorage.getItem("__chatposts") || "[]"); l.push(b); localStorage.setItem("__chatposts", JSON.stringify(l)); } catch (e) {}
    const r = chatRows(), id = r.reduce((m, x) => Math.max(m, x.id), 100) + 1, now = new Date().toISOString();
    if (b.op === "ask") {
      let t = "Okay."; for (const [re, txt] of (cfg.replies || [])) if (new RegExp(re, "i").test(b.text)) { t = txt; break; }
      r.push({ id, thread: b.thread, role: "user", text: b.text, created_at: now, context: b.context || null, meta: {} });
      r.push({ id: id + 1, thread: b.thread, role: "assistant", text: t, created_at: now, reply_to: id, meta: {} }); saveRows(r);
      return out(200, { id, reply: t, reply_id: id + 1, at: now, by: "api" });
    }
    if (b.op === "voice") {
      fake.voiceCalls = (fake.voiceCalls || 0) + 1;
      if (cfg.voiceFail && fake.voiceCalls <= cfg.voiceFail) return out(500, { error: "save failed" });
      const path = String(b.path || ""), thread = String(b.thread || "");
      if (!/^[0-9a-f-]{36}$/i.test(thread) || !path.startsWith(fake.who + "/") || !/^\w+\/\d{4}-\d{2}-\d{2}\/\d{4}-chat-speaking\.\w+$/.test(path)) return out(400, { error: "bad request" });
      const secs = Math.max(1, Math.min(600, Math.round(Number(b.secs) || 0)));
      const text = "🎤 Spoke " + Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0") + " · marked tonight";
      r.push({ id, thread, role: "user", text, created_at: now, context: null, meta: { voice: { path, secs } }, status: "done" }); saveRows(r);
      return out(200, { id, at: now, text });
    }
    return out(200, { ok: true });   // warm, block, feedback, fallback
  };
  /* A phone that can record: stand-ins for the microphone and the recorder (one small Blob when it stops) */
  if (cfg.noRecorder) { try { delete window.MediaRecorder; } catch (e) {} }
  else if (cfg.voice) {
    const md = navigator.mediaDevices || (Object.defineProperty(navigator, "mediaDevices", { value: {}, configurable: true }), navigator.mediaDevices), type = cfg.mime || "audio/webm";
    md.getUserMedia = async c => { fake.mic.push(c); if (cfg.micDelay) await sleep(cfg.micDelay); if (cfg.micDenied) throw new DOMException("Permission denied", "NotAllowedError"); return { getTracks: () => [{ stop() { fake.tracksStopped++; } }] }; };
    window.MediaRecorder = class {
      static isTypeSupported(t) { return t === type; }
      constructor(s, o) { this.mimeType = (o && o.mimeType) || type; this.state = "inactive"; fake.recorders++; }
      start() { this.state = "recording"; } pause() { this.state = "paused"; } resume() { this.state = "recording"; }
      stop() { if (this.state === "inactive") return; this.state = "inactive"; if (this.ondataavailable) this.ondataavailable({ data: new Blob([new Uint8Array(64)], { type: this.mimeType }) }); setTimeout(() => this.onstop && this.onstop({}), 0); } };
  }
})();
"""

# ---------------------------------------------------------------- plumbing
class Quiet(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".webmanifest": "application/manifest+json"}
    def log_message(self, *a): pass

def serve(root):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]

class Open:
    """One page in its own context: fake Supabase, stubbed network, console watched."""
    def __init__(self, browser, base, cfg, scheme="light", size=(360, 780), scale=1):
        self.ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, device_scale_factor=scale, color_scheme=scheme,
                                       reduced_motion="reduce", service_workers="block")
        self.errors, self.warnings, self.uploads, self.stray, self.audio = [], [], [], [], []
        cfg = dict(cfg); seed = dict(BASE_SEED); seed.update(cfg.get("seed", {}))
        if cfg.get("who") or cfg.get("signedInKey"): seed["sb-%s-auth-token" % SB_REF] = "{}"
        cfg["seed"] = seed; cfg["tokenKey"] = "sb-%s-auth-token" % SB_REF
        self.ctx.add_init_script("window.__cfg = %s;\n%s" % (json.dumps(cfg), FAKE_JS))
        def route(r):
            u = r.request.url
            if u.startswith(base): return r.continue_()
            if "cdn.jsdelivr.net" in u: return r.fulfill(status=200, content_type="application/javascript", body="")
            if "fonts.googleapis.com" in u or "fonts.gstatic.com" in u: return r.fulfill(status=200, content_type="text/css", body="")
            if "-speaking." in u:                                   # a recording: the Speak step's, or a voice turn's
                self.audio.append((u.split("/storage/v1/object/english/", 1)[-1], r.request.headers.get("content-type")))
                if "-chat-speaking." in u and len(self.audio) <= cfg.get("uploadFail", 0): return r.abort("failed")
            elif "/storage/v1/object/" in u: self.uploads.append((u, r.request.post_data))
            else: self.stray.append(u)
            return r.fulfill(status=200, content_type="application/json", body="{}")
        self.ctx.route("**/*", route)
        self.page = self.ctx.new_page(); self.base = base
        self.page.on("console", lambda m: self.errors.append("console.error: " + m.text) if m.type == "error" else self.warnings.append(m.text) if m.type == "warning" else None)
        self.page.on("pageerror", lambda e: self.errors.append("pageerror: %s" % e))
    def go(self): self.page.goto(self.base + "/index.html", wait_until="domcontentloaded"); return self.page
    def close(self): self.ctx.close()
    def fake(self, expr): return self.page.evaluate("window.__fake." + expr)
    def ls(self, key):
        v = self.page.evaluate("k => localStorage.getItem(k)", key)
        return json.loads(v) if v else None

def app_text(page):
    return page.evaluate("() => [document.getElementById('app').innerText, document.getElementById('dock').innerText].join('\\n--dock--\\n')")

def body_text(page): return page.evaluate("() => document.body.innerText")

def plan_row(who="piyus", id=9001, for_date=None, edit=None):
    p = copy.deepcopy(SAMPLE); p["id"] = id; p["who"] = who; p["for_date"] = for_date or TODAY
    if edit: edit(p)
    return {"id": id, "who": who, "for_date": p["for_date"], "day": p["day"], "plan": p}

def day13(p):
    p["day"] = 13; p["concept"] = "day thirteen: a different rule"
    p["lesson"] = dict(p["lesson"], day=13, title="Thirteen: a different rule"); p["history"] = [SAMPLE["lesson"]]
    p["rule"] = dict(p["rule"], title="Thirteen: a different rule"); p["relearn"] = dict(p["relearn"], day=12)

def started(who="piyus", plan=None, topic="Engineering"):
    s = {"tab": "today", "view": None, "inflow": False, "flow": ["plan", "relearn", "again", "fix", "wheel", "read", "speak", "rule", "check", "practice", "done"],
         "mix": FULL_MIX, "step": 1, "maxStep": 1, "who": who, "topic": topic, "qi": 0, "ri": 0, "li": 0, "ci": 0, "ans": {}, "rev": {}, "rl": {}, "ck": {},
         "sent": False, "saved": False, "stamp": TODAY, "snaps": 0, "lastSnap": None}
    if plan is not None: s["plan"] = plan
    return s

def bank_of(plan):
    """What each screen shows -> the item behind it, so a right answer can be given from the plan itself."""
    b = {}
    def add(it):
        if it["t"] in ("mcq", "why", "fill"): b[("q", it["q"])] = it
        elif it["t"] == "error": b[("e", " ".join(it["parts"]))] = it
        elif it["t"] == "order": b[("o", " ".join(sorted(it["words"])))] = it
    for k in ("check", "practice", "why"):
        for it in plan[k]: add(it)
    for it in plan["relearn"]["items"] + plan["fix"]["items"]: add(it)
    return b

# ---------------------------------------------------------------- one whole session, Today to Done
class Walk:
    def __init__(self, page, bank=None, hooks=None):
        self.page, self.bank, self.hooks = page, bank, hooks or {}
        self.log, self.problems, self.counts, self.kinds, self.feedback = [], [], {}, {}, []
    def note(self, label):
        t = app_text(self.page); self.log.append((label, t))
        m = BAD.search(body_text(self.page))
        if m: self.problems.append("%s: the screen shows %r" % (label, m.group(0)))
        if label in self.hooks: self.hooks[label](self.page)
        return t
    def dock(self, name): self.page.locator("#dock").get_by_role("button", name=name, exact=True).click()
    def click(self, name): self.page.get_by_role("button", name=name, exact=True).first.click()

    def run(self, topic, who=None):
        p = self.page
        self.note("today")
        self.click("Start today's session")
        if who and p.locator("#app h2", has_text="Who are you?").count(): p.get_by_role("button", name=who, exact=True).click()
        while True:
            c = p.evaluate("cur()")
            if c == "plan": self.note("plan"); self.dock("Start")
            elif c == "relearn": self.note("relearn"); p.locator("#dock .btn").click()
            elif c in ("again", "fix", "check", "practice"): self.questions(c)
            elif c == "wheel": self.note("wheel"); p.evaluate("t => { S.topic = t; persist(); }", topic); self.click("Skip →")
            elif c == "read": self.note("read"); self.dock("Next")
            elif c == "speak":
                self.note("speak"); self.click("Skip →"); p.locator(".modal").wait_for(); self.note("speak-nudge")
                p.get_by_role("button", name="Skip this time", exact=True).click()
            elif c == "rule": self.note("rule"); p.locator("#dock .btn").click()
            elif c == "done":
                p.wait_for_function("document.body.innerText.includes('Saved ✓')"); self.note("done"); return self
            else: raise RuntimeError("no way through the step %r" % c)

    def questions(self, step):
        p = self.page; self.counts[step] = 0; self.kinds[step] = []
        while p.evaluate("cur()") == step:
            qn = p.locator("#app .qn").first.inner_text(); k, n = map(int, re.search(r"(\d+) of (\d+)", qn).groups())
            self.kinds[step].append(p.locator("#app .kind > span").first.inner_text())
            self.note("%s %d/%d" % (step, k, n)); self.answer(step, k, n)
            self.counts[step] = n
            self.note("%s %d/%d answered" % (step, k, n))
            self.dock("Finish" if k == n else "Next")

    def answer(self, step, k, n):
        p, app = self.page, self.page.locator("#app"); it = None
        if app.locator(".tray").count():                                   # word order
            pool = [c.inner_text().strip() for c in app.locator(".parts .chip").all()]
            it = self.bank.get(("o", " ".join(sorted(pool)))) if self.bank else None
            for w in (it["words"] if it else pool):
                app.locator(".parts .chip").filter(has_text=re.compile("^%s$" % re.escape(w))).first.click()
            app.get_by_role("button", name="Check", exact=True).click()
        elif app.locator("input[type=text]").count():                      # fill the gap
            it = self.bank.get(("q", app.locator("p.q").first.inner_text())) if self.bank else None
            app.locator("input[type=text]").fill(it["acc"][0] if it else "x"); app.get_by_role("button", name="Check", exact=True).click()
        elif app.locator("textarea[id^=w]").count():                       # write
            it = {"t": "write"}
            app.locator("textarea[id^=w]").fill("I believe practice beats talent. Curiosity drives me every day."); app.get_by_role("button", name="Done", exact=True).click()
        elif app.locator(".opts .opt").count():                            # choose, or choose and say why
            it = self.bank.get(("q", app.locator("p.q").first.inner_text())) if self.bank else None
            opts = app.locator(".opts .opt")
            (opts.filter(has_text=re.compile("^%s$" % re.escape(it["o"][it["a"]]))).first if it else opts.first).click()
            p.wait_for_function("document.querySelector('#app .fb') || [...document.querySelectorAll('#app p.heading')].some(e => e.textContent === 'Why?')")
            if not app.locator(".fb").count():
                self.note("%s %d/%d why" % (step, k, n))
                if it: app.get_by_role("button", name=it["rs"][0], exact=True).click()
                else: app.locator(".opts").nth(1).locator(".opt").first.click()
        elif app.locator(".parts .chip").count():                          # spot the error
            it = self.bank.get(("e", " ".join(c.inner_text().strip() for c in app.locator(".parts .chip").all()))) if self.bank else None
            (app.locator(".parts .chip").filter(has_text=re.compile("^%s$" % re.escape(it["parts"][it["a"]]))).first if it else app.locator(".parts .chip").first).click()
        else: raise RuntimeError("no question on the screen in step %s" % step)
        app.locator(".fb").wait_for()
        head = app.locator(".fb b").first.inner_text()
        if self.bank:
            if it is None: self.problems.append("%s %d/%d: not a question of the plan: %r" % (step, k, n, app.locator("p.q").first.inner_text() if app.locator("p.q").count() else "?"))
            elif it["t"] == "write":
                if head != "Example" or SAMPLE["write"]["model"] not in app.locator(".fb").inner_text(): self.problems.append("%s %d/%d: the writing task did not show the plan's example (%r)" % (step, k, n, head))
            elif head != "Correct": self.problems.append("%s %d/%d: the plan's own answer was marked %r" % (step, k, n, head))
        self.feedback.append(head)

    def text(self, *steps):
        return "\n".join(t for l, t in self.log if not steps or l.split(" ")[0] in steps)

def shot_pair(name):
    """A screenshot in light and in dark, then back to light."""
    def take(page):
        SHOTS.mkdir(exist_ok=True)
        for scheme in ("light", "dark"):
            page.emulate_media(color_scheme=scheme, reduced_motion="reduce"); page.wait_for_timeout(120)
            page.screenshot(path=str(SHOTS / ("%s-%s.png" % (name, scheme))))
        page.emulate_media(color_scheme="light", reduced_motion="reduce")
    return take

def normal(t): return re.sub(r"Fastest \d+ s, slowest \d+ s", "Fastest N s, slowest N s", t)

# ---------------------------------------------------------------- checks
RESULTS = []
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"): _s.reconfigure(encoding="utf-8", errors="replace")
def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail)); print(("PASS  " if ok else "FAIL  ") + name + (("  | " + detail) if detail and (not ok or "-v" in sys.argv) else ""), flush=True)

def no_errors(name, o, allow=()):
    """No console errors; `allow` names ones the case caused on purpose (an upload it aborted), and says so."""
    bad = [e for e in o.errors if not any(a in e for a in allow)]
    check(name + ": no console errors" + (" (except the %s we caused on purpose)" % " / ".join(allow) if allow else ""), not bad, "; ".join(bad[:3]))

def wait_card(page, text, timeout=8000):
    page.wait_for_function("t => document.querySelector('#app .card') && document.querySelector('#app .card').innerText.includes(t)", arg=text, timeout=timeout)

def today_text(page): return page.locator("#app .card").first.inner_text()

def seen_cards(page): return page.evaluate("window.__seen || []")

# ---------------------------------------------------------------- the transcript of a signed-out day
def transcript(browser, base, out):
    parts = []
    for who, topic in (("Piyus", "Engineering"), ("Piyus", "Passion"), ("Archita", "Engineering")):
        o = Open(browser, base, {"who": None, "hideClocks": True}); page = o.go()
        page.locator("#app .card").first.wait_for()
        tabs = {}
        for t in ("History", "Rules", "You"):
            page.locator("#tabs").get_by_role("button", name=t, exact=True).click(); tabs[t] = app_text(page)
        page.locator("#tabs").get_by_role("button", name="Today", exact=True).click()
        w = Walk(page).run(topic, who=who)
        parts.append("=== %s / %s ===\n%s\n%s" % (who, topic, "\n".join("--- %s ---\n%s" % (k, v) for k, v in tabs.items()),
                                                 "\n".join("--- %s ---\n%s" % (l, normal(t)) for l, t in w.log)))
        print("walked", who, topic, "problems:", w.problems, "errors:", o.errors, flush=True)
        o.close()
    Path(out).write_text("\n".join(parts), encoding="utf-8")

# ---------------------------------------------------------------- the cases
def case_a(browser, base):
    """Signed in as piyus, the sample plan, every part on; twice: a thinking topic, then a factual one."""
    plan = plan_row()["plan"]; bank = bank_of(plan)
    for topic in ("Passion", "Engineering"):
        tag = "a/" + topic
        first = topic == "Passion"
        o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "drills": DRILL, "planDelay": 300}, scale=2 if first else 1)
        page = o.go()
        wait_card(page, PLAN_TITLE)
        t = today_text(page)
        check(tag + ": Today shows Day 12 and the plan's lesson title", "Day 12" in t and PLAN_TITLE in t and SAMPLE["lesson"]["yes"] in t and "Start today's session" in body_text(page), t)
        check(tag + ": Today does not show Day 11's title", DAY11_TITLE not in t)
        hooks = {"today": shot_pair("a-today"), "rule": shot_pair("a-rule"), "practice 1/9": shot_pair("a-practice"), "done": shot_pair("a-done")} if first else {}
        w = Walk(page, bank, hooks).run(topic)
        check(tag + ": every screen free of undefined / null / NaN / [object Object]", not [x for x in w.problems if "shows" in x], "; ".join(w.problems))
        check(tag + ": every question was the plan's, and its own answer was marked Correct", not [x for x in w.problems if "shows" not in x], "; ".join(w.problems))
        check(tag + ": step sizes: relearn 2, fix 5, checks 3, practice 9 (8 and the writing)", (w.counts.get("again"), w.counts.get("fix"), w.counts.get("check"), w.counts.get("practice")) == (2, 5, 3, 9), str(w.counts))
        rl, fx, ru, ck, pr = w.text("relearn"), w.text("fix"), w.text("rule"), w.text("check"), w.text("practice")
        rm = plan["relearn"]["mine"]
        check(tag + ": relearn shows Day 11 and what he said", "Came back from Day 11" in rl and rm["said"] in rl and rm["right"] in rl and "Day 11 · two new questions" in w.text("again"))
        check(tag + ": the fix round is the plan's five, with the plan's intro and no drill", w.counts.get("fix") == 5 and plan["fix"]["intro"] in fx and "from your last speaking" not in fx and "I ___ to learn" not in fx and "She ___ every day" not in fx)
        check(tag + ": the rule screen is the plan's", all(s in ru for s in ("Day 12 · today's rule", plan["rule"]["title"], plan["rule"]["yes"], plan["rule"]["no"], plan["rule"]["blocks"][0][1], plan["rule"]["mine"])), ru[:300])
        check(tag + ": three checks, then practice starts with the plan's why question and ends with the plan's writing task",
              "Three quick checks on today's rule" in ck and w.kinds["practice"][0] == "Choose and say why" and plan["why"][0]["q"] in pr and plan["why"][1]["q"] in pr
              and plan["write"]["q"].split("{topic}")[0] in pr and topic.lower() in pr.lower(), str(w.kinds["practice"]))
        sp = w.text("read") + w.text("speak")
        tip = plan["speak"]["tip"]
        want = [tip, plan["speak"]["stuck"] if topic != "Passion" else "If I had one free year"] + ([plan["speak"]["pts"]] if topic != "Passion" else [])
        check(tag + ": read and speak use the plan's speaking task (%s topic)" % ("thinking" if topic == "Passion" else "factual"), all(s in sp for s in want) and "Before each verb, swap the subject" not in sp, sp[:400])
        check(tag + ": Done says Day 12", "Day 12 done" in w.text("done"))
        page.wait_for_function("window.__fake.inserts.some(i => i.table === 'english_sessions')")
        ins = [i for i in o.fake("inserts") if i["table"] == "english_sessions"]
        row = ins[0]["row"] if ins else {}; res = row.get("result", {})
        check(tag + ": the saved row says day 12, the plan's concept and plan 9001", row.get("day") == 12 and row.get("concept") == plan["concept"] and res.get("plan") == 9001 and res.get("day") == 12 and res.get("concept") == plan["concept"],
              json.dumps({k: row.get(k) for k in ("day", "concept")}) + " plan=%s" % res.get("plan"))
        check(tag + ": the fix round saved is exactly the plan's 5 items", res.get("review", {}).get("of") == 5 and len(res.get("review", {}).get("ans", [])) == 5, str(res.get("review", {}).get("of")))
        up = [json.loads(b) for u, b in o.uploads if u.endswith("-result.json")]
        check(tag + ": the result file uploaded says plan 9001 too", up and up[-1].get("plan") == 9001 and up[-1].get("day") == 12, str([u for u, b in o.uploads][-2:]))
        no_errors(tag, o)
        o.close()

def case_b(browser, base):
    o = Open(browser, base, {"who": None}); page = o.go(); wait_card(page, "Day 11")
    t = today_text(page)
    check("b: signed out shows Day 11's built-in title", "Day 11 · today's rule" in t and DAY11_TITLE in t and "Start today's session" in body_text(page), t)
    check("b: signed out never asked for a plan", o.fake("planCalls.length") == 0)
    no_errors("b", o); o.close()

def case_c(browser, base):
    o = Open(browser, base, {"who": "archita", "plans": {"piyus": plan_row()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(400)
    t = today_text(page)
    check("c: Archita (no plan of her own) shows Day 11's built-in title", "Day 11 · today's rule" in t and DAY11_TITLE in t and "Start today's session" in body_text(page), t)
    check("c: the query was for archita", o.fake("planCalls[0].who") == "archita")
    no_errors("c", o); o.close()

def case_d(browser, base):
    # a session started on built-in content, no plan on it: a plan that arrives must not switch it
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "planDelay": 600, "seed": {"eq4": started()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(1200)
    t = today_text(page)
    check("d: the started session stays on Day 11 when a plan arrives", "Day 11 · today's rule" in t and DAY11_TITLE in t and "Continue: Relearn" in t, t)
    check("d: the plan was still kept for tomorrow", (o.ls("eq-plan") or {}).get("id") == 9001)
    page.get_by_role("button", name="Continue: Relearn").click(); w = Walk(page); r = w.note("relearn")
    check("d: Continue opens Day 10's relearn, not the plan's", "Came back from Day 10" in r and "Day 11" not in r.split("Came back from")[1][:12], r[:200])
    page.reload(wait_until="domcontentloaded"); page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(1200)
    page.evaluate("S.inflow = false; S.view = null; render()")
    t2 = today_text(page)
    check("d: after a reload the same day still holds the built-in session", "Day 11 · today's rule" in t2 and DAY11_TITLE in t2, t2)
    no_errors("d", o); o.close()
    # a session started on a plan keeps that plan when a newer one arrives
    newer = plan_row(id=9002, edit=day13)
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": newer}, "planDelay": 600, "seed": {"eq4": started(plan=plan_row()), "eq-plan": plan_row()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(1200)
    t = today_text(page)
    check("d2: a session started on plan 9001 keeps it when plan 9002 arrives", "Day 12 · today's rule" in t and PLAN_TITLE in t and "Thirteen" not in t and "Continue: Relearn" in t, t)
    check("d2: the newer plan is cached for tomorrow", (o.ls("eq-plan") or {}).get("id") == 9002)
    page.get_by_role("button", name="Continue: Relearn").click(); r = Walk(page).note("relearn")
    check("d2: Continue opens the plan's relearn (Day 11)", "Came back from Day 11" in r and SAMPLE["relearn"]["mine"]["said"] in r, r[:200])
    no_errors("d2", o); o.close()

def case_d3(browser, base):
    # a session started on the plan is still the plan's after a reload, though a newer plan is by then the newest
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}}); page = o.go(); wait_card(page, PLAN_TITLE)
    page.get_by_role("button", name="Start today's session").click(); page.locator("#app h2", has_text="Today, Piyus").wait_for()
    s = o.ls("eq4") or {}
    check("d3: the session saves the plan it started with", (s.get("plan") or {}).get("id") == 9001 and s["plan"]["plan"]["day"] == 12, str(s.get("plan"))[:80])
    page.evaluate("p => localStorage.setItem('__plans', p)", json.dumps({"piyus": plan_row(id=9002, edit=day13)}))
    page.reload(wait_until="domcontentloaded"); page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(1000)
    w = Walk(page); w.note("plan"); page.locator("#dock").get_by_role("button", name="Start", exact=True).click(); r = w.note("relearn")
    check("d3: after a reload the session is still Day 12's, and the newer plan waits for tomorrow", "Came back from Day 11" in r and SAMPLE["relearn"]["mine"]["said"] in r and (o.ls("eq-plan") or {}).get("id") == 9002, r[:160])
    no_errors("d3", o); o.close()
    # starting over keeps the day on the card
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "planDelay": 300, "seed": {"eq4": started()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(900)
    page.get_by_role("button", name="Start over").click(); page.locator("#app h2", has_text="Today, Piyus").wait_for()
    w = Walk(page); page.locator("#dock").get_by_role("button", name="Start", exact=True).click(); r = w.note("relearn")
    check("d4: Start over on a session begun on the built-in day stays on the built-in day", "Came back from Day 10" in r and (o.ls("eq4") or {}).get("plan") is None, r[:120])
    no_errors("d4", o); o.close()

def case_e(browser, base):
    # the screenshots come from case a (first run); here the two other screens worth seeing
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "planDelay": 1500}, scale=2); page = o.go()
    page.wait_for_function("document.querySelector('#app .card') && document.querySelector('#app .card').innerText.includes('Getting today')")
    shot_pair("e-waiting")(page)
    wait_card(page, PLAN_TITLE)
    page.locator("#tabs").get_by_role("button", name="Rules", exact=True).click(); shot_pair("e-rules")(page)
    rules = app_text(page)
    check("e: Rules lists today's plan lesson, newest first", rules.index("Day 12 · today") < rules.index("Day 11") and PLAN_TITLE in rules)
    files = sorted(p.name for p in SHOTS.glob("*.png"))
    check("e: screenshots saved (a: today, rule, practice, done; e: waiting, rules; light and dark)", len([f for f in files if f.startswith(("a-", "e-"))]) == 12, str(SHOTS) + ": " + ", ".join(files))
    no_errors("e", o); o.close()

def case_f(browser, base):
    # boot from the copy on the phone: Day 12 at once, no waiting, no flash of Day 11; a newer plan then replaces it
    newer = plan_row(id=9002, edit=day13)
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": newer}, "planDelay": 1500, "watchCards": True, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.locator("#app .card").first.wait_for(); t = today_text(page)
    check("f: a returning visit opens straight on the cached plan day (copy dated today)", "Day 12 · today's rule" in t and PLAN_TITLE in t and "Getting today" not in t and DAY11_TITLE not in t and "Start today's session" in body_text(page), t)
    wait_card(page, "Thirteen: a different rule", 6000)
    t = today_text(page)
    check("f: a newer plan that arrives before any session starts is applied and shown", "Day 13 · today's rule" in t and (o.ls("eq-plan") or {}).get("id") == 9002, t)
    seen = seen_cards(page)
    check("f: no frame of the Today card ever showed Day 11 (%d frames: Day 12, then Day 13)" % len(seen), seen and not any(DAY11_TITLE in s or "Day 11" in s for s in seen), " || ".join(s.replace("\n", " / ")[:60] for s in seen))
    check("f: the query was the one asked for", o.fake("planCalls[0].filters.map(f => f.join(':'))") == ["eq:who:piyus", "lte:for_date:" + TODAY])
    page.locator("#tabs").get_by_role("button", name="Rules", exact=True).click(); r = app_text(page)
    check("f: History lessons from the plan are in Rules (Day 12 from history, Day 13)", "Day 13 · today" in r and "Day 12" in r and PLAN_TITLE in r)
    no_errors("f", o); o.close()

def case_g(browser, base):
    # no copy yet, signed in: a quiet wait, no stale Day 11, no Start; then the plan
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "planDelay": 1500, "watchCards": True}); page = o.go()
    page.wait_for_function("document.querySelector('#app .card') && document.querySelector('#app .card').innerText.includes('Getting today')")
    t = today_text(page)
    check("g: while the first fetch is out, Today waits quietly and offers no Start", "Getting today's session…" in t and DAY11_TITLE not in t and "Start today's session" not in body_text(page) and "Change your session" not in body_text(page), t)
    wait_card(page, PLAN_TITLE); t = today_text(page)
    check("g: then the plan day, with Start", "Day 12" in t and "Start today's session" in body_text(page) and "Getting today" not in t, t)
    seen = seen_cards(page)
    check("g: no frame of the Today card ever showed Day 11 (%d frames: waiting, then Day 12)" % len(seen), len(seen) == 2 and not any("Day 11" in s or DAY11_TITLE in s for s in seen), " || ".join(s.replace("\n", " / ")[:60] for s in seen))
    no_errors("g", o); o.close()
    # the wait is capped at about four seconds
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}, "planDelay": 6500}); page = o.go()
    page.wait_for_function("document.querySelector('#app .card') && document.querySelector('#app .card').innerText.includes('Getting today')")
    page.wait_for_timeout(4600); t = today_text(page)
    check("g2: a fetch slower than four seconds stops the wait: the built-in day and Start", "Day 11 · today's rule" in t and "Start today's session" in body_text(page), t)
    wait_card(page, PLAN_TITLE, 6000)
    check("g2: and the plan still arrives and is applied when no session has started", "Day 12" in today_text(page))
    no_errors("g2", o); o.close()

def case_h(browser, base):
    # signed in, no plan row (the laptop never ran): built-in Day 11 with the speech drill appended, nothing changed
    o = Open(browser, base, {"who": "piyus", "plans": {}, "drills": DRILL}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(300)
    t = today_text(page)
    check("h: signed in with no plan: Day 11's built-in title", "Day 11 · today's rule" in t and DAY11_TITLE in t and "Getting today" not in t and "Start today's session" in body_text(page), t)
    w = Walk(page).run("Engineering")
    check("h: the built-in fix round is his 7 and the 2 drill items, and says so", w.counts.get("fix") == 9 and "Then 2 from your last speaking" in w.text("fix"), str(w.counts))
    check("h: the built-in screens are clean", not w.problems, "; ".join(w.problems))
    page.wait_for_function("window.__fake.inserts.some(i => i.table === 'english_sessions')")
    row = [i for i in o.fake("inserts") if i["table"] == "english_sessions"][0]["row"]
    check("h: the saved row is Day 11 and carries plan null", row["day"] == 11 and row["result"]["plan"] is None and "swap the subject" in row["concept"], str(row["result"].get("plan", "missing")))
    no_errors("h", o); o.close()

def case_i(browser, base):
    # who the copy belongs to: someone else signed in, or signed out, drops it and shows the built-in day
    o = Open(browser, base, {"who": "archita", "plans": {}, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(500); t = today_text(page)
    check("i: a copy that is piyus's is dropped when archita is signed in", "Day 11 · today's rule" in t and DAY11_TITLE in t and o.ls("eq-plan") is None, t)
    no_errors("i", o); o.close()
    o = Open(browser, base, {"who": None, "plans": {"piyus": plan_row()}, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.wait_for_function("window.__fake.who === null"); page.wait_for_timeout(500); t = today_text(page)
    check("i2: signed out with a leftover copy: the built-in day and the copy is gone", "Day 11 · today's rule" in t and DAY11_TITLE in t and o.ls("eq-plan") is None, t)
    no_errors("i2", o); o.close()
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row()}}); page = o.go(); wait_card(page, PLAN_TITLE)
    page.locator("#tabs").get_by_role("button", name="You", exact=True).click(); page.get_by_role("button", name="Sign out", exact=True).click()
    page.wait_for_function("localStorage.getItem('eq-plan') === null"); page.locator("#tabs").get_by_role("button", name="Today", exact=True).click(); t = today_text(page)
    check("i3: signing out drops the copy and the plan day: the built-in day", "Day 11 · today's rule" in t and DAY11_TITLE in t and o.ls("eq-plan") is None, t)
    no_errors("i3", o); o.close()

def case_j(browser, base):
    # offline or a failed fetch: use the copy, else the built-in day, never an error on screen
    o = Open(browser, base, {"who": "piyus", "planError": True, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(400); t = today_text(page)
    check("j: a failed fetch keeps the cached plan", "Day 12 · today's rule" in t and PLAN_TITLE in t and (o.ls("eq-plan") or {}).get("id") == 9001, t)
    no_errors("j", o); o.close()
    o = Open(browser, base, {"who": "piyus", "planError": True}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(400); t = today_text(page)
    check("j2: a failed fetch and no copy: the built-in day, Start offered, no waiting left", "Day 11 · today's rule" in t and "Getting today" not in t and "Start today's session" in body_text(page), t)
    no_errors("j2", o); o.close()
    o = Open(browser, base, {"who": "piyus", "whoError": True, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.wait_for_timeout(900); t = today_text(page)
    check("j3: signed in but offline (who unknown): the cached plan is used and kept", "Day 12 · today's rule" in t and (o.ls("eq-plan") or {}).get("id") == 9001 and "Getting today" not in t, t)
    no_errors("j3", o); o.close()

def case_j4(browser, base):
    # a token that could not be renewed offline is not a sign-out: the key is still there, so the copy stays
    o = Open(browser, base, {"who": None, "signedInKey": True, "seed": {"eq-plan": plan_row()}}); page = o.go()
    page.wait_for_timeout(900); t = today_text(page)
    check("j4: an expired token offline (no session, token key still stored) keeps the cached plan", "Day 12 · today's rule" in t and (o.ls("eq-plan") or {}).get("id") == 9001 and "Getting today" not in t, t)
    no_errors("j4", o); o.close()

def case_k(browser, base):
    # a plan that cannot be drawn is ignored, item by item, and the built-in day stays
    def broken(p): p["day"] = 11
    def lean(p):
        p["check"][0]["a"] = 9; p["practice"][0]["o"] = ["same", "same"]; p["practice"][1]["acc"] = []; p["practice"][2]["parts"] = ["x", "x"]; p["practice"][3]["words"] = ["only"]
        p["fix"]["items"][0]["o"] = "not a list"; p["why"][0]["rs"] = ["just one"]; del p["write"]; del p["speak"]; p["relearn"]["day"] = 3
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row(edit=broken)}}); page = o.go()
    page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(500); t = today_text(page)
    check("k: a plan whose day is 11 or lower is ignored (built-in day stays, not cached)", "Day 11 · today's rule" in t and DAY11_TITLE in t and o.ls("eq-plan") is None, t)
    no_errors("k", o); o.close()
    o = Open(browser, base, {"who": "piyus", "plans": {"piyus": plan_row(edit=lean)}}); page = o.go(); wait_card(page, PLAN_TITLE)
    w = Walk(page).run("Engineering")
    check("k2: items the screen cannot draw are skipped; the rest of the plan runs clean", not w.problems and not [e for e in o.errors], "; ".join(w.problems + o.errors))
    check("k2: counts after skipping: no relearn (wrong day), 4 fix, 2 checks, practice topped up to 8", (w.counts.get("again"), w.counts.get("fix"), w.counts.get("check"), w.counts.get("practice")) == (None, 4, 2, 8), str(w.counts))
    check("k2: the text says two checks, and no writing task or missing speak text shows", "Two quick checks" in w.text("check") and "undefined" not in w.text("speak"))
    o.close()

# ---------------------------------------------------------------- Ask: notes, a voice turn, today's rule
ASK_SEED = {"eq-profile-piyus": {"done": True, "skipped": True}, "eq-tip-tag": "1"}   # no first-open questions, no tip row
CHIPS3 = ["5 more on this", "A new topic", "Notes for today"]
NOTES = ["Never is before a plain verb ✓ it drives me.", "✓ I believe in hard work.", "✗ I am believe in hard work.", "Word: ambition"]
THREAD = "11111111-2222-4333-8444-555555555555"
VOICE_PATH = re.compile(r"^piyus/\d{4}-\d{2}-\d{2}/\d{4}-chat-speaking\.\w+$")

def notes_reply(items, lead="Here are your notes."): return lead + "\n<block>" + json.dumps({"kind": "notes", "items": items}, ensure_ascii=False) + "</block>"
REPLIES = [["^Practise my weak spot", "One slip so far.\n<chips>" + json.dumps(CHIPS3) + "</chips>"], ["^Notes for today", notes_reply(NOTES)]]

def ask_cfg(**kw): return dict({"who": "piyus", "plans": {}, "voice": True, "seed": ASK_SEED, "replies": REPLIES}, **kw)
def open_ask(page):
    page.locator("#tabs").get_by_role("button", name="Ask", exact=True).click(); page.locator("#chatin").wait_for()
def tap_mic(page): page.get_by_role("button", name="Record a voice message", exact=True).click(); page.locator(".vbox").wait_for()
def tap_stop(page): page.get_by_role("button", name="Stop and send", exact=True).click()
def posts(o, op): return [p for p in o.fake("chatPosts") if p["op"] == op]
def toast_text(page): return page.locator("#toast .toast").inner_text()
def type_and_send(page, text): page.fill("#chatin", text); page.get_by_role("button", name="Send", exact=True).click()
def absent(page, *words):
    t = body_text(page); return not [w for w in words if w in t]
def notes_card(page): return page.locator("#app .blk").filter(has=page.locator(".tag", has_text="Your notes"))

def case_n(browser, base):
    """A tutor reply with a notes block: the card, then the set-review chips that lead to it."""
    o = Open(browser, base, ask_cfg(), scale=2); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    page.get_by_role("button", name="Practise my weak spot", exact=True).click()
    page.get_by_role("button", name="Notes for today", exact=True).wait_for()
    chips = page.locator("#app .sugs .chip").all_inner_texts()
    check("n: after a set review the tutor's chips (5 more on this, A new topic, Notes for today) are offered", chips == CHIPS3, str(chips))
    page.get_by_role("button", name="Notes for today", exact=True).click()
    card = notes_card(page); card.wait_for()
    check("n: tapping a chip sends its label as the question", posts(o, "ask")[-1]["text"] == "Notes for today", str(posts(o, "ask")[-1]["text"]))
    plain, exs = card.locator(".bnote > .msg:not(.ex)").all_inner_texts(), card.locator(".bnote > .msg.ex").all_inner_texts()
    check("n: the notes card has the tag Your notes, one block per note, each example on its own line as an example line (✓ or ✗ drawn as an icon), and the caption",
          card.locator(".tag").inner_text() == "Your notes" and card.locator(".bnote").count() == 4 and plain == ["Never is before a plain verb", "Word: ambition"]
          and exs == ["it drives me.", "I believe in hard work.", "I am believe in hard work."] and card.locator(".bmark.ok").count() == 2 and card.locator(".bmark.no").count() == 1
          and card.locator(".caption").inner_text() == "Kept for tomorrow's session.", str((plain, exs)))
    check("n: no undefined / null / NaN / [object Object] on the screen", not BAD.search(body_text(page)))
    check("n: notes need no taps: no block result is posted, and the box is not asking for an answer", not posts(o, "block") and page.locator("#chatin").get_attribute("placeholder") == "Ask anything about English")
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)"); page.wait_for_timeout(200); shot_pair("chat-notes")(page)
    no_errors("n", o); o.close()

def case_n2(browser, base):
    """Notes that are too many, too long, empty or not a list."""
    replies = [["^edge many", notes_reply(["note %d" % i for i in range(1, 11)] + ["", "   "])], ["^edge long", notes_reply(["x" * 300, "short"])],
               ["^edge none", notes_reply(["", "  "])], ["^edge junk", 'Plain text.\n<block>{"kind":"notes","items":"not a list"}</block>']]
    o = Open(browser, base, ask_cfg(replies=replies)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    def ask(text):
        n = notes_card(page).count(); type_and_send(page, text); page.wait_for_function("() => !CHAT.busy"); return n
    ask("edge many"); texts = notes_card(page).last.locator(".bnote").all_inner_texts()
    check("n2: more than eight notes: the first eight, blank ones dropped", texts == ["note %d" % i for i in range(1, 9)], str(texts))
    ask("edge long"); lens = [len(t) for t in notes_card(page).last.locator(".bnote").all_inner_texts()]
    check("n2: a note is cut at 200 characters", lens == [200, 5], str(lens))
    n = ask("edge none"); n2 = ask("edge junk")
    check("n2: notes with nothing in them, or not a list, show no card and no raw JSON, and the reply's own line stays", notes_card(page).count() == 2 and absent(page, '"kind"', "items", "<block>") and "Plain text." in body_text(page), body_text(page)[-300:])
    no_errors("n2", o); o.close()

def case_r(browser, base):
    """Today's rule as a way in: first chip with a plan, none without."""
    o = Open(browser, base, ask_cfg(plans={"piyus": plan_row()}), scale=2); page = o.go(); wait_card(page, PLAN_TITLE); open_ask(page)
    check("r: a brand-new chat opens at once (not stuck on Opening your chat)", "Opening your chat" not in body_text(page) and page.locator("#app .sugs .chip").count() == 4)
    chips = page.locator("#app .sugs .chip").all_inner_texts()
    check("r: with a plan applied, Today's rule: <lesson title> is the first chip, then the usual three", chips == ["Today's rule: " + PLAN_TITLE, "Practise my weak spot", "Explain my last mistake", "Check my sentence:"], str(chips))
    shot_pair("chat-chip")(page)
    page.locator("#app .sugs .chip").first.click(); page.wait_for_function("() => !CHAT.busy")
    ask = posts(o, "ask")
    check("r: tapping it asks for ten questions on the rule (op ask, the text the function sizes as a set of 10)", len(ask) == 1 and ask[0]["text"] == "10 questions on today's rule: " + PLAN_TITLE, str([a["text"] for a in ask]))
    no_errors("r", o); o.close()
    o = Open(browser, base, ask_cfg()); page = o.go(); page.wait_for_function("window.__fake.planCalls.length > 0"); page.wait_for_timeout(300); open_ask(page)
    chips = page.locator("#app .sugs .chip").all_inner_texts()
    check("r: with no plan there is no such chip (the usual three)", chips == ["Practise my weak spot", "Explain my last mistake", "Check my sentence:"], str(chips))
    no_errors("r2", o); o.close()

def case_v(browser, base):
    """A voice turn: the mic, the recording, the upload, the one post, the bubble; then a reload."""
    o = Open(browser, base, ask_cfg(chatDelay=2500), scale=2); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    check("v: the mic sits beside Send (signed in, on a phone that can record)", page.get_by_role("button", name="Record a voice message", exact=True).count() == 1 and page.get_by_role("button", name="Send", exact=True).count() == 1)
    tap_mic(page); clock = page.locator(".vbox b")
    check("v: recording: the clock and Stop take the text box's place, and the mic was asked for audio once",
          page.locator("#chatin").count() == 0 and page.get_by_role("button", name="Stop and send", exact=True).count() == 1 and re.fullmatch(r"0:0\d", clock.inner_text()) and o.fake("mic") == [{"audio": True}], clock.inner_text())
    page.wait_for_timeout(1300); shot_pair("chat-recording")(page); page.wait_for_timeout(3600)
    c = clock.inner_text()
    check("v: the clock counts the wall clock (about five seconds in)", re.fullmatch(r"0:0[4-9]", c), c)
    tap_stop(page); bubble = page.locator("#app .mrow.me .msg", has_text="Spoke"); bubble.wait_for()
    voice = posts(o, "voice"); secs = voice[0]["secs"] if voice else 0
    check("v: one upload, to <who>/<date>/<HHMM>-chat-speaking.<ext>, as audio", len(o.audio) == 1 and VOICE_PATH.match(o.audio[0][0]) and o.audio[0][1] == "audio/webm", str(o.audio))
    check("v: one op voice post: the same path, this chat's thread, secs of at least 3, and nothing asked of the tutor",
          len(voice) == 1 and voice[0]["path"] == o.audio[0][0] and re.fullmatch(r"[0-9a-f-]{36}", voice[0]["thread"]) and secs >= 3 and not posts(o, "ask"), json.dumps(voice))
    check("v: the learner's bubble shows the returned text, as a normal learner bubble", bubble.inner_text() == "🎤 Spoke 0:%02d · marked tonight" % secs and bubble.count() == 1, bubble.inner_text())
    check("v: no Resend and no Not answered anywhere; the microphone and the timers were released", absent(page, "Resend", "Not answered") and o.fake("tracksStopped") >= 1 and page.evaluate("timers.length") == 0)
    cache = (o.ls("eq-chat-cache") or {}).get("msgs", [{}])[-1]
    check("v: the row is kept in the copy on the phone, marked as a voice row", (cache.get("voice") or {}).get("path") == voice[0]["path"] and cache.get("id"), str(cache))
    shot_pair("chat-voice")(page)
    page.reload(wait_until="domcontentloaded"); page.locator("#app .card").first.wait_for()
    page.locator("#tabs").get_by_role("button", name="Ask", exact=True).click(); bubble.wait_for()
    check("v: after a reload the thread opens from the copy on the phone, voice bubble and no Resend, while the server is still away",
          bubble.count() == 1 and absent(page, "Resend", "Not answered") and not page.evaluate("CHAT.synced"))
    page.wait_for_function("CHAT.synced === true", timeout=8000); page.wait_for_timeout(300)
    ops = [p["op"] for p in (o.ls("__chatposts") or [])]
    check("v: and once the server's copy arrives (the row has meta.voice and no reply): the same bubble, no Resend, no fallback and no ask, ever",
          bubble.count() == 1 and page.evaluate("CHAT.msgs.map(m => !!m.voice)") == [True] and absent(page, "Resend", "Not answered") and ops.count("voice") == 1 and "ask" not in ops and "fallback" not in ops, str(ops))
    no_errors("v", o); o.close()

def case_v2(browser, base):
    """The copy on the phone may carry a failed mark: a text message keeps its Resend, a voice row never gets one."""
    at = datetime.datetime.now().astimezone().isoformat()
    text_row = {"role": "user", "text": "Explain my last mistake", "at": at, "failed": "Not answered.", "input": "quick", "ctx": None, "extra": {}}
    voice_row = {"id": 301, "role": "user", "text": "🎤 Spoke 0:42 · marked tonight", "at": at, "voice": {"path": "piyus/%s/0900-chat-speaking.webm" % TODAY, "secs": 42}, "failed": "Not answered."}
    seed = dict(ASK_SEED, **{"eq-chat-thread": THREAD, "eq-chat-cache": {"thread": THREAD, "msgs": [text_row, voice_row], "blk": {}, "fb": {}}})
    o = Open(browser, base, ask_cfg(chatDelay=6000, seed=seed)); page = o.go(); page.locator("#app .card").first.wait_for()
    page.locator("#tabs").get_by_role("button", name="Ask", exact=True).click(); page.locator("#app .mrow.me .msg", has_text="Spoke").wait_for(); t = body_text(page)
    check("v2: a text message that went unanswered still shows Not answered and Resend, once (unchanged)", t.count("Resend") == 1 and t.count("Not answered.") == 1 and t.index("Resend") < t.index("Spoke"), t)
    check("v2: the voice row beside it, though its copy carries the same mark, has none: no Not answered, no Resend, no time hidden", page.locator("#app .failrow").count() == 1 and page.locator("#app .mtime").count() >= 1)
    page.get_by_role("button", name="Resend", exact=True).click(); page.wait_for_function("() => !CHAT.busy")
    asks = [a["text"] for a in posts(o, "ask")]
    check("v2: Resend sends the text message, never the voice row's text", asks == ["Explain my last mistake"], str(asks))
    no_errors("v2", o); o.close()

def case_v3(browser, base):
    """Too short, mic refused, a phone that cannot record."""
    o = Open(browser, base, ask_cfg()); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    tap_mic(page); page.wait_for_timeout(800); tap_stop(page); page.locator("#toast .toast").wait_for()
    check("v3: under 3 s is discarded with the toast Too short: hold on and speak for a few seconds", toast_text(page) == "Too short: hold on and speak for a few seconds", toast_text(page))
    page.wait_for_timeout(300)
    check("v3: nothing was uploaded or posted, and the box is back", not o.audio and not posts(o, "voice") and page.locator("#chatin").count() == 1 and page.locator(".vbox").count() == 0 and page.evaluate("CHAT.voice") is None)
    no_errors("v3", o); o.close()
    o = Open(browser, base, ask_cfg(micDenied=True)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    page.get_by_role("button", name="Record a voice message", exact=True).click(); page.locator("#toast .toast").wait_for()
    check("v3: a refused mic gives the toast Microphone blocked: allow it to speak here, and no recording state", toast_text(page) == "Microphone blocked: allow it to speak here" and page.locator(".vbox").count() == 0 and page.locator("#chatin").count() == 1 and not o.audio, toast_text(page))
    check("v3: the refusal is a failure toast (it stays until acted on)", "bad" in page.locator("#toast .toast").get_attribute("class"))
    no_errors("v3b", o); o.close()
    o = Open(browser, base, ask_cfg(noRecorder=True)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    check("v3: a phone without MediaRecorder has no mic button", page.get_by_role("button", name="Record a voice message").count() == 0 and page.get_by_role("button", name="Send", exact=True).count() == 1)
    no_errors("v3c", o); o.close()
    o = Open(browser, base, ask_cfg(seed={"eq-tip-tag": "1"})); page = o.go(); page.locator("#app .card").first.wait_for()
    page.locator("#tabs").get_by_role("button", name="Ask", exact=True).click(); page.locator("#app .blk").first.wait_for()
    check("v3: during the first-open questions there is no mic (the intake is not cut short)", page.get_by_role("button", name="Record a voice message").count() == 0 and "English tutor" in body_text(page))
    no_errors("v3d", o); o.close()
    o = Open(browser, base, ask_cfg(micDelay=1500)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page)
    page.get_by_role("button", name="Record a voice message", exact=True).click()
    check("v3: while the phone is still asking, the mic cannot be tapped twice", page.get_by_role("button", name="Record a voice message", exact=True).is_disabled())
    page.locator("#tabs").get_by_role("button", name="Today", exact=True).click(); page.wait_for_timeout(2200)
    check("v3: leaving Ask while the phone asks for the microphone: when it answers nothing records, and the microphone is let go",
          o.fake("recorders") == 0 and o.fake("tracksStopped") == 1 and page.evaluate("CHAT.voice") is None and page.evaluate("timers.length") == 0)
    no_errors("v3e", o); o.close()

def case_v4(browser, base):
    """A recording that does not get through is kept, with Try again that sends the same one."""
    def record(page, ms=3400): tap_mic(page); page.wait_for_timeout(ms); tap_stop(page)
    # the post fails once: the upload is not repeated
    o = Open(browser, base, ask_cfg(voiceFail=1)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page); record(page)
    fail = page.locator("#app .failrow"); fail.wait_for(); page.locator("#toast .toast.bad").wait_for()
    check("v4: a failed post shows Not sent (kept on this phone) with Try again, inline and as a failure toast; no bubble yet",
          "Not sent. The recording is kept on this phone." in fail.inner_text() and page.get_by_role("button", name="Try again", exact=True).count() == 2 and "Try again" in page.locator("#toast .toast").inner_text()
          and page.locator("#app .mrow.me").count() == 0 and page.evaluate("CHAT.voice.st") == "fail", fail.inner_text())
    page.locator("#app .failrow").get_by_role("button", name="Try again", exact=True).click(); page.locator("#app .mrow.me .msg", has_text="Spoke").wait_for()
    check("v4: Try again posts the same recording again without uploading it twice, and the bubble appears", len(o.audio) == 1 and len(posts(o, "voice")) == 2 and posts(o, "voice")[0]["path"] == posts(o, "voice")[1]["path"] and page.locator("#app .failrow").count() == 0 and page.evaluate("CHAT.voice") is None,
          "%d uploads, %d posts" % (len(o.audio), len(posts(o, "voice"))))
    no_errors("v4", o); o.close()
    # the upload fails once: Try again uploads the same file to the same path, then posts
    o = Open(browser, base, ask_cfg(uploadFail=1)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page); record(page)
    page.locator("#app .failrow").wait_for()
    check("v4: a failed upload posts nothing and keeps the recording", len(o.audio) == 1 and not posts(o, "voice") and page.evaluate("CHAT.voice.st") == "fail" and page.evaluate("!!CHAT.voice.blob"))
    page.locator("#app .failrow").get_by_role("button", name="Try again", exact=True).click(); page.locator("#app .mrow.me .msg", has_text="Spoke").wait_for()
    check("v4: Try again uploads the same file to the same path, then posts once", len(o.audio) == 2 and o.audio[0][0] == o.audio[1][0] and len(posts(o, "voice")) == 1 and posts(o, "voice")[0]["path"] == o.audio[1][0], str(o.audio))
    no_errors("v4b", o, allow=("net::ERR_FAILED",)); o.close()   # Chrome logs the upload this case aborts on purpose
    # Discard lets it go, on purpose
    o = Open(browser, base, ask_cfg(voiceFail=9)); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page); record(page)
    page.locator("#app .failrow").wait_for(); page.locator("#app .failrow").get_by_role("button", name="Discard", exact=True).click()
    check("v4: Discard drops it: no row, the box is back, nothing more is sent", page.locator("#app .failrow").count() == 0 and page.locator("#chatin").count() == 1 and len(posts(o, "voice")) == 1 and page.evaluate("CHAT.voice") is None)
    no_errors("v4c", o); o.close()

def case_v5(browser, base):
    """Sixty seconds stops it; leaving the chat while it records stops it and sends it (as the Speak step does); the file ending follows the phone."""
    o = Open(browser, base, ask_cfg()); page = o.page; page.clock.install(); page.goto(base + "/index.html", wait_until="domcontentloaded")
    page.locator("#app .card").first.wait_for(); open_ask(page); tap_mic(page); page.clock.run_for(30000)
    check("v5: at 30 s the clock reads 0:30 and it is still recording", page.locator(".vbox b").inner_text() == "0:30" and page.evaluate("rec.state") == "recording")
    page.clock.run_for(31000); page.locator("#app .mrow.me .msg", has_text="Spoke").wait_for(timeout=8000)
    voice = posts(o, "voice")
    check("v5: at 60 s it stops by itself and is sent as 1:00", len(voice) == 1 and voice[0]["secs"] == 60 and page.locator("#app .mrow.me .msg").first.inner_text() == "🎤 Spoke 1:00 · marked tonight" and len(o.audio) == 1, json.dumps(voice))
    no_errors("v5", o); o.close()
    o = Open(browser, base, ask_cfg(mime="audio/mp4")); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page); tap_mic(page); page.wait_for_timeout(3400)
    page.locator("#tabs").get_by_role("button", name="Today", exact=True).click(); page.wait_for_function("window.__fake.chatPosts.some(p => p.op === 'voice')")
    check("v5: leaving Ask while recording stops it and sends it (3 s or more), once, and releases the microphone",
          len(posts(o, "voice")) == 1 and posts(o, "voice")[0]["secs"] >= 3 and len(o.audio) == 1 and o.fake("tracksStopped") == 1 and page.evaluate("timers.length") == 0 and page.evaluate("rec.state") == "inactive")
    check("v5: the file ending follows the phone's type (audio/mp4 gives .m4a)", o.audio[0][0].endswith("-chat-speaking.m4a") and o.audio[0][1] == "audio/mp4", str(o.audio))
    page.locator("#tabs").get_by_role("button", name="Ask", exact=True).click(); page.locator("#app .mrow.me .msg", has_text="Spoke").wait_for()
    check("v5: back in Ask the bubble is there, no Resend", absent(page, "Resend", "Not answered"))
    no_errors("v5b", o); o.close()
    o = Open(browser, base, ask_cfg()); page = o.go(); page.locator("#app .card").first.wait_for(); open_ask(page); tap_mic(page); page.wait_for_timeout(3400)
    thread = page.evaluate("CHAT.voice.thread"); page.get_by_role("button", name="New chat", exact=True).click(); page.wait_for_function("window.__fake.chatPosts.some(p => p.op === 'voice')")
    check("v5: New chat while recording stops it and sends it to the chat it was made in; the new chat is empty and not recording",
          posts(o, "voice")[0]["thread"] == thread and page.evaluate("CHAT.thread") is None and page.locator("#chatin").count() == 1 and page.locator(".vbox").count() == 0 and "Hello, Piyus." in body_text(page), str(posts(o, "voice")))
    no_errors("v5c", o); o.close()

def case_sp(browser, base):
    """The Speak step still records and uploads (it shares the recorder's type and file ending with a voice turn)."""
    s = started(); s.update(step=6, maxStep=6, inflow=True)
    for mime, ext in (("audio/webm", "webm"), ("audio/mp4", "m4a")):
        o = Open(browser, base, {"who": "piyus", "plans": {}, "voice": True, "mime": mime, "seed": {"eq4": s}}); page = o.go()
        page.get_by_role("button", name="Record", exact=True).click(); page.get_by_role("button", name="Stop", exact=True).wait_for(); page.wait_for_timeout(1200)
        page.get_by_role("button", name="Stop", exact=True).click(); page.wait_for_function("document.body.innerText.includes('Sent ✓')")
        check("sp: the Speak step uploads <who>/<date>/<HHMM>-speaking.%s as %s and says Sent" % (ext, mime), len(o.audio) == 1 and re.fullmatch(r"piyus/\d{4}-\d{2}-\d{2}/\d{4}-speaking\.%s" % ext, o.audio[0][0]) and o.audio[0][1] == mime, str(o.audio))
        no_errors("sp " + ext, o); o.close()

CASES = [case_a, case_b, case_c, case_d, case_d3, case_e, case_f, case_g, case_h, case_i, case_j, case_j4, case_k,
         case_n, case_n2, case_r, case_v, case_v2, case_v3, case_v4, case_v5, case_sp]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--root", default=str(HERE.parent)); ap.add_argument("--transcript"); ap.add_argument("--only"); ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    srv, base = serve(Path(a.root))
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            if a.transcript: transcript(browser, base, a.transcript); return 0
            for c in CASES:
                if a.only and c.__name__[5:] not in a.only.split(","): continue
                try: c(browser, base)
                except Exception as e: check(c.__name__ + " ran to the end", False, "%s: %s" % (type(e).__name__, str(e)[:600]))
            browser.close()
    finally: srv.shutdown()
    bad = [r for r in RESULTS if not r[1]]
    print("\n%d checks, %d failed" % (len(RESULTS), len(bad))); return 1 if bad else 0

if __name__ == "__main__": sys.exit(main())
