# Verification record — 28 December 2026

Environment: Python 3.12.16, Linux, SQLite, standard library. All inputs were synthetic and the tool had no external messaging account or provider credentials.

* Unit/integration test suite: **36/36 passed** (30 engine and 6 actual loopback HTTP tests). Concurrency tests used four simultaneous SQLite clients. Retry test deliberately failed after writing, proved rollback of the outbox and stage, then succeeded when due. A separate three-failure test proved terminal failure and safe fresh revision.
* CLI smoke: six synthetic records imported, exact replay skipped six; actual separate CLI process commands read preview, approved exact digest, produced one unsent EML after tick, repeated tick produced none; EML recipient and X-Unsent header validated. No-overwrite guard returned error, manual send was recorded, internal reminder created, CSV export checked, close cancelled work. No external send.
* Browser HTTP smoke: form token, escaping, actual approve/tick/download/record manual send route, digest and CSV, CSRF/Origin/Host guards. These are real server HTTP interactions, not visual browser tests.
* Actual Chromium rendering could not be verified here: local Chromium executable missing; authorized cloud browser could not connect to isolated loopback port. No screenshot is represented as a rendered app. Static read-only HTML snapshots generated directly from actual dashboard functions using supplied fictional fixture and inline CSS, and workflow diagram derived from computed sample status counts.
* Source ships an optional real-browser smoke script (`python -m scripts.browser_smoke`, requires Playwright and usable Chromium), which can produce actual screenshots on a user's machine. It was not successfully run here. Cross-platform CI matrix is configured but hosted jobs are not claimed before results.
* No production deployment, real customer outcomes, users, downloads or adoption are claimed.

## Retrospective

DriftGate's prior lesson was that parsing success isn't business correctness. This project makes consent and explicit human approval independent of parsing and intent classification, tests stale approval invalidation and never interprets a successful local export as an external send. The main remaining limitations are that rule-based intent matching is narrow, no real multi-user authentication or delivery integration is offered, and browser rendering still needs a host with Chromium. The safe local outbox is a real functional path, not a simulated WhatsApp or email delivery.

