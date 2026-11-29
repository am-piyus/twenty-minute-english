# English Quest

A daily 20-minute spoken-English session for two: welcome, pick your name, spin a topic wheel, read 3 minutes, record 2 minutes of speaking, retry your own mistakes, learn one rule, answer questions on the wheel's topic with instant feedback. Back and Skip on every step.

One static page (`index.html`) on GitHub Pages. Recordings and results upload to a private Supabase Storage bucket (insert only, with the project's publishable key); a laptop step moves them to Drive.

Skipping a step shows a short, kind ask to give it a try; "Skip this time" always works, and how often it was shown and heeded is saved with the result.

Day 3: the rule is who / which / that. Piyus's fix round is his own Day 2 mistakes, Archita's is her Day 1 ones.

**Sign-in, history, install (2026-11-29).** Google sign-in through the Day Note project's Supabase Auth; only emails in `english_members` may create an account (a before-user-created hook). Signing in picks your name and opens *Past sessions*: what each day taught, every finished session with its mistakes in words, and which mistakes keep coming back. Finished sessions are also saved as rows in `english_sessions` (anyone may add, members read). The page installs as an app (manifest, service worker: network first, works offline after one visit).

**English Quest (2026-11-29).** Renamed from Twenty Minute English, with its own logo (a speech bubble holding a star). Four tabs at the bottom: Today, History, Rules, You; the bar hides inside a session, which is left with ✕ and resumed from Today. Home shows today's rule, Start or Continue, and whether the other person has done today. When not running as an installed app, Home asks to install it: the browser's own Install button where it offers one, otherwise the steps. History is grouped by day, scores as pills, mistakes and writing behind a tap. Back follows tabs and steps.
